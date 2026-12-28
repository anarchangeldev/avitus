"""Tests of files and folders that this user may not read or write."""

import os
import sys
from pathlib import Path

import pytest


def can_be_denied() -> bool:
    """Whether `chmod` stops this user: not root, and not on Windows."""
    return sys.platform != "win32" and os.geteuid() != 0


def deny(path: Path, bits: int = 0) -> None:
    """`chmod` to less than the test needs; where that stops nobody, the test is skipped."""
    if not can_be_denied():
        pytest.skip("chmod stops nobody here")
    path.chmod(bits)
