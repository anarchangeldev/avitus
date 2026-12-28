"""Tests of files that cannot be read."""

import os
import sys


def can_be_denied() -> bool:
    """Whether `chmod(0)` stops this user from reading: not root, and not on Windows."""
    return sys.platform != "win32" and os.geteuid() != 0
