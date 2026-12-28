"""What the application needs from the operating system."""

import os
import signal
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path


class System(ABC):
    ending_signals: tuple[signal.Signals, ...]
    """Those that end a program: a closed terminal, `kill`, Ctrl+C."""
    new_group: int
    """`creationflags` that go with `start_new_session`, so that Ctrl+C does not reach the started program."""
    opens_folders: bool
    """A folder can be opened like a file: synced, or locked."""
    scripts_as_programs: bool
    """A shell script on PATH can stand in for a program of the same name."""

    def use_utf8(self) -> None:  # noqa: B027 - most systems have nothing to do
        """Make the standard streams speak UTF-8, as Claude and the hooks do."""

    # ------------------------------------------------------------ files

    def full_sync(self, fd: int) -> None:
        """Put the written data on the disk, past the cache of the drive."""
        os.fsync(fd)

    @abstractmethod
    def take_lock(self, fd: int, at: int, *, wait: bool) -> None:
        """An exclusive lock of an open file; `BlockingIOError` when another one holds it. A system that cannot `wait`
        raises too. `at` is the byte to lock where the whole file cannot be."""

    @abstractmethod
    def free_lock(self, fd: int, at: int) -> None: ...

    @abstractmethod
    def point(self, link: Path, target: Path) -> None:
        """Make `link` lead to the folder `target`, given relative to the folder of the link; it may lead elsewhere."""

    @abstractmethod
    def cache_folder(self) -> Path:
        """Where the user's programs keep what they can do without."""

    # ------------------------------------------------------------ processes

    @abstractmethod
    def send(self, process: subprocess.Popen[bytes], signum: int, *, group: bool) -> None:
        """Pass a signal on to a program, or to the whole `group` it leads."""

    @abstractmethod
    def end_group(self, process: subprocess.Popen[bytes]) -> None:
        """End a program started in a group of its own, with everything it started."""
