"""SHA-256 of the files of the project, remembered while a file does not change: `check` would read gigabytes."""

import contextlib
import uuid
from pathlib import Path
from typing import Final

from pydantic import TypeAdapter, ValidationError

from rodokmen.system import SYSTEM
from rodokmen.write.media_file import sha256_of

CACHE_PATH: Final = Path(".rodokmen", "media_hashes.json")
type _Stamp = tuple[int, int, int, int]  # inode, size, time of the content, time of any change
_CACHE: Final = TypeAdapter(dict[str, tuple[_Stamp, str]])


class MediaHashes:
    """For one check; `save` keeps only the files asked for, so forgotten ones do not pile up."""

    def __init__(self, root: Path) -> None:
        self._root: Final = root
        self._known: Final = _read(root / CACHE_PATH)
        self._asked: Final[dict[str, tuple[_Stamp, str]]] = {}

    def of(self, path: str) -> str:
        """Raises `OSError` when the file cannot be read."""
        stamp = _stamp(self._root / path)
        known = self._known.get(path)
        digest = known[1] if known is not None and known[0] == stamp else sha256_of(self._root / path)
        self._asked[path] = (stamp, digest)
        return digest

    def save(self) -> None:
        """Without it the next check only takes longer, so a disk that refuses is no error."""
        if self._asked == self._known:
            return
        path = self._root / CACHE_PATH
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        with contextlib.suppress(OSError):
            try:
                tmp.write_bytes(_CACHE.dump_json(self._asked))
                SYSTEM.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)


def _stamp(path: Path) -> _Stamp:
    s = path.stat()
    return s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _read(path: Path) -> dict[str, tuple[_Stamp, str]]:
    try:
        return _CACHE.validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return {}
