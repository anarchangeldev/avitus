from pathlib import Path

import pytest

from rodokmen.model.common import Place
from rodokmen.model.conclusions import AttributeValue, EventFact, EventValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import PlaceId, RecordId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Record
from rodokmen.model.values import PlaceRef
from rodokmen.site.model import Edition, MapEvent
from rodokmen.site.places import GENERATION, map_events, map_places
from tests.factories import fact
from tests.site.family import PLACES, numbers, pid
from tests.site.project import sampled, site_context
from tests.site.sample import sample_entities, sample_site


@pytest.mark.parametrize("edition", list(Edition))
def test_places_come_to_the_sample(tmp_path: Path, edition: Edition) -> None:
    with site_context(tmp_path, edition) as ctx:
        got = map_places(ctx)
    for place, expected in zip(got, sample_site(edition).places, strict=True):
        assert (place.name, place.lat, place.lon) == (expected.name, expected.lat, expected.lon)
        assert [g.line for g in place.groups] == [g.line for g in expected.groups]
        for group, wanted in zip(place.groups, expected.groups, strict=True):
            assert {p.id for p in group.persons} == {p.id for p in wanted.persons}
    assert got[0].years == "1850–2015"


def test_place_takes_coordinates_of_its_parent(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.PREHLED) as ctx:
        inside = next(p for p in map_places(ctx) if p.name == "Lhotka")
    assert (inside.lat, inside.lon) == (PLACES[1].lat, PLACES[1].lon)


def test_place_without_any_coordinates_is_not_on_the_map(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.PREHLED, sampled(Place, "mi-0001", coords=None)) as ctx:
        assert [p.name for p in map_places(ctx)] == ["Smyšlenec"]


def test_map_has_no_living_people(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        people = [p for place in map_places(ctx) for g in place.groups for p in g.persons]
    assert people and not any(p.living for p in people)
    assert pid(7) not in {p.id for p in people} and numbers(7)


@pytest.mark.parametrize("edition", list(Edition))
def test_birth_year_of_a_living_child_is_not_on_the_map(tmp_path: Path, edition: Edition) -> None:
    """Where the mother lived is said by the record of the birth in 2016, the year would be the child's."""
    lived = AttributeValue(text="č. 7", date=parse_cs("2016"), place=PlaceRef(place=PlaceId("mi-0001")))
    proof = (EvidenceRef(record=RecordId("ci-000020")),)
    child = sampled(Record, "ci-000020", date=parse_cs("2016"))
    changed = fact(FactKind.RESIDENCE, "tv-000900", pid(3), value=lived, evidence=proof)
    with site_context(tmp_path, edition, child, changed) as ctx:
        assert not [p.years for p in map_places(ctx) if "2016" in p.years]


def _events(tmp_path: Path, edition: Edition, *changed: Entity) -> tuple[MapEvent, ...]:
    with site_context(tmp_path, edition, *changed) as ctx:
        return map_events(ctx, map_places(ctx))


@pytest.mark.parametrize("edition", list(Edition))
def test_events_come_to_the_sample(tmp_path: Path, edition: Edition) -> None:
    assert _events(tmp_path, edition) == sample_site(edition).events


@pytest.mark.parametrize("edition", list(Edition))
def test_events_have_no_living_people(tmp_path: Path, edition: Edition) -> None:
    events = _events(tmp_path, edition)
    assert events and not any(e.person.living for e in events)
    assert pid(7) not in {e.person.id for e in events}


@pytest.mark.parametrize("edition", list(Edition))
def test_event_known_only_from_the_birth_of_a_living_child_is_left_out(tmp_path: Path, edition: Edition) -> None:
    """The film would lead the camera to where the child was born, even without the year."""
    lived = AttributeValue(text="č. 7", date=parse_cs("2016"), place=PlaceRef(place=PlaceId("mi-0001")))
    proof = (EvidenceRef(record=RecordId("ci-000020")),)
    child = sampled(Record, "ci-000020", date=parse_cs("2016"))
    changed = fact(FactKind.RESIDENCE, "tv-000900", pid(3), value=lived, evidence=proof)
    events = _events(tmp_path, edition, child, changed)
    assert not [e for e in events if e.kind is FactKind.RESIDENCE or e.year == 2016]


def test_event_at_a_place_without_coordinates_keeps_the_name(tmp_path: Path) -> None:
    events = _events(tmp_path, Edition.PREHLED, sampled(Place, "mi-0001", coords=None))
    assert {e.at for e in events if e.place == "Testov"} == {None}
    assert {e.at for e in events if e.place == "Smyšlenec"} == {0}


def _birth_without_date(tmp_path: Path, n: int) -> MapEvent:
    births = (f for f in sample_entities() if isinstance(f, EventFact) and f.kind is FactKind.BIRTH)
    id = next(f.id for f in births if f.person == pid(n))
    undated = sampled(EventFact, id, value=EventValue(place=PlaceRef(place=PlaceId("mi-0003"))))
    events = _events(tmp_path, Edition.PREHLED, undated)
    return next(e for e in events if e.person.id == pid(n) and e.kind is FactKind.BIRTH)


def test_birth_without_a_year_is_put_before_the_children(tmp_path: Path) -> None:
    event = _birth_without_date(tmp_path, 15)
    assert (event.year, event.order) == (None, 1885 - GENERATION)


def test_order_never_comes_from_a_living_child(tmp_path: Path) -> None:
    """The children of Marie all live; a guess would tell their year."""
    event = _birth_without_date(tmp_path, 3)
    assert (event.year, event.order) == (None, None)
