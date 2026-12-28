"""Write lock of a project (návrh 5): one writer at a time, a lock on `.rodokmen/write.lock`.

The lock is per worktree (each has its own `data/` and index); ID allocation has its own lock shared by all
worktrees (`storage.ids`)."""

import contextlib
from collections.abc import Generator
from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.locks import lock, unlock

LOCK_PATH = ".rodokmen/write.lock"


@contextlib.contextmanager
def write_lock(root: Path, timeout_s: float = 30.0) -> Generator[None]:
    """Hold the exclusive write lock; wait at most `timeout_s`, then raise `write_locked`."""
    path = root / LOCK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        try:
            lock(f.fileno(), timeout_s=timeout_s)
        except BlockingIOError:
            raise RodokmenError(
                "write_locked",
                f"Do projektu {root} právě zapisuje jiný proces (čekal jsem {timeout_s:g} s).",
                hint="jiná session právě zapisuje; zkus to za chvíli",
            ) from None
        try:
            yield
        finally:
            unlock(f.fileno())
