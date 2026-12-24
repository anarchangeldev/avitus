"""A finished release of the website on disk, laid out as the server has it (plan 6, interface 1):

<web>/releases/<ID>/{prehled,vse}/                       the two editions
<web>/releases/<ID>/osobni/{prehled,vse}/<os-ID>.json    a personal file each, and vychozi.json
<web>/releases/<ID>/osobni/osoby.json                    the living people an account can be linked with
<web>/releases/<ID>/soubory-{prehled,vse}.txt            the paths of an edition
<web>/releases/<ID>/duverne/                             the confidential part, only when the project wants it
<web>/media/                                             pictures and documents, shared by the releases
"""

import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, NamedTuple

from rodokmen.errors import RodokmenError
from rodokmen.site.model import Edition

WEB_FOLDER: Final = Path(".rodokmen", "web")
PERSONAL: Final = "osobni"
CONFIDENTIAL: Final = "duverne"
CONFIDENTIAL_FILES: Final = "soubory"  # in it
ACCOUNTS: Final = "osoby.json"
DEFAULT_PERSON: Final = "vychozi"
KEPT: Final = 3  # releases, here and on the server
MEDIA_NAME: Final = re.compile(r"[0-9a-f]{64}(?:(?:-900)?\.webp|\.pdf)")
_SHOWN: Final = re.compile(rf"/media/({MEDIA_NAME.pattern})")
_ID: Final = re.compile(r"\d{8}T\d{6}Z")


class ReleaseDir(NamedTuple):
    path: Path
    media: Path  # the folder with the pictures of all releases
    prepared: frozenset[str]  # names of the pictures and documents made for this one

    @property
    def id(self) -> str:
        return self.path.name

    def edition(self, edition: Edition) -> Path:
        return self.path / edition.value

    @property
    def confidential(self) -> Path:
        """Only the last release has it: what was taken back must not stay in an older one."""
        return self.path / CONFIDENTIAL

    def personal(self, edition: Edition) -> Path:
        return self.path / PERSONAL / edition.value


def media_folder(root: Path) -> Path:
    """Of the project."""
    return root / WEB_FOLDER / "media"


def confidential_folder(root: Path) -> Path:
    """Of the project: the pictures of the confidential part, prepared once; they never get into `media_folder`."""
    return root / WEB_FOLDER / CONFIDENTIAL


def manifest_name(edition: Edition) -> str:
    return f"soubory-{edition.value}.txt"


def edition_paths(folder: Path) -> list[str]:
    """Addresses of all files of an edition, sorted."""
    return sorted("/" + p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir())


def release_id(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def is_release_id(text: str) -> bool:
    return _ID.fullmatch(text) is not None


def point_to(web: Path, id: str) -> None:
    """Make `id` the current release of `web`, at once."""
    aside = web / f".current-{id}"
    aside.unlink(missing_ok=True)
    aside.symlink_to(Path("releases") / id)
    os.replace(aside, web / "current")


def current(root: Path) -> ReleaseDir:
    """The last release built in the project; `no_release` without one."""
    path = root / WEB_FOLDER / "current"
    if not path.is_dir():
        raise RodokmenError("no_release", "Web ještě není sestavený.", "rodokmen web build")
    return opened(path.resolve())


def opened(path: Path) -> ReleaseDir:
    """A finished release in its place next to `media`; what it shows is what was made for it, the check saw to that."""
    if not (path / Edition.VSE.value / "index.html").is_file() or not is_release_id(path.name):
        raise RodokmenError("no_release", f"{path} není hotové vydání webu.", "rodokmen web build")
    return ReleaseDir(path, path.parent.parent / "media", frozenset(shown_media(path / Edition.VSE.value)))


def shown_media(folder: Path) -> Iterator[str]:
    """Names of the pictures and documents the pages of an edition use."""
    for file in folder.rglob("*"):
        if file.suffix in (".html", ".js", ".json"):
            yield from (m[1] for m in _SHOWN.finditer(file.read_text(encoding="utf-8")))
