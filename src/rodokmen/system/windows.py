"""Windows 10 and later."""

import _winapi
import ctypes
import msvcrt
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Sequence
from io import TextIOWrapper
from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.system.base import PYTHON, System

assert sys.platform == "win32"  # for the type checker


class WindowsSystem(System):
    ending_signals = (signal.SIGTERM, signal.SIGINT)
    new_group = subprocess.CREATE_NEW_PROCESS_GROUP
    opens_folders = False  # nor do their entries need a sync, NTFS keeps a journal of them
    python_names = ("python", "python3", "py")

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

    def argv(self, command: str) -> list[str]:
        """Split as the started program will do it."""
        count = ctypes.c_int()
        split = ctypes.windll.shell32.CommandLineToArgvW
        split.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
        split.restype = ctypes.POINTER(ctypes.c_wchar_p)
        parts = split(command, ctypes.byref(count))
        try:
            return [str(parts[i]) for i in range(count.value)]
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(parts, ctypes.c_void_p))

    def find_bash(self) -> str:
        """That of Git. The one on PATH may be of WSL: another system, where the brake is not."""
        chosen = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
        git = shutil.which("git")
        folders = Path(git).resolve().parents if git else ()
        for path in (*([Path(chosen)] if chosen else []), *(folder / "bin" / "bash.exe" for folder in folders)):
            if path.is_file():
                return str(path)
        raise RodokmenError("bash_missing", "Bash z Gitu pro Windows tady není.", "nainstaluj Git z git-scm.com")

    def shell_path(self, path: Path) -> str:
        """`C:\\x` is `/c/x` in the bash of Git."""
        drive = path.drive.removesuffix(":")
        return f"/{drive.lower()}{path.as_posix().removeprefix(path.drive)}" if len(drive) == 1 else path.as_posix()

    def launchers(self, name: str, command: Sequence[str], alone: str = "") -> dict[str, str]:
        """One for bash and one for `cmd.exe`, which finds a `.cmd` too. That one reads the file in the code page of the
        console, so the path of Python, often with the name of the user in it, waits in a variable."""
        _, *arguments = command
        start = f'"%{PYTHON}%" {subprocess.list2cmdline(arguments).replace("%", "%%")}'
        lines = ["@echo off", f"{start} %*", "exit /b %errorlevel%"]
        if alone:
            lines[1:1] = ['if not "%~1"=="" goto given', f"{start} {alone}", "exit /b %errorlevel%", ":given"]
        return super().launchers(name, command, alone) | {f"{name}.cmd": "\r\n".join([*lines, ""])}
