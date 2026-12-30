"""What the application needs from the operating system."""

import os
import shlex
import signal
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path


class System(ABC):
    ending_signals: tuple[signal.Signals, ...]
    """Those that end a program: a closed terminal, `kill`, Ctrl+C."""
    new_group: int
    """`creationflags` that go with `start_new_session`, so that Ctrl+C does not reach the started program."""
    opens_folders: bool
    """A folder can be opened like a file: synced, or locked."""
    reuses_ports: bool = True
    """`SO_REUSEADDR` opens a port again right after its server ended, and only then."""
    python_names: tuple[str, ...] = ("python", "python3")
    """The names people start Python by."""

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

    def local_data(self) -> Path | None:
        """Where programs keep their data of the user, when it is not a folder in the home one."""
        return None

    @abstractmethod
    def point(self, link: Path, target: Path) -> None:
        """Make `link` lead to the folder `target`, given relative to the folder of the link; it may lead elsewhere."""

    def replace(self, source: Path | str, target: Path) -> None:
        """Rename over a file that may exist, at once: a reader gets the old one or the new one."""
        os.replace(source, target)

    def read(self, path: Path) -> bytes:
        """A file that somebody may `replace` right now."""
        return path.read_bytes()

    # ------------------------------------------------------------ processes

    @abstractmethod
    def send(self, process: subprocess.Popen[bytes], signum: int, *, group: bool) -> None:
        """Pass a signal on to a program, or to the whole `group` it leads."""

    @abstractmethod
    def end_group(self, process: subprocess.Popen[bytes]) -> None:
        """End a program started in a group of its own, with everything it started."""

    def argv(self, command: str) -> list[str]:
        """The arguments of a program started by one string without a shell."""
        return [command]

    # ------------------------------------------------------------ shells

    @abstractmethod
    def find_bash(self) -> str:
        """The bash for scripts of the user; `RodokmenError` when there is none."""

    def shell_path(self, path: Path) -> str:
        """The path as bash writes it."""
        return str(path)

    def launchers(self, name: str, command: Sequence[str], alone: str = "") -> dict[str, bytes]:
        """Files, by their name, that start `command` wherever a shell looks for the program `name`; the argument
        `alone` goes in when there is no other. The first of the command is this Python."""
        default = f"[ $# -gt 0 ] || set -- {shlex.quote(alone)}\n" if alone else ""
        return {name: f'#!/bin/sh\n{default}exec {shlex.join(command)} "$@"\n'.encode()}
