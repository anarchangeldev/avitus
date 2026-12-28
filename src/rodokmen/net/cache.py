"""Shared image cache: every image is downloaded from an archive only once.

The folder, the keys and the file names are shared with the old ``tools/cache.py``, so both can work over it at
the same time. Disk errors never stop the caller: the cache only saves requests.
"""

import hashlib
import itertools
import math
import os
import re
import threading
from contextlib import suppress
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qsl, urlencode, urlsplit

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.system import SYSTEM

_SIGNATURES = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF8", ".gif"),
    (b"II*\x00", ".tif"),
    (b"MM\x00*", ".tif"),
    (b"\x00\x00\x00\x0cjP  ", ".jp2"),
    (b"\xffO\xffQ", ".j2k"),
)
_PROBED_SUFFIXES = (*(suffix for _, suffix in _SIGNATURES), ".webp")
_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".tif": "image/tiff",
    ".webp": "image/webp",
}
_CLEANUP_EVERY = 200

_lock = threading.Lock()
_stored = 0
_temp_serial = itertools.count()


def image_suffix(data: bytes) -> str | None:
    """Suffix by the first bytes; None = not an image (error page, "blocked" notice…)."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return next((suffix for signature, suffix in _SIGNATURES if data.startswith(signature)), None)


def content_type(path: Path) -> str:
    """Content-Type for a stored image."""
    return _CONTENT_TYPES.get(path.suffix, "application/octet-stream")


def _has_end(head: bytes, tail: bytes, size: int) -> bool:
    """An interrupted download has the header too, only the bottom of the picture is missing."""
    match image_suffix(head):
        case ".jpg" | ".jp2" | ".j2k":  # end marker FF D9 (padding may follow); cannot occur inside the data
            return b"\xff\xd9" in tail
        case ".png":
            return b"IEND" in tail[-64:]
        case ".gif":
            return tail.rstrip(b"\x00")[-1:] == b";"
        case ".webp":
            return int.from_bytes(head[4:8], "little") + 8 <= size
        case suffix:  # TIFF has no end marker - only the length from the server guards it
            return suffix is not None


def is_complete(data: bytes, length: int | None = None) -> bool:
    """A whole image: matches the server's Content-Length, if given, and has the end marker."""
    if length is not None and len(data) != length:
        return False
    return _has_end(data[:16], data[-1024:], len(data))


def is_complete_file(path: Path) -> bool:
    """The same for a stored file (reads only its start and end); a file that cannot be read is not complete."""
    try:
        return _file_has_end(path)
    except OSError:
        return False


def _file_has_end(path: Path) -> bool:
    size = path.stat().st_size
    with path.open("rb") as file:
        head = file.read(16)
        file.seek(max(0, size - 1024))
        return _has_end(head, file.read(), size)


def cache_key(url: str) -> str:
    """Key of the address without the parts that do not change the content; unknown parameters stay."""
    parts = urlsplit(url)
    path = re.sub(r";jsessionid=[^/?#;]*", "", parts.path, flags=re.I)
    host = (parts.hostname or "").lower()
    matricula = host == "matricula-online.eu" or host.endswith(".matricula-online.eu")
    query: list[tuple[str, str]] = []
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        lower = name.lower()
        if lower in ("jsessionid", "phpsessid") or lower.startswith("utm_"):
            continue
        if (lower == "_" and value.isdigit()) or (not value and re.fullmatch(r"\d{10,}", name)):  # cache buster
            continue
        if matricula and name == "csrf":  # a one-time token: the same scan would be downloaded again
            continue
        query.append((name, value))
    port = f":{parts.port}" if parts.port and parts.port not in (80, 443) else ""  # http and https = same image
    normalized = f"{host}{port}{path}?{urlencode(sorted(query))}"
    digest = hashlib.sha1(normalized.encode()).hexdigest()
    return f"web/{host}/{digest[:2]}/{digest}"


def cache_root() -> Path:
    configured = os.environ.get("RODOKMEN_SNIMKY")
    return Path(configured) if configured else Path.home() / ".cache" / "rodokmen_snimky"


