from pathlib import Path

import pytest
from pydantic import ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.conclusions import EventValue
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import PersonId
from rodokmen.queries.calendar import OWN_FILE, HistoricEvent, calendar, calendar_of, renumbering
from rodokmen.queries.era import era
from rodokmen.storage.store import Store
from tests.factories import evidence_chain, fact, person
from tests.project import make_project


def year(value: int) -> EventValue:
    return EventValue(date=GenDate(original=str(value), start=PartialDate(year=value)))


def test_calendar_is_in_order() -> None:
    assert [e.start for e in calendar()] == sorted(e.start for e in calendar())
    assert all(e.end is None or e.start < e.end for e in calendar())


@pytest.mark.parametrize(
    "wrong", [{"kind": "milník"}, {"kind": "hledání", "short": "změna"}, {"kind": "hledání", "end": 1800}]
)
def test_an_event_is_whole(wrong: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        HistoricEvent.model_validate({"start": 1800, "title": "Změna", **wrong})


def test_a_project_adds_its_own_events(tmp_path: Path) -> None:
    assert calendar_of(tmp_path) == calendar()
    own = '[[events]]\nstart = 1833\ntitle = "Požár"\nkind = "zajímavost"\nshort = "obec vyhořela"\n'
    (tmp_path / OWN_FILE).write_text(own, encoding="utf-8")
    events = calendar_of(tmp_path)
    assert len(events) == len(calendar()) + 1 and "Požár" in {e.title for e in events}
    assert [e.start for e in events] == sorted(e.start for e in events)
    (tmp_path / OWN_FILE).write_text("[[events]]\nstart = 1833\n", encoding="utf-8")
    with pytest.raises(RodokmenError, match="nejde přečíst"):
        calendar_of(tmp_path)


def test_advice_needs_a_source() -> None:
    with pytest.raises(ValidationError, match="patří k sobě"):
        HistoricEvent.model_validate(
            {"start": 1800, "title": "Změna", "kind": "hledání", "affects": ["domy"], "advice": "Ověř dům."}
        )


@pytest.mark.parametrize(
    ("land", "one", "other", "crosses"),
    [
        ("Česko", 1790, 1830, True),
        (None, 1830, 1790, True),
        ("Česko", 1780, 1795, False),
        ("Česko", 1815, 1840, False),
        ("Rakousko", 1790, 1830, False),
        ("Česko", 1805, 1805, False),
    ],
)
def test_houses_were_renumbered_about_1805(land: str | None, one: int, other: int, crosses: bool) -> None:
    assert (renumbering(land, one, other) is not None) is crosses


def test_events_of_a_life_with_the_age(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001"),
        person("os-0001"),
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=year(1741)),
        fact(FactKind.DEATH, "tv-000002", "os-0001", value=year(1772)),
    )
    with Store.open(project) as store, store.read():
        output = era(store, project, PersonId("os-0001"))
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
        output = era(store, project, PersonId("os-0001"))
    assert not output.death_known
    assert output.events[-1].start <= 1741 + 80
    assert "Rok úmrtí přesně neznáme" in output.as_text()


def test_a_life_without_a_birth_year(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"))
    with Store.open(project) as store, store.read(), pytest.raises(RodokmenError, match="rok narození"):
        era(store, project, PersonId("os-0001"))


def test_what_changed_the_registers_comes_with_advice(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001"),
        person("os-0001"),
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=year(1780)),
        fact(FactKind.DEATH, "tv-000002", "os-0001", value=year(1840)),
    )
    with Store.open(project) as store, store.read():
        output = era(store, project, PersonId("os-0001"))
    assert "k hledání: " in output.as_text()


def test_events_of_another_land_or_group_are_left_out(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001"),
        person("os-0001"),
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=year(1780)),
    )
    with Store.open(project) as store, store.read():
        shown = {e.title for e in era(store, project, PersonId("os-0001")).events}
    left_out = {e.title for e in calendar() if 1780 <= e.start <= 1860 and (e.only or e.lands == ("Slovensko",))}
    assert left_out and not shown & left_out
