"""`person find`: surnames through stems and variants, given names by the start of a word; invented data."""

import json
from pathlib import Path

import pytest

from rodokmen.cli import main
from rodokmen.errors import RodokmenError
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import NameValue
from rodokmen.model.enums import Certainty, FactKind, IdentificationState, NameKind, Sex
from rodokmen.model.ids import PersonaId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.values import PersonName
from rodokmen.queries.find import FindOutput, find_persons
from rodokmen.queries.names import related_stems
from rodokmen.stem import surname_stem
from tests.factories import (
    attr,
    evidence_chain,
    fact,
    identification,
    person,
    persona,
    record,
    source,
    surname,
    write_entity,
)
from tests.project import make_project, open_store

DVORACEK = surname("pj-0001", "Dvořáček", ("dvorack", "dvorazk"))
KOCI = Surname(id=SurnameId("pj-0002"), name="Kočí", stems=("koci",), feminine="Kočová", attribution=attr())


def _name(
    n: int,
    person_id: str,
    given: str | None,
    surname_text: str,
    kind: NameKind = NameKind.BIRTH,
    certainty: Certainty = Certainty.PROBABLE,
    negated: bool = False,
) -> Entity:
    value = NameValue(name=PersonName(kind=kind, given=given, surname=surname_text))
    return fact(FactKind.NAME, f"tv-{n:06d}", person_id, value=value, certainty=certainty, negated=negated)


def _someone(id: str, sex: Sex = Sex.M) -> tuple[Entity, ...]:
    return (person(id, sex), *evidence_chain(id))


def _find(tmp_path: Path, text: str, *entities: Entity, personas: bool = False, limit: int | None = 10) -> FindOutput:
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        return find_persons(store, text, personas=personas, limit=limit)


def _ids(found: FindOutput) -> list[str]:
    return [str(p.id) for p in found.persons.items]


JAN = (*_someone("os-0001"), _name(1, "os-0001", "Jan", "Dvořáček"), DVORACEK)


@pytest.mark.parametrize("text", ["dvoracek", "DVOŘÁČEK", "Dvořáčková", "Jan Dvořáček", "Dvoražek"])
def test_find_by_surname_without_diacritics_feminine_and_registry_variant(tmp_path: Path, text: str) -> None:
    found = _find(tmp_path, text, *JAN)
    assert _ids(found) == ["os-0001"]
    assert found.persons.items[0].name == "Jan Dvořáček"
    assert found.personas is None


def test_find_woman_by_birth_and_married_surname(tmp_path: Path) -> None:
    entities = (
        *_someone("os-0001", Sex.F),
        _name(1, "os-0001", "Jana", "Dvořáčková"),
        _name(2, "os-0001", None, "Nováková", NameKind.MARRIED),
    )
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        for text in ("Dvořáčková", "Nováková", "Jana Nováková", "Jana Dvořáček"):
            assert _ids(find_persons(store, text, limit=10)) == ["os-0001"], text
        assert _ids(find_persons(store, "Petr Nováková", limit=10)) == []


@pytest.mark.parametrize("text", ["Kočí", "Kočová", "kocova"])
def test_irregular_feminine_matches_in_both_directions(tmp_path: Path, text: str) -> None:
    entities = (
        *_someone("os-0001", Sex.F),
        *_someone("os-0002"),
        _name(1, "os-0001", "Jana", "Kočová"),
        _name(2, "os-0002", "Jan", "Kočí"),
        KOCI,
    )
    assert sorted(_ids(_find(tmp_path, text, *entities))) == ["os-0001", "os-0002"]


def test_surname_with_a_space(tmp_path: Path) -> None:
    entities = (
        *_someone("os-0001"),
        *_someone("os-0002", Sex.F),
        _name(1, "os-0001", "Jan", "ze Zkušebna"),
        _name(2, "os-0002", "Jana", "Testovská Zkušební"),
    )
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        for text in ("ze Zkušebna", "Jan ze Zkusebna"):
            assert _ids(find_persons(store, text, limit=10)) == ["os-0001"], text
        for text in ("Testovská Zkušební", "Jana testovska zkusebni"):
            assert _ids(find_persons(store, text, limit=10)) == ["os-0002"], text
        assert _ids(find_persons(store, "Petr ze Zkušebna", limit=10)) == []


