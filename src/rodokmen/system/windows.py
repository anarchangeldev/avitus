"""Windows 10 and later."""

import _winapi
import ctypes
import msvcrt
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from io import TextIOWrapper
from pathlib import Path

from rodokmen.system.base import System

assert sys.platform == "win32"  # for the type checker

_PATIENCE_S = 2.0


class WindowsSystem(System):
    ending_signals = (signal.SIGTERM, signal.SIGINT)
    new_group = subprocess.CREATE_NEW_PROCESS_GROUP
    opens_folders = False  # nor do their entries need a sync, NTFS keeps a journal of them
    reuses_ports = False  # it would let two servers have one port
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

    def local_data(self) -> Path | None:
        """Not for what the application shares: the Claude application has a copy of its own of this folder."""
        folder = os.environ.get("LOCALAPPDATA")
        return Path(folder) if folder else None

    def point(self, link: Path, target: Path) -> None:
        """A junction: a symbolic link needs a right that people do not have. One cannot replace another at once."""
        if link.is_junction():
            link.unlink()
        _winapi.CreateJunction(str((link.parent / target).resolve()), str(link))

    def replace(self, source: Path | str, target: Path) -> None:
        """Nobody may have the target open meanwhile, not even to read it, such as an antivirus."""
        _patiently(lambda: os.replace(source, target))

    def read(self, path: Path) -> bytes:
        return _patiently(path.read_bytes)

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
        raise _missing("bash_missing", "Bash z Gitu pro Windows tady není.", "nainstaluj Git z git-scm.com")

    def shell_path(self, path: Path) -> str:
        """`C:\\x` is `/c/x` in the bash of Git."""
        drive = path.drive.removesuffix(":")
        return f"/{drive.lower()}{path.as_posix().removeprefix(path.drive)}" if len(drive) == 1 else path.as_posix()

    def launchers(self, name: str, command: Sequence[str], alone: str = "") -> dict[str, bytes]:
        """One for bash, and a copy of the application for the rest: only an `.exe` stands in for `curl.exe` too. The
        application knows by its name what to do, see `shell_env.stand_in`."""
        program = Path(sys.executable).with_name("avitus.exe")
        try:
            return super().launchers(name, command, alone) | {f"{name}.exe": program.read_bytes()}
        except OSError as exc:
            raise _missing("launcher_missing", f"Chybí {program}.", "nainstaluj Avitus znovu") from exc


def _patiently[T](do: Callable[[], T]) -> T:
    """Again while somebody else holds the file."""
    deadline = time.monotonic() + _PATIENCE_S
    while True:
        try:
            return do()
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.005)


def _missing(code: str, message: str, hint: str) -> Exception:
    from rodokmen.errors import RodokmenError  # only now: the guard runs before every command and has to be quick

    return RodokmenError(code, message, hint)
