"""The current search (plan 4, decision 4), outside git: one per session, so that two sessions in one folder never
write into the search of each other. A session of Claude Code is told by its variable `CLAUDE_CODE_SESSION_ID` and has
`.rodokmen/current_search-<session>`; whoever has none shares `.rodokmen/current_search`. The environment variable
`RODOKMEN_SEARCH` overrides both (work on the search of somebody else).

Only the ID is kept here: the search may be closed or deleted meanwhile, whoever needs a running one checks it."""

import os
import re
from collections.abc import Iterator
from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SearchId
from rodokmen.system import SYSTEM

CURRENT_PATH = ".rodokmen/current_search"
SEARCH_ENV = "RODOKMEN_SEARCH"
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"

_SESSION = re.compile(r"[A-Za-z0-9_-]{1,100}")


def session_id() -> str | None:
    """The session of Claude Code this runs in."""
    id = os.environ.get(SESSION_ENV, "")
    return id if _SESSION.fullmatch(id) else None


def in_session() -> bool:
    return session_id() is not None


def current_path() -> str:
    """The file of this session, relative to the project."""
    return f"{CURRENT_PATH}-{os.environ[SESSION_ENV]}" if in_session() else CURRENT_PATH


def current_search(root: Path) -> SearchId | None:
    """The search from the environment, else from the file."""
    return env_search() or stored_search(root)


def env_search() -> SearchId | None:
    """The search from the environment, whatever the file says."""
    text = os.environ.get(SEARCH_ENV, "").strip()
    return _parse(text, f"proměnná {SEARCH_ENV}", f"oprav nebo zruš {SEARCH_ENV}") if text else None


def stored_search(root: Path) -> SearchId | None:
    """The search from the file of this session, whatever the environment says."""
    return _read(root / current_path())


def all_stored(root: Path) -> Iterator[tuple[Path, SearchId]]:
    """The files of all sessions with their searches; one that cannot be read is left out."""
    for path in sorted((root / CURRENT_PATH).parent.glob(f"{Path(CURRENT_PATH).name}*")):
        if path.suffix == ".tmp":
            continue
        try:
            id = _read(path)
        except (RodokmenError, OSError):
            continue
        if id is not None:
            yield path, id


def set_current_search(root: Path, id: SearchId | None) -> None:
    """Write the file of this session, or delete it (`None`); the environment stays as it is."""
    set_stored(root / current_path(), id)


def set_stored(path: Path, id: SearchId | None) -> None:
    if id is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(f"{id}\n", encoding="utf-8")
    SYSTEM.replace(tmp, path)  # the brake reads the file at any moment


def _read(path: Path) -> SearchId | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except FileNotFoundError:
        return None
    where = f".rodokmen/{path.name}"
    return _parse(text, where, f"smaž {where}") if text else None


def _parse(text: str, where: str, hint: str) -> SearchId:
    try:
        return SearchId(text)
    except ValueError as exc:
        raise RodokmenError("bad_current_search", f"{where}: {exc}", hint=hint) from exc
