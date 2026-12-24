"""A file on the disk as `MediaFile` describes it: its facts, and which files may be stored at all."""

import hashlib
import mimetypes
from pathlib import Path
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.common import MediaFile
from rodokmen.model.text import ProjectPath
from rodokmen.project import reserved_part

_BLOCK: Final = 1 << 20


class MediaFacts(Frozen):
    path: ProjectPath
    sha256: str
    size: int
    mime: str


def media_facts(root: Path, path: Path) -> MediaFacts:
    """What the file itself says; a relative `path` is relative to `root`. A symlink counts as its target.

    A file of the application, a private or a hidden one is refused: a stored file may go to the website."""
    target = (root / path).resolve()
    try:
        rel = target.relative_to(root.resolve())
    except ValueError:
        raise _bad_path(f"{path} je mimo projekt {root}.") from None
    check_media_path(root, path)
    if not target.is_file():
        raise _bad_path(f"{path} není soubor.")
    digest, size = _hashed(target)
    return MediaFacts(
        path=rel.as_posix(),
        sha256=digest,
        size=size,
        mime=mimetypes.guess_type(target.name)[0] or "application/octet-stream",
    )


def sha256_of(path: Path) -> str:
    return _hashed(path)[0]


def _hashed(path: Path) -> tuple[str, int]:
    """The SHA-256 and the size of the bytes hashed, even if the file changes meanwhile."""
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as f:
        while block := f.read(_BLOCK):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def check_media_path(root: Path, path: Path) -> None:
    """The file does not lie among the private, hidden or own files of the project."""
    if name := reserved_part(root, path):
        raise RodokmenError(
            "bad_path",
            f"{path} patří k soukromým, skrytým nebo vlastním souborům projektu ({name}), do databáze souborů nesmí.",
            hint="jen soubor, který smí na web, ulož do jiné složky projektu (dokumenty/, vyzkum/) a zadej ji",
        )


def same_file(first: Path, second: Path) -> bool:
    """Also the same file under another spelling (a disk that ignores case or the Unicode form, a link), or the same
    missing place. A disk that tells such names apart has two files."""
    if first.exists() and second.exists():
        return first.samefile(second)
    return first.resolve() == second.resolve()


def file_identity(path: Path) -> tuple[int, int] | Path:
    """Equal for two paths exactly when `same_file` holds, to compare many of them at once."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return path.resolve()
    return stat.st_dev, stat.st_ino


def check_media_file(root: Path, media: MediaFile) -> None:
    """The file is there, may be stored, and has the content the record says."""
    facts = media_facts(root, Path(media.path))
    if (facts.sha256, facts.size) != (media.sha256, media.size):
        raise RodokmenError(
            "media_mismatch",
            f"{media.path} má na disku jiný obsah, než říká záznam: sha256 {facts.sha256}, size {facts.size}.",
            hint="oprav path, sha256 a size podle souboru na disku",
        )


def _bad_path(message: str) -> RodokmenError:
    return RodokmenError("bad_path", message, hint="soubor nejdřív ulož do složky projektu")
