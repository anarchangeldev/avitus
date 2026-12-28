"""Fake programs on PATH."""

import sys
from pathlib import Path

from rodokmen.system import SYSTEM


def put_program(folder: Path, name: str, body: str) -> None:
    """The program `name` that runs the shell commands `body`. Windows starts no scripts of sh, so a batch file does."""
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)
    if sys.platform == "win32":
        (folder / f"{name}.cmd").write_text(f'@"{SYSTEM.find_bash()}" "%~dp0{name}" %*\n', encoding="utf-8")
