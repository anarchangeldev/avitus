from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import Place, PlaceName, PlaceParent
from rodokmen.model.conclusions import AttributeValue, Couple, CoupleEvent, EventFact, EventValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, CoordsSource, CoupleEventKind, FactKind, Hierarchy, PlaceKind
from rodokmen.model.ids import PlaceId, RecordId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Record
from rodokmen.model.values import Coords, PlaceRef
from rodokmen.site.model import Edition, MapEvent, Spot
from rodokmen.site.people import person_pages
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


def _wedding(couple: str, record: str = "ci-000008", date: str = "11. 2. 1919") -> Couple:
    event = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE,
        date=parse_cs(date),
        place=PlaceRef(place=PlaceId("mi-0003")),
        certainty=Certainty.DOCUMENTED,
        evidence=(EvidenceRef(record=RecordId(record)),),
    )
    return sampled(Couple, couple, events=(event,))


def _weddings(events: tuple[MapEvent, ...]) -> list[MapEvent]:
    return [e for e in events if e.kind is CoupleEventKind.MARRIAGE]


@pytest.mark.parametrize("edition", list(Edition))
def test_wedding_names_both_and_its_village_is_on_the_map(tmp_path: Path, edition: Edition) -> None:
    with site_context(tmp_path, edition, _wedding("vz-000105")) as ctx:
        places = map_places(ctx)
        [wedding] = _weddings(map_events(ctx, places))
    assert wedding.partner is not None and {wedding.person.id, wedding.partner.person.id} == {pid(8), pid(9)}
    assert (wedding.year, wedding.month) == (1919, 2)
    assert wedding.at is not None
    assert {pid(8), pid(9)} <= {p.id for g in places[wedding.at].groups for p in g.persons}


@pytest.mark.parametrize("edition", list(Edition))
@pytest.mark.parametrize("couple", ["vz-000101", "vz-000102", "vz-000104"])
def test_wedding_of_somebody_living_is_not_on_the_map(tmp_path: Path, edition: Edition, couple: str) -> None:
    """The dead partner does not matter: the date and the place are of the living one too."""
    with site_context(tmp_path, edition, _wedding(couple, date="26. 10. 1951")) as ctx:
        places = map_places(ctx)
        events = map_events(ctx, places)
    assert len(_weddings(events)) == 1 and not [e for e in events if e.year == 1951]
    assert not [p for p in places if "1951" in p.years]


def test_wedding_known_only_from_the_birth_of_a_living_child_is_left_out(tmp_path: Path) -> None:
    child = sampled(Record, "ci-000020", date=parse_cs("2016"))
    events = _events(tmp_path, Edition.VSE, child, _wedding("vz-000105", "ci-000020", "2016"))
    assert not _weddings(events)


@pytest.mark.parametrize(("date", "month"), [("11. 2. 1919", 2), ("1919", None), ("před 3. 1919", None)])
def test_month_is_told_only_when_the_date_says_it(tmp_path: Path, date: str, month: int | None) -> None:
    [wedding] = _weddings(_events(tmp_path, Edition.PREHLED, _wedding("vz-000105", date=date)))
    assert wedding.month == month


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


def _spots(tmp_path: Path, edition: Edition, place: Place, year: str) -> list[Spot | None]:
    """Of the residence of a dead ancestor in `place`."""
    lived = AttributeValue(text="č. 7", date=parse_cs(year), place=PlaceRef(place=place.id))
    proof = (EvidenceRef(record=RecordId("ci-000008")),)
    lives = fact(FactKind.RESIDENCE, "tv-000900", pid(8), value=lived, evidence=proof)
    with site_context(tmp_path, edition, place, lives) as ctx:
        page = next(p for p in person_pages(ctx) if p.id == pid(8))
    return [f.spot for f in page.facts if f.kind is FactKind.RESIDENCE and "7" in f.text]


def _house(kind: PlaceKind) -> Place:
    return sampled(Place, "mi-0002", kind=kind, coords=Coords(lat=49.2105, lon=15.5205, source=CoordsSource.OSM))