def cache_limit() -> int:
    """Size limit in bytes."""
    written = os.environ.get("RODOKMEN_SNIMKY_GB") or "5"
    try:
        gigabytes = float(written)
    except ValueError:
        gigabytes = math.nan
    if not (math.isfinite(gigabytes * 1024**3) and gigabytes >= 0):  # a negative limit would empty the whole cache
        raise RodokmenError(
            "config_invalid",
            f"Proměnná RODOKMEN_SNIMKY_GB není velikost v GB: {written!r}",
            "nastav nezáporné číslo, například 5, nebo proměnnou zruš",
        )
    return int(gigabytes * 1024**3)


def reset_store_count() -> None:
    """Start counting stores of this process again (for tests)."""
    global _stored
    with _lock:
        _stored = 0


def _count_store() -> int:
    global _stored
    with _lock:
        _stored += 1
        return _stored


class CacheUsage(Frozen):
    files: int
    bytes: int
    limit: int


class ImageCache:
    """Images in files under ``root``; a key is a relative path with "/"."""

    def __init__(self, root: Path, limit: int) -> None:
        self._root = root
        self._limit = limit

    def find(self, url: str) -> Path | None:
        """The stored image of the address, or None. A truncated file is removed, to be downloaded again."""
        key = cache_key(url)
        for suffix in _PROBED_SUFFIXES:
            path = self._resolve(key + suffix)
            if path is not None and os.path.exists(path):
                return self.find_key(key + suffix)
        return None

    def find_key(self, key: str) -> Path | None:
        """The same for the full key of an image that has a name of its own (saved from the browser).

        A file that is there but cannot be read is None too, and stays: only a truncated one is removed."""
        path = self._resolve(key)
        if path is None or not os.path.exists(path):
            return None
        try:
            complete = _file_has_end(path)
        except OSError:
            return None
        if not complete:
            with suppress(OSError):
                path.unlink()
            return None
        with suppress(OSError):
            os.utime(path)  # last used - cleanup removes the least recently used
        return path

    def store(self, url: str, data: bytes, length: int | None) -> Path | None:
        """Store an image downloaded from the address, only if it is a real and whole image."""
        suffix = image_suffix(data)
        if suffix is None or not is_complete(data, length):
            return None
        return self.store_key(cache_key(url) + suffix, data)

    def store_key(self, key: str, data: bytes) -> Path | None:
        """Write atomically; None = not stored (disk error or a key leading out of the root)."""
        path = self._resolve(key)
        if path is None:
            return None
        temp = path.with_name(f"{path.name}.{os.getpid()}.{next(_temp_serial)}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_bytes(data)
            SYSTEM.replace(temp, path)
        except OSError:  # full disk, sandbox without write access
            with suppress(OSError):
                temp.unlink()
            return None
        if _count_store() % _CLEANUP_EVERY == 1:  # only now and then, it walks the whole folder
            self.cleanup()
        return path

    def path_for_key(self, key: str) -> Path:
        path = self._resolve(key)
        if path is None:
            raise ValueError(f"cache key leads out of the cache: {key!r}")
        return path

    def cleanup(self) -> None:
        """Over the limit, remove the least recently used files down to 90 % of it."""
        files = self._files()
        total = sum(size for _, size, _ in files)
        if total <= self._limit:
            return
        for _, size, path in sorted(files):
            try:
                os.remove(path)
            except OSError:
                continue
            total -= size
            if total <= self._limit * 0.9:
                break

    def usage(self) -> CacheUsage:
        files = self._files()
        return CacheUsage(files=len(files), bytes=sum(size for _, size, _ in files), limit=self._limit)

    def _resolve(self, key: str) -> Path | None:
        relative = PurePosixPath(key)
        if not relative.parts or relative.is_absolute() or ".." in relative.parts or "\0" in key:
            return None
        return self._root.joinpath(*relative.parts)

    def _files(self) -> list[tuple[float, int, str]]:
        """(last used, size, path) of every stored file, without unfinished temporary ones."""
        files: list[tuple[float, int, str]] = []
        for folder, _, names in os.walk(self._root):
            for name in names:
                if ".tmp" in name:
                    continue
                path = os.path.join(folder, name)
                with suppress(OSError):
                    stat = os.stat(path)
                    files.append((stat.st_mtime, stat.st_size, path))
        return files
