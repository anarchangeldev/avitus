"""The operating system under the application. All that differs between the systems is behind `System`, each of them has
its own implementation, and `SYSTEM` is the one that runs. Nothing else asks for the name of the system."""

import sys
from typing import Final

from rodokmen.system.base import System


def _this_one() -> System:
    if sys.platform == "win32":
        from rodokmen.system.windows import WindowsSystem

        return WindowsSystem()
    if sys.platform == "darwin":
        from rodokmen.system.mac import MacSystem

        return MacSystem()
    from rodokmen.system.posix import PosixSystem

    return PosixSystem()


SYSTEM: Final[System] = _this_one()
