"""Time behind an interface, so that tests of the brake never really wait."""

import threading
import time
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float:
        """Seconds since the epoch."""
        ...

    def sleep(self, s: float) -> None: ...

    def local(self, t: float) -> time.struct_time:
        """`t` in local time, for messages."""
        ...


class SystemClock:
    def now(self) -> float:
        return time.time()

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def local(self, t: float) -> time.struct_time:
        return time.localtime(t)


class FakeClock:
    """Clock for tests: `sleep` only moves the time and records itself in `slept`; local time is UTC everywhere."""

    def __init__(self, start: float) -> None:
        self._now = start
        self._lock = threading.Lock()
        self.slept: list[float] = []

    def now(self) -> float:
        return self._now

    def sleep(self, s: float) -> None:
        self.advance(s)
        self.slept.append(s)

    def advance(self, s: float) -> None:
        """Let time pass without anybody sleeping."""
        if s < 0:
            raise ValueError("time cannot go back")
        with self._lock:
            self._now += s

    def local(self, t: float) -> time.struct_time:
        return time.gmtime(t)
