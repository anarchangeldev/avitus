"""macOS: `os.fsync` only hands the data to the drive, which may keep them in its cache."""

import errno
import fcntl
import os
import sys
from typing import Final

from rodokmen.system.posix import PosixSystem  # pyright: ignore - not there on Windows

assert sys.platform != "win32"  # for the type checker

_FULL_SYNC: Final = 51  # F_FULLFSYNC: asks the drive to put everything it holds on the disk
_REFUSED: Final = (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOTTY, errno.ENOSYS)  # by a file system


class MacSystem(PosixSystem):
    def full_sync(self, fd: int) -> None:
        """`os.fsync` where the file system does not take the full one. Any other error is raised: a second try would
        report success for data that were lost."""
        try:
            fcntl.fcntl(fd, _FULL_SYNC)
        except OSError as exc:
            if exc.errno not in _REFUSED:
                raise
            os.fsync(fd)
