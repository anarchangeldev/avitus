from collections.abc import Callable
from pathlib import Path

import pytest

from rodokmen.archives.queue import Queued, parse_frames, run_queue
from rodokmen.errors import RodokmenError
from rodokmen.net.brake import Stopped, StoppedSite
from rodokmen.net.clock import FakeClock

SITE = "archiv.example.org"
OURS = "3 nepovedená spojení za sebou (TimeoutError) – vázne naše připojení, archiv neodpovídá, nebo nás zablokoval"
HOUR = 3600.0


class Archive:
    """Gives the frames; `trouble` is raised first, one by one."""

    def __init__(self, folder: Path, clock: FakeClock, *trouble: BaseException) -> None:
        self.folder, self.clock, self.trouble = folder, clock, list(trouble)
        self.asked: list[tuple[int, float]] = []
        self.reason = OURS
        self.start = clock.now()

    def path(self, frame: int) -> Path:
        return self.folder / f"sn{frame}.jpg"

    def get(self, frame: int) -> None:
        self.asked.append((frame, self.clock.now() - self.start))
        if self.trouble:
            raise self.trouble.pop(0)
        self.path(frame).touch()

    def stop_of(self, site: str) -> StoppedSite | None:
        until = self.start + HOUR
        return StoppedSite(site=site, until=until, until_text="10:00", reason=self.reason, since=None, order=1)

    def run(self, *frames: int, online: Callable[[], bool] = lambda: True, patience_s: float = 8 * HOUR) -> Queued:
        return run_queue(
            frames,
            path=self.path,
            get=self.get,
            stop_of=self.stop_of,
            online=online,
            clock=self.clock,
            patience_s=patience_s,
        )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(1_800_000_000)


def test_frames() -> None:
    assert parse_frames("20-22, 30,21") == (20, 21, 22, 30)
    for wrong in ("", "a", "5-3", "1-41", "1-30,50-70"):
        with pytest.raises(RodokmenError):
            parse_frames(wrong)


def test_downloads_what_is_missing(tmp_path: Path, clock: FakeClock) -> None:
    archive = Archive(tmp_path, clock)
    archive.path(2).touch()
    assert archive.run(1, 2, 3) == Queued(done=(1, 3), kept=(2,))
    assert [frame for frame, _ in archive.asked] == [1, 3]


def test_bad_connection_asks_nobody(tmp_path: Path, clock: FakeClock) -> None:
    archive = Archive(tmp_path, clock)
    looks = iter([False, False, True])
    assert archive.run(1, online=lambda: next(looks)).done == (1,)
    assert archive.asked == [(1, 120)]


def test_failed_connection_is_tried_again(tmp_path: Path, clock: FakeClock) -> None:
    archive = Archive(tmp_path, clock, RodokmenError("network", "neodpovídá"))
    assert archive.run(1).done == (1,)
    assert len(archive.asked) == 2


def test_waits_for_the_end_of_a_stop_after_failed_connections(tmp_path: Path, clock: FakeClock) -> None:
    archive = Archive(tmp_path, clock, Stopped(SITE, "zastavený"))
    assert archive.run(1).done == (1,)
    assert archive.asked[1][1] > HOUR


def test_refusal_by_the_archive_ends_it(tmp_path: Path, clock: FakeClock) -> None:
    archive = Archive(tmp_path, clock, Stopped(SITE, "zastavený"))
    archive.reason = "HTTP 429"
    result = archive.run(1, 2)
    assert result.stopped and result.failure is not None and len(archive.asked) == 1


def test_other_error_ends_it(tmp_path: Path, clock: FakeClock) -> None:
    result = Archive(tmp_path, clock, RodokmenError("no_frame", "snímek není")).run(1, 2)
    assert result.failure is not None and result.failure.error == "no_frame" and not result.stopped


def test_patience_ends(tmp_path: Path, clock: FakeClock) -> None:
    archive = Archive(tmp_path, clock)
    result = archive.run(1, online=lambda: False, patience_s=HOUR)
    assert result.failure is not None and archive.asked == [] and clock.now() - archive.start <= HOUR
    assert Archive(tmp_path, clock, Stopped(SITE, "zastavený")).run(1, patience_s=HOUR / 2).stopped
