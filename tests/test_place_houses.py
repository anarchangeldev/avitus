"""rodokmen place geocode --house / --houses: which houses are looked for, the draft, and the reminder of `write`."""

from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import JsonValue
from typer.testing import Result

from rodokmen import clock
from rodokmen.commands.place_houses import run_house_geocode
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.common import Place, PlaceName, PlaceParent
from rodokmen.model.conclusions import AttributeValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import CoordsSource, FactKind, Hierarchy, LifeStatus, PlaceKind, Restriction
from rodokmen.model.ids import Agent, PlaceId
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.values import Coords, PlaceRef
from rodokmen.project import load_project
from rodokmen.queries.house_places import buildings
from rodokmen.write.apply import apply_finding
from rodokmen.write.finding import Draft, Finding
from tests.archives.fakes import FakeFetcher
from tests.archives.test_ruian import parts, points, service, where
from tests.factories import evidence_chain, evidence_ref, fact, person, place
from tests.project import make_project, open_store

P = "os-0001"
AT = Coords(lat=49, lon=15, source=CoordsSource.OSM, label="Lhota, okres Testov, Česko")
LHOTA = place("mi-0001", "Lhota", coords=AT)


def lived(number: str, year: str | None = "1850", id: str = "tv-000010", village: str = "mi-0001") -> Entity:
    ref = PlaceRef(place=PlaceId(village), house_number=number)
    value = AttributeValue(date=parse_cs(year) if year else None, place=ref)
    return fact(FactKind.RESIDENCE, id, P, value=value, evidence=(evidence_ref(P),))


def house(number: str, coords: Coords | None) -> Place:
    parent = PlaceParent(place=PlaceId("mi-0001"), hierarchy=Hierarchy.CIVIL)
    return evolve(
        place("mi-0002"),
        kind=PlaceKind.BUILDING,
        names=(PlaceName(text=f"č. p. {number}"),),
        parents=(parent,),
        coords=coords,
    )


def project(tmp_path: Path, *entities: Entity, who: Entity | None = None) -> Path:
    return make_project(tmp_path / "project", who or person(P), *evidence_chain(P), LHOTA, *entities).root


@pytest.fixture
def fake() -> FakeFetcher:
    return service(parts((10, "Lhota")), points(("9107", 10, 49.001)))


def test_the_draft_is_a_building_that_the_house_is_found_by(tmp_path: Path, fake: FakeFetcher) -> None:
    root = project(tmp_path, lived("9107"), lived("9108", id="tv-000011"))
    before = sorted(p.name for p in (root / "data").rglob("*"))
    result = run_house_geocode(root, fetcher=fake)
    assert (result.found, result.missing) == (("Lhota č. p. 9107: 49.001, 15.0 (Lhota)",), ("Lhota č. p. 9108",))
    assert sorted(p.name for p in (root / "data").rglob("*")) == before and result.draft is not None
    with open_store(load_project(root)) as store:
        apply_finding(store, result.draft, Agent("claude"), clock.now())
        found = buildings(store)[PlaceId("mi-0001"), "9107"]
    assert found.coords is not None and found.coords.source is CoordsSource.RUIAN
    again = run_house_geocode(root, fetcher=fake)
    assert (again.found, again.missing) == ((), ("Lhota č. p. 9108",))


def test_a_number_in_more_parts_of_the_town_is_left_to_a_person(tmp_path: Path) -> None:
    town = service(parts((10, "Lhota I"), (11, "Lhota II")), points(("9107", 10, 49), ("9107", 11, 49.01)))
    result = run_house_geocode(project(tmp_path, lived("9107")), fetcher=town)
    assert result.draft is None and "Lhota I (49.0, 15.0), Lhota II" in result.several[0]


def test_a_building_without_a_point_gets_one(tmp_path: Path, fake: FakeFetcher) -> None:
    result = run_house_geocode(project(tmp_path, lived("9107"), house("9107", None)), fetcher=fake)
    assert result.draft is not None and [u.id for u in result.draft.updates] == ["mi-0002"] and not result.draft.drafts


