"""The current search (plan 4, decision 4): `.rodokmen/current_search`, one per worktree and outside git; the
environment variable `RODOKMEN_SEARCH` overrides it (a helper works for the search of the main session).

Only the ID is kept here: the search may be closed or deleted meanwhile, whoever needs a running one checks it."""

import os
from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SearchId

CURRENT_PATH = ".rodokmen/current_search"
SEARCH_ENV = "RODOKMEN_SEARCH"


def current_search(root: Path) -> SearchId | None:
    """The search from the environment, else from the file."""
    return env_search() or stored_search(root)


def env_search() -> SearchId | None:
    """The search from the environment, whatever the file says."""
    text = os.environ.get(SEARCH_ENV, "").strip()
    return _parse(text, f"proměnná {SEARCH_ENV}", f"oprav nebo zruš {SEARCH_ENV}") if text else None


def stored_search(root: Path) -> SearchId | None:
    """The search from the file, whatever the environment says."""
    try:
        text = (root / CURRENT_PATH).read_text(encoding="utf-8", errors="replace").strip()
    except FileNotFoundError:
        return None
    return _parse(text, CURRENT_PATH, f"smaž {CURRENT_PATH}") if text else None


def set_current_search(root: Path, id: SearchId | None) -> None:
    """Write the file, or delete it (`None`); the environment stays as it is."""
    path = root / CURRENT_PATH
    if id is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(f"{id}\n", encoding="utf-8")
    os.replace(tmp, path)  # the brake reads the file at any moment


def _parse(text: str, where: str, hint: str) -> SearchId:
    try:
        return SearchId(text)
    except ValueError as exc:
        raise RodokmenError("bad_current_search", f"{where}: {exc}", hint=hint) from exc
