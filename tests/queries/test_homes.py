from pathlib import Path

import pytest

from rodokmen.model.common import Place
from rodokmen.model.conclusions import EventValue
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import CoordsSource, FactKind
from rodokmen.model.ids import PersonId, PlaceId
from rodokmen.model.values import Coords, PlaceRef
from rodokmen.queries.calendar import HistoricEvent, calendar
from rodokmen.queries.era import era
from rodokmen.queries.homes import Home, Homes
from rodokmen.queries.lands import land_of
from rodokmen.storage.store import Store
from tests.factories import evidence_chain, fact, person, place
from tests.project import make_project

CZECH, AMERICA = "Česko", "USA"


def home(year: int | None, land: str | None, *areas: str) -> Home:
    return Home(year=year, land=land, areas=frozenset(areas))


def event(start: int, **more: object) -> HistoricEvent:
    return HistoricEvent.model_validate({"start": start, "title": "Něco", "kind": "hledání", **more})


HERE = event(1950)
THERE = event(1950, lands=["USA"])
WORLD = event(1950, lands=["svět"])


def lived(homes: Homes, *events: HistoricEvent) -> list[bool]:
    return [homes.lived_through(e, e.start) for e in events]


def test_an_event_without_lands_is_of_the_czech_lands_and_slovakia() -> None:
    assert lived(Homes((home(1920, CZECH),)), HERE, THERE, WORLD) == [True, False, True]
    assert lived(Homes((home(1920, "Slovensko"),)), HERE, THERE, WORLD) == [True, False, True]
    assert lived(Homes((home(1920, AMERICA),)), HERE, THERE, WORLD) == [False, True, True]
    assert lived(Homes((home(1920, "Německo"),)), HERE, THERE, WORLD) == [False, False, True]


def test_nothing_known_is_taken_for_czechia() -> None:
    assert lived(Homes(()), HERE, THERE) == [True, False]
    assert lived(Homes((home(1920, None),)), HERE, THERE) == [True, False]


def test_an_emigrant_by_the_year() -> None:
    homes = Homes((home(1870, CZECH), home(1915, AMERICA)), left=(1905,))
    assert homes.lands_at(1900) == {CZECH}
    assert homes.lands_at(1910) == {AMERICA}
    assert homes.lands_at(1920) == {AMERICA}


def test_between_two_lands_what_either_lived_through() -> None:
    homes = Homes((home(1870, CZECH), home(1960, AMERICA)))
    assert homes.lands_at(1950) == {CZECH, AMERICA}
    assert lived(homes, HERE, THERE, WORLD) == [True, True, True]


def test_who_left_nobody_knows_where_has_no_events_of_home() -> None:
    homes = Homes((home(1870, CZECH),), left=(1905,))
    assert homes.lived_through(event(1900), 1900)
    assert lived(homes, HERE, THERE, WORLD) == [False, False, True]


def test_a_place_whose_land_is_unknown_changes_nothing() -> None:
    assert Homes((home(1910, AMERICA), home(1970, None))).lands_at(1970) == {AMERICA}


def test_a_region_only_when_they_lived_there() -> None:
    fire = event(1871, regions=["Chicago"])
    assert Homes((home(1860, AMERICA, "Chicago"),)).lived_through(fire, 1871)
    later = Homes((home(1860, CZECH, "Lhota"), home(1880, CZECH, "Lhota"), home(1890, AMERICA, "Chicago")))
    assert not later.lived_through(fire, 1871)


def dated(year: int, at: str | None) -> EventValue:
    date = GenDate(original=str(year), start=PartialDate(year=year))
    return EventValue(date=date, place=PlaceRef(place=PlaceId(at)) if at else None)


def town(id: str, name: str, label: str) -> Place:
    return place(id, name, coords=Coords(lat=1, lon=1, source=CoordsSource.MANUAL, label=label))


@pytest.mark.parametrize("emigrated", [True, False])
def test_the_era_follows_the_person(tmp_path: Path, emigrated: bool) -> None:
    left = [fact(FactKind.EMIGRATION, "tv-000003", "os-0001", value=dated(1905, None))] if emigrated else []
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001"),
        person("os-0001"),
        town("mi-0901", "Lhota", "Lhota, okres Kolín, Česko"),
        town("mi-0902", "Chicago", "Chicago, Cook County, Illinois, USA"),
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=dated(1860, "mi-0901")),
        fact(FactKind.DEATH, "tv-000002", "os-0001", value=dated(1930, "mi-0902")),
        *left,
    )
    with Store.open(project) as store, store.read():
        titles = {e.title for e in era(store, project, PersonId("os-0001")).events}
    assert "Otevření Národního divadla" in titles
    assert ("Vznik Československa" in titles) is not emigrated  # nobody knows when they moved: rather told than missing
    assert "Spojené státy vstupují do první světové války" in titles
    assert "Velká hospodářská krize" in titles


def test_the_first_world_war_was_not_only_in_the_lands_the_calendar_knows() -> None:
    [war] = [e for e in calendar() if e.title == "První světová válka"]
    assert Homes((home(1869, CZECH), home(1916, "Maďarsko"))).lived_through(war, 1914)


def test_the_common_calendar_tells_america_its_own() -> None:
    american = [e for e in calendar() if e.lands == ("USA",)]
    assert len(american) > 8 and all(e.sources for e in american)


@pytest.mark.parametrize(
    ("label", "land"),
    [
        ("Lhota, okres Kolín, Česko", "Česko"),
        ("Lhota, okres Kolín", None),
        ("Lhota, Plzeňský kraj", None),
        ("Lhota čp. 5 (souřadnice z mapy, heslo Horní dvůr)", None),
    ],
)
def test_a_district_is_no_land(tmp_path: Path, label: str, land: str | None) -> None:
    with Store.open(make_project(tmp_path, town("mi-0901", "Lhota", label))) as store, store.read():
        assert land_of(store, PlaceId("mi-0901")) == land
