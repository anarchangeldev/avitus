"""A closed terminal and `kill` as an exception, so that what takes a failed deployment back runs for them too.

Ctrl+C is one already, but only the first: another one must not stop the way back either. It cannot hold the process
for good, every command has its time limit and SIGKILL stays."""

import contextlib
import signal
import threading
from collections.abc import Generator
from types import FrameType
from typing import Final

_SIGNALS: Final = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)


class Interrupted(BaseException):
    """No `Exception`: nothing that turns a failure into a warning may swallow it."""


class Interrupts:
    def __init__(self) -> None:
        self._quiet = False

    def quiet(self) -> None:
        """Called where the way back begins: another signal must not stop it halfway."""
        self._quiet = True

    def arrived(self, number: int, _: FrameType | None) -> None:
        if not self._quiet:
            self.quiet()
            if number == signal.SIGINT:
                raise KeyboardInterrupt
            raise Interrupted(signal.Signals(number).name)


@contextlib.contextmanager
def signals_raised() -> Generator[Interrupts]:
    """The handlers of before come back at the end. One that was ignored (`nohup`) stays ignored."""
    interrupts = Interrupts()
    before = {}
    if threading.current_thread() is threading.main_thread():  # nowhere else may a handler be set
        before = {
            number: signal.signal(number, interrupts.arrived)
            for number in _SIGNALS
            if signal.getsignal(number) is not signal.SIG_IGN
        }
    try:
        yield interrupts
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
