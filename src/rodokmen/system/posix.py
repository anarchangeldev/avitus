"""Linux, and what macOS has in common with it."""

import fcntl
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from rodokmen.system.base import System

assert sys.platform != "win32"  # for the type checker


class PosixSystem(System):
    ending_signals = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
    new_group = 0  # `start_new_session` does it alone
    opens_folders = True

    def take_lock(self, fd: int, at: int, *, wait: bool) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)

    def free_lock(self, fd: int, at: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

    def point(self, link: Path, target: Path) -> None:
        aside = link.with_name(f".{link.name}-{target.name}")
        aside.unlink(missing_ok=True)
        aside.symlink_to(target)
        os.replace(aside, link)  # at once: the link always leads somewhere

    def cache_folder(self) -> Path:
        return Path.home() / ".cache"

    def send(self, process: subprocess.Popen[bytes], signum: int, *, group: bool) -> None:
        if group:
            os.killpg(process.pid, signum)
        else:
            process.send_signal(signum)

    def end_group(self, process: subprocess.Popen[bytes]) -> None:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait()

    def find_bash(self) -> str:
        return shutil.which("bash") or "bash"
