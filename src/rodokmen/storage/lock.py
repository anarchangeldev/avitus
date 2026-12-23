"""Write lock of a project (návrh 5): one writer at a time, `flock` on `.rodokmen/write.lock`.

The lock is per worktree (each has its own `data/` and index); ID allocation has its own lock shared by all
worktrees (`storage.ids`)."""

import contextlib
import fcntl
import time
from collections.abc import Generator
from pathlib import Path

from rodokmen.errors import RodokmenError

LOCK_PATH = ".rodokmen/write.lock"
_POLL_S = 0.05


@contextlib.contextmanager
def write_lock(root: Path, timeout_s: float = 30.0) -> Generator[None]:
    """Hold the exclusive write lock; wait at most `timeout_s`, then raise `write_locked`."""
    path = root / LOCK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_s
    with path.open("a") as f:
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RodokmenError(
                        "write_locked",
                        f"Do projektu {root} právě zapisuje jiný proces (čekal jsem {timeout_s:g} s).",
                        hint="jiná session právě zapisuje; zkus to za chvíli",
                    ) from None
                time.sleep(_POLL_S)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
