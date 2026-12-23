from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.conclusions import EventValue
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import PersonId
from rodokmen.queries.calendar import CALENDAR
from rodokmen.queries.era import era
from rodokmen.storage.store import Store
from tests.factories import evidence_chain, fact, person
from tests.project import make_project


def year(value: int) -> EventValue:
    return EventValue(date=GenDate(original=str(value), start=PartialDate(year=value)))


def test_calendar_is_in_order() -> None:
    assert [e.start for e in CALENDAR] == sorted(e.start for e in CALENDAR)
    assert all(e.end is None or e.start < e.end for e in CALENDAR)


def test_events_of_a_life_with_the_age(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001"),
        person("os-0001"),
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=year(1741)),
        fact(FactKind.DEATH, "tv-000002", "os-0001", value=year(1772)),
    )
    with Store.open(project) as store, store.read():
        output = era(store, PersonId("os-0001"))
    ages = {e.title.split(" ")[0]: (e.age_from, e.age_to) for e in output.events}
    assert ages["Sedmiletá"] == (15, 22)
    assert output.death_known
    assert ages["Hladomor"] == (30, 31)  # cut at the death
    assert all(e.start <= 1772 for e in output.events)
    assert "1756–1763" in output.as_text()


def test_an_unknown_death_is_said(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001"),
        person("os-0001"),
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=year(1741)),
    )
    with Store.open(project) as store, store.read():
        output = era(store, PersonId("os-0001"))
    assert not output.death_known
    assert output.events[-1].start <= 1741 + 80
    assert "Rok úmrtí přesně neznáme" in output.as_text()


def test_a_life_without_a_birth_year(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"))
    with Store.open(project) as store, store.read(), pytest.raises(RodokmenError, match="rok narození"):
        era(store, PersonId("os-0001"))
