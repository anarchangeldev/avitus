"""Locks between processes. The system frees them when the process ends.

A lock belongs to an open file, so two files opened by one process stand against each other too. On Windows nobody else
can even read the locked byte: a file that others read meanwhile is locked with `at=BEYOND`."""

import contextlib
import hashlib
import math
import os
import tempfile
import time
from collections.abc import Generator
from pathlib import Path
from typing import Final

from rodokmen.system import SYSTEM

BEYOND: Final = 2**30  # past the end of any file locked here; a byte that is not there can be locked
_POLL_S: Final = 0.05


def lock(fd: int, *, timeout_s: float = math.inf, at: int = 0) -> None:
    """Take the exclusive lock; `BlockingIOError` when somebody else still holds it after `timeout_s`."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            return SYSTEM.take_lock(fd, at, wait=timeout_s == math.inf)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(_POLL_S)


def unlock(fd: int, *, at: int = 0) -> None:
    SYSTEM.free_lock(fd, at)


@contextlib.contextmanager
def locked(fd: int, *, at: int = 0) -> Generator[None]:
    """Hold the lock during the block, however long it takes to get it."""
    lock(fd, at=at)
    try:
        yield
    finally:
        unlock(fd, at=at)


def open_folder(folder: Path) -> int:
    """A descriptor to lock the folder by: the folder itself, so no file is left in it, else a file outside."""
    if SYSTEM.opens_folders:
        return os.open(folder, os.O_RDONLY)
    name = hashlib.sha256(os.path.normcase(folder.resolve()).encode()).hexdigest()[:16]
    return os.open(Path(tempfile.gettempdir()) / f"rodokmen-{name}.lock", os.O_RDWR | os.O_CREAT)
