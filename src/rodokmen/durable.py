"""Writes that survive a power cut. On macOS `os.fsync` only hands the data to the drive, which may keep them in its
cache; `F_FULLFSYNC` asks the drive to put everything it holds on the disk."""

import errno
import fcntl
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_REFUSED: Final = (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOTTY, errno.ENOSYS)  # by a file system


def full_sync(fd: int) -> None:
    """`F_FULLFSYNC` where the system has it and the file system takes it, else `os.fsync`. Any other error is
    raised: a second try would report success for data that were lost."""
    command: int | None = getattr(fcntl, "F_FULLFSYNC", None)
    if command is not None:
        try:
            fcntl.fcntl(fd, command)
            return
        except OSError as exc:
            if exc.errno not in _REFUSED:
                raise
    os.fsync(fd)


def sync_dirs(folders: Sequence[Path]) -> None:
    """Make the entries of the folders durable, and with them every file `os.fsync`ed before: the full sync of the
    last folder empties the cache of the whole drive, so one is enough (each costs milliseconds)."""
    for i, folder in enumerate(folders, start=1):
        fd = os.open(folder, os.O_RDONLY)
        try:
            (full_sync if i == len(folders) else os.fsync)(fd)
        finally:
            os.close(fd)