def test_given_names_match_the_start_of_a_word(tmp_path: Path) -> None:
    entities = (
        *_someone("os-0001"),
        *_someone("os-0002", Sex.F),
        *_someone("os-0003"),
        *_someone("os-0004"),
        _name(1, "os-0001", "Josef Jan", "Testovský"),
        _name(2, "os-0002", "Jana", "Testovská"),
        _name(3, "os-0003", "Bojan", "Testovský"),
        _name(4, "os-0004", "Petr", "Testovský"),
    )
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        assert _ids(find_persons(store, "Jan", limit=10)) == ["os-0001", "os-0002"]
        assert _ids(find_persons(store, "Jos Jan Testovský", limit=10)) == ["os-0001"]


def test_order_exact_surname_then_stem_then_given_name(tmp_path: Path) -> None:
    entities = (
        *_someone("os-0001"),
        *_someone("os-0002"),
        *_someone("os-0003", Sex.F),
        _name(1, "os-0001", "Novak", "Testovský"),
        _name(2, "os-0002", "Jana", "Nováková"),
        _name(3, "os-0003", "Jan", "Novák"),
    )
    assert _ids(_find(tmp_path, "novak", *entities)) == ["os-0003", "os-0002", "os-0001"]


@pytest.mark.parametrize(("certainty", "negated"), [(Certainty.DISPROVED, False), (Certainty.PROBABLE, True)])
def test_disproved_and_negated_names_do_not_find(tmp_path: Path, certainty: Certainty, negated: bool) -> None:
    entities = (
        *_someone("os-0001"),
        _name(1, "os-0001", "Jan", "Testovský"),
        _name(2, "os-0001", "Vít", "Omylný", certainty=certainty, negated=negated),
    )
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        assert _ids(find_persons(store, "Omylný", limit=10)) == []
        assert _ids(find_persons(store, "Vít Testovský", limit=10)) == []
        assert _ids(find_persons(store, "Testovský", limit=10)) == ["os-0001"]


def test_empty_stem_pairs_with_nothing(tmp_path: Path) -> None:
    entities = (*_someone("os-0001"), _name(1, "os-0001", "Jan", "?"))
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        assert related_stems(store, "") == frozenset()
        assert _ids(find_persons(store, "123", limit=10)) == []


def test_related_stems_are_all_stems_of_the_surname(tmp_path: Path) -> None:
    project = make_project(tmp_path, DVORACEK)
    with open_store(project) as store:
        assert related_stems(store, "dvorazk") == {"dvorack", "dvorazk"}
        assert related_stems(store, "novak") == {"novak"}


def test_a_persona_with_a_common_ending_is_found_by_its_surname(tmp_path: Path) -> None:
    """The register does not list the ending (K1), yet the persona belongs to the surname."""
    entities = (*JAN, record("ci-000900", "zd-0001"), persona("vy-000900", "ci-000900", "Dworaczkowa", "pj-0001"))
    listed = surname("pj-0001", "Dvořáček", ("dvorack", "dvorazk", "dworack"))
    entities = tuple(listed if e is DVORACEK else e for e in entities)
    found = _find(tmp_path, "Dvořáček", *entities, personas=True)
    assert found.personas is not None and "vy-000900" in [p.id for p in found.personas.items]


def test_personas_include_the_unidentified(tmp_path: Path) -> None:
    entities = (
        *JAN,
        record("ci-000900", "zd-0001"),
        persona("vy-000900", "ci-000900", "Dvořáček", "pj-0001"),
        record("ci-000901", "zd-0001"),
        persona("vy-000901", "ci-000901", "Dvořáček", "pj-0001"),
        identification("zt-0900", "vy-000901", "os-0001", IdentificationState.PROPOSED),
        record("ci-000902", "zd-0001"),
        persona("vy-000902", "ci-000902", "Dvořáček", "pj-0001"),
        identification("zt-0901", "vy-000902", "os-0001", IdentificationState.REJECTED),
    )
    found = _find(tmp_path, "Jan Dvořáček", *entities, personas=True)
    assert found.personas is not None
    lines = found.personas.items
    assert [(p.id, p.name, p.record, p.state) for p in lines] == [
        (PersonaId("vy-000900"), "Jan Dvořáček", "ci-000900", None),
        (PersonaId("vy-000901"), "Jan Dvořáček", "ci-000901", IdentificationState.PROPOSED),
        (PersonaId("vy-000902"), "Jan Dvořáček", "ci-000902", None),  # a rejection says nothing about the persona
    ]


