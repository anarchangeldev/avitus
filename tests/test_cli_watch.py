from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rodokmen.archives import ADAPTERS
from rodokmen.archives.base import ArchiveContext, SearchResult, VolumeHit
from rodokmen.commands.watch import run_watch_add, run_watch_check, run_watch_remove
from rodokmen.errors import RodokmenError
from rodokmen.net.brake import Stopped
from rodokmen.net.clock import FakeClock
from tests.factories import person
from tests.project import make_project

START = datetime(2026, 12, 20, 10, 0, tzinfo=UTC).timestamp()


def book(id: str, frames: int | None = None) -> VolumeHit:
    return VolumeHit(id=id, title=f"Kniha {id}", frames=frames)


class Portal:
    name = "sample"
    site = "aron.vychodoceskearchivy.cz"

    def __init__(self) -> None:
        self.answers: dict[str, SearchResult | RodokmenError | Stopped] = {}

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        answer = self.answers[query]
        if isinstance(answer, RodokmenError | Stopped):
            raise answer
        return answer


@pytest.fixture
def portal(monkeypatch: pytest.MonkeyPatch) -> Portal:
    fake = Portal()
    monkeypatch.setitem(ADAPTERS, "sample", fake)  # pyright: ignore[reportArgumentType]
    return fake


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    make_project(tmp_path, person("os-0001"))
    return tmp_path


def add(folder: Path, query: str = "Lhota") -> None:
    run_watch_add(folder, "sample", query, ["os-0001"], clock=FakeClock(START))


def test_a_new_volume_is_reported_once(folder: Path, portal: Portal) -> None:
    portal.answers["Lhota"] = SearchResult(hits=(book("v1"),))
    add(folder)
    assert run_watch_check(folder, clock=FakeClock(START)).news == ()
    portal.answers["Lhota"] = SearchResult(hits=(book("v1"), book("v2")))
    output = run_watch_check(folder, clock=FakeClock(START))
    assert [(n.query, n.related, [v.id for v in n.volumes]) for n in output.news] == [("Lhota", ("os-0001",), ["v2"])]
    assert "Kniha v2" in output.as_text()
    assert run_watch_check(folder, clock=FakeClock(START)).news == ()


def test_a_volume_that_got_its_scans_is_news(folder: Path, portal: Portal) -> None:
    portal.answers["Lhota"] = SearchResult(hits=(book("v1", 0),))
    add(folder)
    portal.answers["Lhota"] = SearchResult(hits=(book("v1", 120),))
    assert [v.id for v in run_watch_check(folder, clock=FakeClock(START)).news[0].volumes] == ["v1"]


def test_a_volume_missing_once_is_not_news_when_it_returns(folder: Path, portal: Portal) -> None:
    portal.answers["Lhota"] = SearchResult(hits=(book("v1"), book("v2")))
    add(folder)
    portal.answers["Lhota"] = SearchResult(hits=(book("v1"),), complete=False, notes=("strana 2 chybí",))
    output = run_watch_check(folder, clock=FakeClock(START))
    assert "strana 2 chybí" in output.as_text()
    portal.answers["Lhota"] = SearchResult(hits=(book("v1"), book("v2")))
    assert run_watch_check(folder, clock=FakeClock(START)).news == ()


def test_an_incomplete_start_is_refused(folder: Path, portal: Portal) -> None:
    portal.answers["Lhota"] = SearchResult(hits=(book("v1"),), complete=False, notes=("strana 2 chybí",))
    with pytest.raises(RodokmenError, match="neúplný"):
        add(folder)


def test_a_failure_does_not_lose_the_news_of_the_others(folder: Path, portal: Portal) -> None:
    for query in ("Lhota", "Ves"):
        portal.answers[query] = SearchResult(hits=())
        add(folder, query)
    portal.answers["Lhota"] = Stopped("aron.vychodoceskearchivy.cz", "archiv je zastavený")
    portal.answers["Ves"] = SearchResult(hits=(book("v9"),))
    output = run_watch_check(folder, clock=FakeClock(START))
    assert [n.query for n in output.news] == ["Ves"]
    assert "archiv je zastavený" in output.as_text()


def test_the_same_watch_twice_and_remove(folder: Path, portal: Portal) -> None:
    portal.answers["Lhota"] = SearchResult(hits=())
    add(folder)
    with pytest.raises(RodokmenError, match="už se hlídá"):
        add(folder)
    run_watch_remove(folder, "sample", "Lhota")
    with pytest.raises(RodokmenError, match="nehlídá"):
        run_watch_remove(folder, "sample", "Lhota")
    assert run_watch_check(folder, clock=FakeClock(START)).checked == 0


def test_when_every_watch_fails_the_stop_is_passed_on(folder: Path, portal: Portal) -> None:
    portal.answers["Lhota"] = SearchResult(hits=())
    add(folder)
    portal.answers["Lhota"] = Stopped("aron.vychodoceskearchivy.cz", "archiv je zastavený")
    with pytest.raises(Stopped):
        run_watch_check(folder, clock=FakeClock(START))
