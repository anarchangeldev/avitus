"""ID allocation outside git (typy.md 9.2, návrh 5): a counter per prefix in the git common dir, shared by all
worktrees, guarded by `flock`. The counter only grows, so an ID is never handed out twice, even after a delete."""

import json
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import cast

from rodokmen.durable import full_sync, sync_dirs
from rodokmen.errors import RodokmenError
from rodokmen.git import git_output
from rodokmen.locks import locked
from rodokmen.model.ids import EntityId, parse_id
from rodokmen.system import SYSTEM


def id_state_dir(root: Path) -> Path:
    """`<git common dir>/rodokmen`; outside a git repository `root/.rodokmen`."""
    out = git_output(root, "rev-parse", "--git-common-dir")
    if out is None:
        return root / ".rodokmen"
    common = Path(out.strip())
    if not common.is_absolute():
        common = root / common
    return Path(os.path.normpath(common)) / "rodokmen"


def index_floor(conn: sqlite3.Connection) -> Callable[[str], int]:
    """Highest number per prefix over `entity.id`, `redirect.old` and `file.key` (a hand-broken file has no entity
    row, but its number must not be reused). Keys that are not IDs (site texts, lists) are ignored."""
    highest: dict[str, int] = {}
    for (text,) in conn.execute("select id from entity union select old from redirect union select key from file"):
        if not isinstance(text, str):
            continue
        try:
            i = parse_id(text)
        except ValueError:
            continue
        highest[i.prefix] = max(highest.get(i.prefix, 0), i.number)
    return lambda prefix: highest.get(prefix, 0)


def numbered[I: EntityId](cls: type[I], n: int) -> I:
    return cls(f"{cls.prefix}-{n:0{cls.digits}d}")


class IdAllocator:
    def __init__(self, state_dir: Path, floor: Callable[[str], int]) -> None:
        self._dir = state_dir
        self._floor = floor

    def next[I: EntityId](self, cls: type[I], block: int = 1) -> I:
        """A fresh ID; with `block` the first of so many consecutive ones, all of them the caller's."""
        last = self._update(cls.prefix, lambda current: max(current, self._floor(cls.prefix)) + block)
        return numbered(cls, last - block + 1)

    def raise_to(self, prefix: str, n: int) -> None:
        """Set the counter of `prefix` to `max(current, n)`: it never goes down."""
        if n < 0:
            raise ValueError(f"počítadlo {prefix} nemůže být záporné: {n}")
        self._update(prefix, lambda current: max(current, n))

    def _update(self, prefix: str, change: Callable[[int], int]) -> int:
        self._dir.mkdir(parents=True, exist_ok=True)
        counters_path = self._dir / "ids.json"
        with (self._dir / "ids.lock").open("a") as lock, locked(lock.fileno()):
            counters = _read_counters(counters_path) if counters_path.exists() else {}
            n = change(counters.get(prefix, 0))
            counters[prefix] = n
            tmp = counters_path.with_suffix(".json.tmp")
            with tmp.open("w", encoding="utf-8") as f:
                f.write(json.dumps(counters, sort_keys=True))
                f.flush()
                full_sync(f.fileno())
            SYSTEM.replace(tmp, counters_path)
            sync_dirs((self._dir,))  # the rename itself is durable: a crash cannot bring back a lower counter
        return n


def _read_counters(path: Path) -> dict[str, int]:
    """The counters per prefix; a broken file raises `ids_invalid`. Deleting it is the fix: the floor from the
    index keeps new IDs above every ID in the database and in the redirects (only the number of an entity deleted
    without a redirect may come back)."""
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:  # json.JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise _invalid(path, str(exc)) from exc
    if not isinstance(raw, dict):
        raise _invalid(path, "čekám objekt prefix → číslo")
    counters: dict[str, int] = {}
    for prefix, n in cast(dict[object, object], raw).items():
        if not isinstance(prefix, str) or not isinstance(n, int) or isinstance(n, bool):
            raise _invalid(path, f"položka {prefix!r}: {n!r} není prefix → číslo")
        counters[prefix] = n
    return counters


def _invalid(path: Path, detail: str) -> RodokmenError:
    return RodokmenError(
        "ids_invalid",
        f"Počítadlo ID {path} nejde přečíst: {detail}",
        hint=f"smaž {path}; nová ID pak navážou na nejvyšší ID v databázi",
    )
