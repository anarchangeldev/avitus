"""Writes that survive a power cut."""

import os
from collections.abc import Sequence
from pathlib import Path

from rodokmen.system import SYSTEM


def full_sync(fd: int) -> None:
    """Put the file on the disk, past the cache of the drive."""
    SYSTEM.full_sync(fd)


def sync_dirs(folders: Sequence[Path]) -> None:
    """Make the entries of the folders durable, and with them every file `os.fsync`ed before: the full sync of the
    last folder empties the cache of the whole drive, so one is enough (each costs milliseconds)."""
    if not SYSTEM.opens_folders:
        return
    for i, folder in enumerate(folders, start=1):
        fd = os.open(folder, os.O_RDONLY)
        try:
            (full_sync if i == len(folders) else os.fsync)(fd)
        finally:
            os.close(fd)
