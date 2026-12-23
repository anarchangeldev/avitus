"""Where files live inside a project (plan 2, decision 1): data/<kind>/<key>.json."""

import os
import re
import stat
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from rodokmen.errors import RodokmenError
from rodokmen.model.kinds import EntityKind

DATA_DIR = "data"
OLD_URLS = PurePosixPath(DATA_DIR, "old_urls.json")
ID_REDIRECTS = PurePosixPath(DATA_DIR, "id_redirects.json")
SITE_RELEASES = PurePosixPath(DATA_DIR, "site_releases.json")  # not in the index: nothing refers to it

_SUFFIX = ".json"
_ID = re.compile(r"([a-z]{2})-(\d+)")


def entity_path(kind: EntityKind, key: str) -> PurePosixPath:
    return PurePosixPath(DATA_DIR, kind.value, key + _SUFFIX)


def parse_entity_path(rel: PurePosixPath) -> tuple[EntityKind, str] | None:
    """Inverse of `entity_path`; dotfiles (temporary files) and foreign files give None."""
    if len(rel.parts) != 3 or rel.parts[0] != DATA_DIR:
        return None
    _, folder, name = rel.parts
    if name.startswith(".") or not name.endswith(_SUFFIX):
        return None
    try:
        kind = EntityKind(folder)
    except ValueError:
        return None
    return kind, name[: -len(_SUFFIX)]


def id_key(text: str) -> tuple[str, int, str]:
    """Sort key: IDs by prefix and number (`os-9999` before `os-10000`), anything else (paths) as text."""
    m = _ID.fullmatch(text)
    return (m[1], int(m[2]), text) if m else (text, -1, text)


def iter_entity_files(root: Path) -> Iterator[PurePosixPath]:
    """Relative paths of all entity files, by folder, IDs in numeric order.

    An entry of `data/` or of its folders that cannot be examined raises `storage_unreadable`, also a foreign one:
    a folder skipped silently would look like deleted entities."""
    found: list[tuple[str, str, PurePosixPath]] = []
    for folder in _entries(root, PurePosixPath(DATA_DIR)):
        for rel in _entries(root, folder):
            parsed = parse_entity_path(rel)
            if parsed is not None:
                found.append((folder.name, parsed[1], rel))
            elif not rel.name.startswith("."):
                stat_file(root, rel)
    yield from (rel for _, _, rel in sorted(found, key=lambda t: (t[0], id_key(t[1]))))


def stat_file(root: Path, rel: PurePosixPath) -> os.stat_result | None:
    """`stat` of `root / rel`, None when it does not exist; any other failure raises `storage_unreadable`."""
    try:
        return (root / rel).stat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _unreadable(rel, exc) from exc


def _entries(root: Path, folder: PurePosixPath) -> list[PurePosixPath]:
    """Entries of a folder; none when it does not exist or is not a folder."""
    st = stat_file(root, folder)
    if st is None or not stat.S_ISDIR(st.st_mode):
        return []
    try:
        return [folder / name for name in os.listdir(root / folder)]
    except OSError as exc:
        raise _unreadable(folder, exc) from exc


def _unreadable(rel: PurePosixPath, exc: OSError) -> RodokmenError:
    return RodokmenError(
        "storage_unreadable",
        f"{rel} nejde přečíst: {exc.strerror or exc}",
        hint=f"oprav nebo odstraň {rel} (práva, smyčka symlinků) a spusť příkaz znovu",
    )
