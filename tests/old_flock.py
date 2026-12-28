"""How `tools/slusne.py` locks on each system, for the copies of it that the tests run beside the new brake."""

from typing import Final

FLOCK: Final = """
import os, time
if os.name == "nt":
    import msvcrt

    def flock(file, wait=True):
        while True:
            try:
                file.seek(0)
                return msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                if not wait:
                    raise BlockingIOError from None
                time.sleep(0.01)
else:
    import fcntl

    def flock(file, wait=True):
        fcntl.flock(file.fileno(), fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
"""