@pytest.mark.parametrize(
    "residence",
    [
        lived("9107", "1915"),
        lived("9107", "1950"),
        lived("162b"),
        lived("0"),
        evolve(lived("9107"), restriction=Restriction.CONFIDENTIAL),
        evolve(lived("9107"), negated=True),
    ],
)
def test_nothing_is_sent_about_other_houses(tmp_path: Path, residence: Entity) -> None:
    fake = FakeFetcher()
    assert run_house_geocode(project(tmp_path, residence), fetcher=fake).draft is None and fake.sent == []


def test_nothing_is_sent_about_the_living(tmp_path: Path) -> None:
    fake = FakeFetcher()
    living = evolve(person(P), life=LifeStatus.LIVING)
    assert run_house_geocode(project(tmp_path, lived("9107"), who=living), fetcher=fake).draft is None
    assert fake.sent == []


def test_only_the_village_and_the_numbers_are_sent(tmp_path: Path, fake: FakeFetcher) -> None:
    run_house_geocode(project(tmp_path, lived("9107")), fetcher=fake)
    assert [where(s) for s in fake.sent] == [
        "nazev IN ('Lhota') OR nazev LIKE 'Lhota %'",
        "castobce IN (10) AND cisladomovni IN ('9107') AND typstavebnihoobjektukod=1",
    ]


def test_one_house_by_the_name_or_the_id_of_the_village(tmp_path: Path, fake: FakeFetcher) -> None:
    root = project(tmp_path)
    assert run_house_geocode(root, "Lhota", "čp. 9107", fetcher=fake) == run_house_geocode(
        root, "mi-0001", "9107", fetcher=fake
    )
    for village, number, code in (("Lhota", "9107b", "bad_house"), ("Nikde", "9107", "not_found")):
        with pytest.raises(RodokmenError) as e:
            run_house_geocode(root, village, number, fetcher=fake)
        assert e.value.code == code


def test_a_village_abroad_is_not_asked_about(tmp_path: Path) -> None:
    abroad = place("mi-0003", "Ves", coords=evolve(AT, label="Ves, okres Zvolen, Slovensko"))
    fake = FakeFetcher()
    assert run_house_geocode(project(tmp_path, abroad, lived("9107", village="mi-0003")), fetcher=fake).draft is None


@pytest.mark.parametrize(
    "args", [[], ["Lhota", "--houses"], ["--house", "9107"], ["Lhota", "--house", "9107", "--near", "x"]]
)
def test_options_that_do_not_go_together(cli: Callable[[list[str]], Result], args: list[str]) -> None:
    assert cli(["place", "geocode", *args]).exit_code == 2


def test_write_offers_the_house_it_has_just_learned_of(tmp_path: Path, fake: FakeFetcher) -> None:
    root = project(tmp_path)
    place_of: JsonValue = {"place": "mi-0001", "house_number": "9107"}
    proof = evidence_ref(P).model_dump(mode="json", exclude_none=True)

    def write(year: int) -> tuple[str, ...]:
        value: JsonValue = {"date": {"original": str(year), "start": {"year": year}}, "place": place_of}
        data: JsonValue = {
            "kind": "residence", "person": P, "certainty": "documented", "value": value, "evidence": [proof],
        }  # fmt: skip
        with open_store(load_project(root)) as store:
            finding = Finding(drafts=(Draft(kind=EntityKind.FACT, key="@bydliste", data=data),))
            return apply_finding(store, finding, Agent("claude"), clock.now()).reminders

    assert write(1950) == ()
    assert write(1850) == ("domy bez polohy na mapě: Lhota č. 9107 → rodokmen place geocode --houses",)
    with open_store(load_project(root)) as store:
        draft = run_house_geocode(root, fetcher=fake).draft
        assert draft is not None
        apply_finding(store, draft, Agent("claude"), clock.now())
    assert write(1851) == ()
