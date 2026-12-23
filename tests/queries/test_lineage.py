"""Kekulé numbers, the list of ancestors and the year of birth, on an invented family."""

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.conclusions import EventFact, EventValue, ParentChild
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Certainty, ParentKind, Sex
from rodokmen.model.ids import PersonId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect
from rodokmen.project import init_project, load_project
from rodokmen.queries.lineage import AncestorLine, ancestors, kekule
from rodokmen.queries.views import PersonRef, person_ref
from rodokmen.storage.store import Store
from tests.factories import birth, evidence_chain, name_fact, parent_child, person, write_entity
from tests.project import make_project
from tests.project import open_store as open_project


def open_store(root: Path, *entities: Entity) -> Store:
    init_project(root, "Test")
    for e in entities:
        write_entity(root, e)
    return Store.open(load_project(root))


@pytest.fixture
def stores(tmp_path: Path) -> Iterator[list[Store]]:
    opened: list[Store] = []
    yield opened
    for s in opened:
        s.close()


def rel(n: int, parent: str, child: str, **kw: object) -> ParentChild:
    pc = parent_child(f"vz-{n:06d}", parent, child, preferred=True)
    return ParentChild.model_validate(pc.model_dump() | kw)


def dated_birth(id: str, who: str, year: int | None, *, preferred: bool = False, **kw: object) -> EventFact:
    base = birth(id, who, preferred=preferred)
    date = GenDate(original=str(year), start=PartialDate(year=year)) if year is not None else None
    return EventFact.model_validate(base.model_dump() | {"value": EventValue(date=date)} | kw)


def test_kekule_from_preferred_parents(tmp_path: Path, stores: list[Store]) -> None:
    # root 1; parents 2 and 3 are cousins: the father's father (4) and the mother's mother (7) are siblings,
    # so their parents (os-0008, os-0009) stand in the pedigree twice
    persons = [
        person("os-0001"),
        person("os-0002"),
        person("os-0003", Sex.F),
        person("os-0004"),
        person("os-0005", Sex.F),
        person("os-0006"),
        person("os-0007", Sex.F),
        person("os-0008"),
        person("os-0009", Sex.F),
        person("os-0010"),  # a second father candidate of the root, not preferred
        person("os-0011", Sex.F),  # an adoptive mother of os-0002
        person("os-0012"),  # not related
    ]
    relations = [
        rel(1, "os-0002", "os-0001"),
        rel(2, "os-0003", "os-0001"),
        rel(3, "os-0004", "os-0002"),
        rel(4, "os-0005", "os-0002"),
        rel(5, "os-0006", "os-0003"),
        rel(6, "os-0007", "os-0003"),
        rel(7, "os-0008", "os-0004"),
        rel(8, "os-0009", "os-0004"),
        rel(9, "os-0008", "os-0007"),
        rel(10, "os-0009", "os-0007"),
        rel(11, "os-0010", "os-0001", preferred=False),
        rel(12, "os-0011", "os-0002", kind=ParentKind.ADOPTIVE),
    ]
    store = open_store(tmp_path, *persons, *relations)
    stores.append(store)
    numbers = kekule(store, PersonId("os-0001"))
    assert numbers == {
        PersonId("os-0001"): (1,),
        PersonId("os-0002"): (2,),
        PersonId("os-0003"): (3,),
        PersonId("os-0004"): (4,),
        PersonId("os-0005"): (5,),
        PersonId("os-0006"): (6,),
        PersonId("os-0007"): (7,),
        PersonId("os-0008"): (8, 14),
        PersonId("os-0009"): (9, 15),
    }
    assert list(numbers) == sorted(numbers, key=lambda p: p.number)


def test_kekule_cuts_a_cycle(tmp_path: Path, stores: list[Store]) -> None:
    # a hand edit or a merge can leave this; reading does not check integrity
    store = open_store(
        tmp_path, person("os-0001"), person("os-0002"), rel(1, "os-0002", "os-0001"), rel(2, "os-0001", "os-0002")
    )
    stores.append(store)
    assert kekule(store, PersonId("os-0001")) == {PersonId("os-0001"): (1,), PersonId("os-0002"): (2,)}


