from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import DetailKind, HouseNumberKind, PersonaRole
from rodokmen.model.ids import PlaceId
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import PlaceDetail, PlaceRef
from rodokmen.project import Project
from rodokmen.queries.houses import HousesOutput, VillageFrom, house_key, houses
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from tests.factories import identification, person, persona, place, record, source, surname
from tests.project import make_project

NAMES = ("Novák", "Hrnčíř", "Pekař", "Truhlář", "Mlynář")
REGISTRY = tuple(surname(f"pj-000{n}", name, (surname_stem(name),)) for n, name in enumerate(NAMES, 1))
SURNAMES = {name: f"pj-000{n}" for n, name in enumerate(NAMES, 1)} | {"Nováková": "pj-0001", "Mlynářová": "pj-0005"}


def written(id: str, year: int, at: str | None = None) -> Record:
    where = PlaceRef(place=PlaceId(at)) if at else None
    return evolve(record(id, "zd-0001"), date=parse_cs(str(year)), place=where)


def lives(
    id: str, record: str, name: str, number: str, at: str | None = None, note: str | None = None, **more: object
) -> Persona:
    ref = PlaceRef(place=PlaceId(at) if at else None, house_number=number)
    home = PlaceDetail(kind=DetailKind.RESIDENCE, value=evolve(ref, **more) if more else ref)
    return evolve(persona(id, record, name, SURNAMES[name]), role=PersonaRole.FATHER, details=(home,), note=note)


def ask(
    project: Project,
    place: str | None = None,
    number: str | None = None,
    *,
    surname: str | None = None,
    unsure: bool = False,
) -> HousesOutput:
    with Store.open(project) as store, store.read():
        return houses(store, place, number, None, surname=surname, unsure=unsure)


@pytest.mark.parametrize("written", ["12", "č. 12", "čp. 12", "č. p. 12", "Nr. 12", "N. 12", " 12 "])
def test_one_house_however_the_number_is_written(written: str) -> None:
    assert house_key(written) == "12"
    assert house_key("12a") == house_key("12 A") != "12"


def test_people_of_a_house_come_by_the_year(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        *REGISTRY,
        place("mi-0001", "Testov"),
        place("mi-0002", "Lhotka"),
        person("os-0001"),
        written("ci-000001", 1812),
        written("ci-000002", 1790),
        lives("vy-000001", "ci-000001", "Novák", "4", "mi-0001"),
        lives("vy-000002", "ci-000002", "Hrnčíř", "č. 4", "mi-0001"),
        lives("vy-000003", "ci-000002", "Pekař", "4", "mi-0002"),
        lives("vy-000004", "ci-000002", "Truhlář", "0", "mi-0001"),
        lives("vy-000005", "ci-000002", "Mlynář", "4", "mi-0001", house_number_kind=HouseNumberKind.ORIENTATION),
        identification("zt-0001", "vy-000001", "os-0001"),
    )
    (house,) = ask(project).houses.items  # one record is not worth listing
    assert (house.village, house.number, house.records, house.years) == ("Testov", "4", 2, "1790–1812")
    assert house.surnames == ("Hrnčíř", "Novák")
    text = ask(project, "testov", "čp. 4").as_text()
    assert text.index("Jan Hrnčíř") < text.index("Jan Novák = os-0001, otec (ci-000001, vy-000001)")
    assert "- Lhotka č. 4: 1× zápis 1790, Pekař" in ask(project, "Lhotka").as_text()
    assert ask(project, "Lhotka", "4").houses.items[0].records == 1
    assert ask(project, number="9").as_text() == "Žádný takový dům v zápisech není."
    with pytest.raises(RodokmenError, match="Nikdeov"):
        ask(project, "Nikdeov")


def test_who_says_the_village(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        *REGISTRY,
        place("mi-0001", "Testov"),
        place("mi-0002", "Lhotka"),
        written("ci-000001", 1812, "mi-0001"),
        lives("vy-000001", "ci-000001", "Novák", "4"),
        lives("vy-000002", "ci-000001", "Hrnčíř", "5", note="syn tkalce z Lhotky č. 5"),
        lives("vy-000003", "ci-000001", "Pekař", "6", note="chalupník v Podlesí u Testova č. 6"),
        lives("vy-000004", "ci-000001", "Truhlář", "7", note="z Lhotky č. 71"),
        lives("vy-000005", "ci-000001", "Mlynář", "8", "mi-0002"),
        lives("vy-000006", "ci-000001", "Mlynářová", "8"),
    )
    found = {
        o.persona: (h.village, o.village_from)
        for n in "45678"
        for h in ask(project, number=n).houses.items
        for o in h.occupants
    }
    assert found == {
        "vy-000001": ("Testov", VillageFrom.SUPPOSED),
        "vy-000002": ("Lhotka", VillageFrom.NOTE),
        "vy-000003": ("Podlesí u Testova", VillageFrom.NOTE),
        "vy-000004": ("Testov", VillageFrom.SUPPOSED),
        "vy-000005": ("Lhotka", VillageFrom.RECORD),
        "vy-000006": ("Lhotka", VillageFrom.RECORD),
    }
    assert "[obec z poznámky]" in ask(project, "Podlesí", "6").as_text()  # a village the database does not have
    unsure = ask(project, unsure=True)
    assert [h.number for h in unsure.houses.items] == ["4", "7"]
    assert "(obec jen odvozená u 1 z 1)" in unsure.as_text()


def test_a_family_shows_even_the_houses_with_one_record(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        *REGISTRY,
        place("mi-0001"),
        written("ci-000001", 1812),
        lives("vy-000001", "ci-000001", "Nováková", "4", "mi-0001"),
        lives("vy-000002", "ci-000001", "Hrnčíř", "5", "mi-0001"),
    )
    assert [h.number for h in ask(project, surname="Novák").houses.items] == ["4"]


@pytest.mark.parametrize(("last", "warned"), [(1840, True), (1799, False)])
def test_a_house_across_the_renumbering_is_marked(tmp_path: Path, last: int, warned: bool) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        *REGISTRY,
        place("mi-0001", "Testov"),
        written("ci-000001", 1790, "mi-0001"),
        lives("vy-000001", "ci-000001", "Novák", "12", "mi-0001"),
        written("ci-000002", last, "mi-0001"),
        lives("vy-000002", "ci-000002", "Pekař", "12", "mi-0001"),
    )
    output = ask(project, "Testov", "12")
    assert ("mohou být z různých domů" in output.as_text()) is warned
