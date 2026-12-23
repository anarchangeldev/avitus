import time

import pytest

from rodokmen.net.clock import Clock, FakeClock, SystemClock


def test_fake_clock_only_moves_time() -> None:
    clock = FakeClock(1000.0)
    clock.sleep(2.5)
    clock.advance(60)
    assert clock.now() == 1062.5
    assert clock.slept == [2.5]


def test_fake_clock_local_does_not_depend_on_the_machine() -> None:
    assert time.strftime("%Y-%m-%d %H:%M", FakeClock(0).local(86400 + 3600)) == "1970-01-02 01:00"


def test_fake_clock_refuses_negative_sleep_like_the_real_one() -> None:
    for clock in (FakeClock(0), SystemClock()):
        with pytest.raises(ValueError):
            clock.sleep(-1)


def test_system_clock() -> None:
    clock: Clock = SystemClock()
    before = time.time()
    clock.sleep(0)
    assert before <= clock.now() <= time.time()
    assert clock.local(before) == time.localtime(before)
