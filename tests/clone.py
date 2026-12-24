"""Copies of folders that share their data with the source where the file system can do it."""

import ctypes
import os
import shutil
import sys
from pathlib import Path


def clone(source: Path, target: Path) -> None:
    """A file or a whole folder, with the times of the files; on macOS by one call instead of one for each file."""
    if sys.platform == "darwin" and ctypes.CDLL(None).clonefile(os.fsencode(source), os.fsencode(target), 0) == 0:
        return
    if source.is_dir():
        shutil.copytree(source, target, symlinks=True)
    else:
        shutil.copy2(source, target)