@pytest.mark.parametrize(("kind", "year"), [(PlaceKind.BUILDING, "1850"), (PlaceKind.CEMETERY, "1990")])
def test_old_house_and_a_grave_are_shown_exactly(tmp_path: Path, kind: PlaceKind, year: str) -> None:
    exact = Spot(name="Lhotka", lat=49.2105, lon=15.5205, exact=True, guess=kind is PlaceKind.BUILDING)
    assert _spots(tmp_path, Edition.VSE, _house(kind), year) == [exact]


@pytest.mark.parametrize(("edition", "year"), [(Edition.VSE, "1950"), (Edition.PREHLED, "1850")])
def test_house_where_somebody_may_live_is_only_its_village(tmp_path: Path, edition: Edition, year: str) -> None:
    village = PLACES[1]
    [spot] = _spots(tmp_path, edition, _house(PlaceKind.BUILDING), year)
    assert spot is not None and not spot.exact
    assert (spot.lat, spot.lon) == (village.lat, village.lon)


def _numbered(tmp_path: Path, source: CoordsSource, year: str | None, recorded: str = "1850") -> Spot | None:
    """Of a residence in the village mi-0002, house 9107, whose point is a place of its own."""
    house = evolve(
        sampled(Place, "mi-0002"),
        id=PlaceId("mi-0900"),
        kind=PlaceKind.BUILDING,
        names=(PlaceName(text="č. p. 9107"),),
        parents=(PlaceParent(place=PlaceId("mi-0002"), hierarchy=Hierarchy.CIVIL),),
        coords=Coords(lat=49.2105, lon=15.5205, source=source),
    )
    where = PlaceRef(place=PlaceId("mi-0002"), house_number="9107")
    lived = AttributeValue(text="tady bydlel", date=parse_cs(year) if year else None, place=where)
    entry = evolve(sampled(Record, "ci-000008"), id=RecordId("ci-000900"), date=parse_cs(recorded))
    proof = (EvidenceRef(record=RecordId("ci-000900")),)
    lives = fact(FactKind.RESIDENCE, "tv-000900", pid(8), value=lived, evidence=proof)
    with site_context(tmp_path, Edition.VSE, house, entry, lives) as ctx:
        page = next(p for p in person_pages(ctx) if p.id == pid(8))
    [spot] = [f.spot for f in page.facts if "tady bydlel" in f.text]
    return spot


@pytest.mark.parametrize(("source", "guess"), [(CoordsSource.RUIAN, True), (CoordsSource.MANUAL, False)])
def test_a_house_is_found_by_the_village_and_the_number(tmp_path: Path, source: CoordsSource, guess: bool) -> None:
    spot = _numbered(tmp_path, source, "1850")
    assert spot == Spot(name=spot.name if spot else "", lat=49.2105, lon=15.5205, exact=True, guess=guess)


@pytest.mark.parametrize(("year", "recorded", "exact"), [
    (None, "1850", True), (None, "1914", True), (None, "1915", False), (None, "1950", False),
    ("1914", "1950", True), ("1915", "1850", False), ("1950", "1850", False),
])  # fmt: skip
def test_the_house_of_later_times_stays_in_the_middle_of_the_village(
    tmp_path: Path, year: str | None, recorded: str, exact: bool
) -> None:
    """`privacy_born_from` (1915) is the border; a residence without a date is as old as the records it stands on."""
    spot = _numbered(tmp_path, CoordsSource.RUIAN, year, recorded)
    assert spot is not None and (spot.exact, spot.guess) == (exact, exact)
    assert exact or (spot.lat, spot.lon) == (PLACES[1].lat, PLACES[1].lon)


@pytest.mark.parametrize("edition", list(Edition))
def test_the_living_have_no_spot(tmp_path: Path, edition: Edition) -> None:
    with site_context(tmp_path, edition) as ctx:
        pages = person_pages(ctx)
    assert not [f for p in pages if p.living for f in p.facts]
    assert any(f.spot for p in pages for f in p.facts)
