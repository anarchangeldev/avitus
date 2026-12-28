"""Windows 10 and later."""

import _winapi
import msvcrt
import os
import signal
import subprocess
import sys
from io import TextIOWrapper
from pathlib import Path

from rodokmen.system.base import System

assert sys.platform == "win32"  # for the type checker


class WindowsSystem(System):
    ending_signals = (signal.SIGTERM, signal.SIGINT)
    new_group = subprocess.CREATE_NEW_PROCESS_GROUP
    opens_folders = False  # nor do their entries need a sync, NTFS keeps a journal of them
    scripts_as_programs = False  # only an .exe is found by its bare name

    def use_utf8(self) -> None:
        """A pipe gets the code page of the system otherwise."""
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if isinstance(stream, TextIOWrapper):
                stream.reconfigure(encoding="utf-8")

    def take_lock(self, fd: int, at: int, *, wait: bool) -> None:
        os.lseek(fd, at, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except PermissionError as exc:
            raise BlockingIOError(exc.errno, "locked by another process") from exc

    def free_lock(self, fd: int, at: int) -> None:
        os.lseek(fd, at, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

    def point(self, link: Path, target: Path) -> None:
        """A junction: a symbolic link needs a right that people do not have. One cannot replace another at once."""
        if link.is_junction():
            link.unlink()
        _winapi.CreateJunction(str((link.parent / target).resolve()), str(link))

    def cache_folder(self) -> Path:
        local = os.environ.get("LOCALAPPDATA")
        return Path(local) if local else Path.home() / ".cache"

    def send(self, process: subprocess.Popen[bytes], signum: int, *, group: bool) -> None:
        """Ctrl+C reaches the program by itself and cannot be sent, anything else ends it."""
        if signum != signal.SIGINT:
            if group:
                self.end_group(process)
            else:
                process.terminate()

    def end_group(self, process: subprocess.Popen[bytes]) -> None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False)
        process.wait()