def test_kekule_cuts_two_cycles_through_one_person(tmp_path: Path, stores: list[Store]) -> None:
    # without the cut every generation doubles the paths: 2^100 of them
    store = open_store(
        tmp_path,
        person("os-0001"),
        person("os-0002"),
        person("os-0003", Sex.F),
        rel(1, "os-0002", "os-0001"),
        rel(2, "os-0003", "os-0001"),
        rel(3, "os-0001", "os-0002"),
        rel(4, "os-0001", "os-0003"),
    )
    stores.append(store)
    assert kekule(store, PersonId("os-0001")) == {
        PersonId("os-0001"): (1,),
        PersonId("os-0002"): (2,),
        PersonId("os-0003"): (3,),
    }


def test_kekule_gives_every_number_of_a_person_and_of_their_parents(tmp_path: Path, stores: list[Store]) -> None:
    # os-0003 is the father's father and the mother: cutting cycles must not drop the second way up
    store = open_store(
        tmp_path,
        person("os-0001"),
        person("os-0002"),
        person("os-0003", Sex.F),
        person("os-0004"),
        rel(1, "os-0002", "os-0001"),
        rel(2, "os-0003", "os-0001"),
        rel(3, "os-0003", "os-0002"),
        rel(4, "os-0004", "os-0003"),
    )
    stores.append(store)
    numbers = kekule(store, PersonId("os-0001"))
    assert (numbers[PersonId("os-0003")], numbers[PersonId("os-0004")]) == ((3, 5), (6, 10))


def test_kekule_skips_disproved_parent(tmp_path: Path, stores: list[Store]) -> None:
    store = open_store(
        tmp_path,
        person("os-0001"),
        person("os-0002"),
        rel(1, "os-0002", "os-0001", certainty=Certainty.DISPROVED),
    )
    stores.append(store)
    assert kekule(store, PersonId("os-0001")) == {PersonId("os-0001"): (1,)}


def collapsed_pedigree() -> list[Entity]:
    """The root's parents are half siblings: os-0004 is the grandfather twice."""
    return [
        person("os-0001"),
        person("os-0002"),
        person("os-0003", Sex.F),
        person("os-0004"),
        rel(1, "os-0002", "os-0001"),
        rel(2, "os-0003", "os-0001"),
        rel(3, "os-0004", "os-0002"),
        rel(4, "os-0004", "os-0003"),
        *evidence_chain("os-0001"),
        *evidence_chain("os-0002"),
        *evidence_chain("os-0003"),
        *evidence_chain("os-0004"),
        name_fact("tv-000001", "os-0004"),
    ]


def test_ancestors_list_each_person_once(tmp_path: Path) -> None:
    project = make_project(tmp_path, *collapsed_pedigree())
    with open_project(project) as store:
        lines = ancestors(store, PersonId("os-0001"))
        assert [(line.kekule, line.generation, line.person.id) for line in lines] == [
            ((1,), 0, "os-0001"),
            ((2,), 1, "os-0002"),
            ((3,), 1, "os-0003"),
            ((4, 6), 2, "os-0004"),
        ]
        assert lines[3] == AncestorLine(kekule=(4, 6), generation=2, person=person_ref(store, PersonId("os-0004")))


def test_ancestors_go_by_the_smallest_kekule_number_not_by_id(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        person("os-0001"),
        person("os-0002", Sex.F),
        person("os-0003"),
        rel(1, "os-0002", "os-0001"),
        rel(2, "os-0003", "os-0001"),
        *evidence_chain("os-0001"),
    )
    with open_project(project) as store:
        assert [line.person.id for line in ancestors(store, PersonId("os-0001"))] == ["os-0001", "os-0003", "os-0002"]


def test_cli_lineage(tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch) -> None:
    config = ProjectConfig(data_format=1, name="Test", root_person=PersonId("os-0001"))
    make_project(tmp_path, *collapsed_pedigree(), config=config)
    monkeypatch.chdir(tmp_path)

    out = json.loads(cli(["lineage"]).stdout)
    assert (out["root"], out["ancestors"]["more"]) == ("os-0001", 0)
    assert out["ancestors"]["items"][3]["kekule"] == [4, 6]

    def ids(*args: str) -> list[str]:
        return [a["person"]["id"] for a in json.loads(cli(["lineage", *args]).stdout)["ancestors"]["items"]]

    assert ids("os-0002") == ["os-0002", "os-0004"]
    assert ids("--generations", "1") == ["os-0001", "os-0002", "os-0003"]
    assert "4, 6  os-0004 Jan Testovský" in cli(["--text", "lineage"]).stdout

    wrong = cli(["lineage", "vy-000001"])
    assert (wrong.exit_code, json.loads(wrong.stdout)["error"]) == (2, "wrong_kind")