def test_limit_clips_and_none_keeps_all(tmp_path: Path) -> None:
    entities: list[Entity] = []
    for n in range(1, 4):
        entities += [*_someone(f"os-{n:04d}"), _name(n, f"os-{n:04d}", "Jan", "Testovský")]
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        short = find_persons(store, "Testovský", limit=2)
        assert (len(short.persons.items), short.persons.more) == (2, 1)
        assert find_persons(store, "Testovský", limit=None).persons.more == 0


def test_empty_query_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as err:
        _find(tmp_path, "   ")
    assert err.value.code == "usage"


def test_cli_person_find_json_and_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path, *JAN)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as done:
        main(["person", "find", "dvoracek", "--personas", "--detail"])
    assert done.value.code == 0
    data = json.loads(capsys.readouterr().out)
    assert [p["id"] for p in data["persons"]["items"]] == ["os-0001"]
    with pytest.raises(SystemExit):
        main(["--text", "person", "find", "dvoracek"])
    assert "os-0001 Jan Dvořáček" in capsys.readouterr().out


@pytest.mark.parametrize("ids", [("pj-0001", "pj-0002"), ("pj-0002", "pj-0001")])
def test_registry_is_followed_one_step_whatever_the_order_of_ids(tmp_path: Path, ids: tuple[str, str]) -> None:
    """`Betka` is the feminine of the first entry; the second one shares a stem with the first, not with the query.
    Two surnames with one stem break integrity, so the second one is written around the gate."""
    first = Surname(
        id=SurnameId(ids[0]), name="Alfa", stems=(surname_stem("Alfa"),), feminine="Betka", attribution=attr()
    )
    second = Surname(
        id=SurnameId(ids[1]),
        name="Gama",
        stems=(surname_stem("Alfa"), surname_stem("Gama")),
        feminine="Delta",
        attribution=attr(),
    )
    project = make_project(tmp_path, *_someone("os-0001"), _name(1, "os-0001", "Jan", "Gama"), first)
    write_entity(project.root, second)
    with open_store(project) as store:
        assert _ids(find_persons(store, "Betka", limit=None)) == []


DOUBLE = (*_someone("os-0001"), _name(1, "os-0001", "Jan", "Dvořák Testovský"))
NOBLE = (*_someone("os-0002"), _name(2, "os-0002", "Karel", "z Testova"))
HYPHEN = (*_someone("os-0003", Sex.F), _name(3, "os-0003", "Anna", "Dvořáková-Malá"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Testovský", ["os-0001"]),
        ("testovska", ["os-0001"]),
        ("Testova", ["os-0002"]),
        ("Jan Testovský", ["os-0001"]),
        ("Petr Testovský", []),
        ("z Testova", ["os-0002"]),
        ("Dvořák", ["os-0001", "os-0003"]),
        ("Malá", ["os-0003"]),
        ("Dvořák Testovský", ["os-0001"]),
    ],
)
def test_find_by_a_part_of_a_longer_surname(tmp_path: Path, text: str, expected: list[str]) -> None:
    assert _ids(_find(tmp_path, text, *DOUBLE, *NOBLE, *HYPHEN)) == expected


@pytest.mark.parametrize("text", ["z", "von", "de", "van der", "y"])
def test_a_particle_alone_is_not_a_surname(tmp_path: Path, text: str) -> None:
    surnames = ("z Testova", "von Test", "de Test", "van der Test", "y Test")
    entities: list[Entity] = []
    for n, text_of in enumerate(surnames, 1):
        entities += (*_someone(f"os-{n:04d}"), _name(n, f"os-{n:04d}", "Karel", text_of))
    assert _ids(_find(tmp_path, text, *entities)) == []


def test_a_whole_surname_goes_before_a_part_of_one(tmp_path: Path) -> None:
    entities = (*DOUBLE, *_someone("os-0002"), _name(2, "os-0002", "Josef", "Testovský"))
    assert _ids(_find(tmp_path, "Testovský", *entities)) == ["os-0002", "os-0001"]


def test_find_personas_by_a_part_of_a_longer_surname(tmp_path: Path) -> None:
    longer = surname("pj-0003", "Dvořák Testovský", ("dvoraktestovsk",))
    named = persona("vy-000001", "ci-000001", "Dvořák Testovský", "pj-0003")
    found = _find(
        tmp_path, "Testovský", record("ci-000001", "zd-0001"), source("zd-0001"), longer, named, personas=True
    )
    assert found.personas is not None
    assert [p.id for p in found.personas.items] == ["vy-000001"]