def test_cli_lineage_is_clipped_without_detail(
    tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch
) -> None:
    people = [person(f"os-{n:04d}") for n in range(1, 13)]
    fathers = [rel(n, f"os-{n + 1:04d}", f"os-{n:04d}") for n in range(1, 12)]
    make_project(tmp_path, *people, *fathers, *(e for n in range(1, 12) for e in evidence_chain(f"os-{n:04d}")))
    monkeypatch.chdir(tmp_path)

    short = json.loads(cli(["lineage", "os-0001"]).stdout)["ancestors"]
    assert (len(short["items"]), short["more"]) == (10, 2)
    assert json.loads(cli(["lineage", "os-0001", "--detail"]).stdout)["ancestors"]["more"] == 0
    assert "další: 2" in cli(["--text", "lineage", "os-0001"]).stdout


def test_cli_lineage_reports_a_redirected_root(
    tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = ProjectConfig(data_format=1, name="Test", root_person=PersonId("os-0002"))
    project = make_project(tmp_path, person("os-0001"), config=config)
    with open_project(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0002"), new=(PersonId("os-0001"),)))
    monkeypatch.chdir(tmp_path)

    out = json.loads(cli(["lineage"]).stdout)
    assert (out["root"], out["redirected_from"]) == ("os-0001", "os-0002")
    assert "přesměrováno z os-0002" in cli(["--text", "lineage"]).stdout
    assert json.loads(cli(["lineage", "os-0001"]).stdout)["redirected_from"] is None


def test_cli_lineage_reads_one_state_and_names_only_the_shown(
    tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch
) -> None:
    people = [person(f"os-{n:04d}") for n in range(1, 13)]
    fathers = [rel(n, f"os-{n + 1:04d}", f"os-{n:04d}") for n in range(1, 12)]
    make_project(tmp_path, *people, *fathers, *(e for n in range(1, 12) for e in evidence_chain(f"os-{n:04d}")))
    monkeypatch.chdir(tmp_path)
    named: list[tuple[str, bool]] = []

    def spy(store: Store, id: PersonId) -> PersonRef:
        named.append((id, store.conn.in_transaction))
        return person_ref(store, id)

    monkeypatch.setattr("rodokmen.queries.lineage.person_ref", spy)

    cli(["lineage", "os-0001"])
    assert named == [(f"os-{n:04d}", True) for n in range(1, 11)]
    named.clear()
    cli(["lineage", "os-0001", "--generations", "2"])
    assert [id for id, _ in named] == ["os-0001", "os-0002", "os-0003"]


def test_cli_lineage_without_root(
    tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch
) -> None:
    make_project(tmp_path, person("os-0001"))
    monkeypatch.chdir(tmp_path)

    result = cli(["lineage"])

    payload = json.loads(result.stdout)
    assert (result.exit_code, payload["error"]) == (2, "usage")
    assert "rodokmen setup --root" in payload["hint"]


def test_cli_lineage_names_a_parent_it_cannot_number(
    tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preferred parent of unknown sex is neither father nor mother; the others keep their numbers."""
    make_project(
        tmp_path,
        person("os-0001"),
        person("os-0002", Sex.U),
        person("os-0003", Sex.F),
        person("os-0004"),
        person("os-0005", Sex.U),
        name_fact("tv-000001", "os-0002"),
        rel(1, "os-0002", "os-0001"),
        rel(2, "os-0003", "os-0001"),
        rel(3, "os-0005", "os-0003"),
        rel(4, "os-0004", "os-0003", kind=ParentKind.ADOPTIVE),
        *(e for n in (1, 2, 3) for e in evidence_chain(f"os-{n:04d}")),
    )
    monkeypatch.chdir(tmp_path)

    out = json.loads(cli(["lineage", "os-0001"]).stdout)
    assert [(a["person"]["id"], a["kekule"]) for a in out["ancestors"]["items"]] == [("os-0001", [1]), ("os-0003", [3])]
    assert [(u["parent"]["id"], u["child"]) for u in out["unknown_sex"]] == [
        ("os-0002", "os-0001"),
        ("os-0005", "os-0003"),
    ]
    text = cli(["--text", "lineage", "os-0001"]).stdout
    assert "os-0002 Jan Testovský" in text and "rodokmen edit os-0005" in text and "pohlaví" in text

    near = json.loads(cli(["lineage", "os-0001", "--generations", "1"]).stdout)  # os-0005 is a grandparent
    assert [u["parent"]["id"] for u in near["unknown_sex"]] == ["os-0002"]
    assert "pohlaví" not in cli(["--text", "lineage", "os-0004"]).stdout
