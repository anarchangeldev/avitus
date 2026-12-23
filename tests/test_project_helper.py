from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.conclusions import Person
from rodokmen.model.config import ProjectConfig
from rodokmen.model.enums import (
    EVENT_FACTS,
    Certainty,
    FactKind,
    LeadKind,
    NameKind,
    PlaceKind,
    Sex,
)
from rodokmen.model.ids import PersonId
from rodokmen.model.kinds import EntityKind, entity_key, kind_of
from rodokmen.rules.integrity import check_integrity
from rodokmen.storage.layout import entity_path
from tests.factories import (
    birth,
    couple,
    evidence_chain,
    evidence_ref,
    fact,
    lead,
    name_fact,
    parent_child,
    person,
    place,
    sample_database,
    sample_entities,
)
from tests.project import make_project, open_store

GRANDFATHER, GRANDMOTHER, FATHER, MOTHER, CHILD = "os-0001", "os-0002", "os-0003", "os-0004", "os-0005"


def test_three_generations_pass_integrity(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        person(GRANDFATHER),
        person(GRANDMOTHER, Sex.F),
        person(FATHER),
        person(MOTHER, Sex.F),
        person(CHILD),
        *evidence_chain(GRANDFATHER),
        *evidence_chain(FATHER),
        *evidence_chain(CHILD),
        *evidence_chain(CHILD, 2),
        name_fact("tv-000001", CHILD, preferred=True),
        birth("tv-000002", CHILD, preferred=True, evidence=(evidence_ref(CHILD, 2),)),
        fact(FactKind.OCCUPATION, "tv-000003", FATHER),
        parent_child("vz-000001", GRANDFATHER, FATHER, preferred=True),
        parent_child("vz-000002", FATHER, CHILD, preferred=True),
        parent_child("vz-000003", MOTHER, CHILD, preferred=True),
        couple("vz-000004", GRANDFATHER, GRANDMOTHER),
        couple("vz-000005", FATHER, MOTHER),
        place("mi-0001"),
        lead("st-0001", about=(CHILD,)),
    )
    with open_store(project) as store:
        assert check_integrity(store.conn) == ()
        assert store.get_as(Person, PersonId(CHILD)) == person(CHILD)
        assert len(list(store.iter(EntityKind.FACT))) == 3


def test_broken_entities_fail_with_the_violations(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as e:
        make_project(tmp_path, person(CHILD), name_fact("tv-000001", CHILD))
    assert e.value.code == "integrity"
    assert "vy-000401" in e.value.message and "tv-000001" in e.value.message


def test_two_different_entities_with_one_id_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="os-0001"):
        make_project(tmp_path, person("os-0001"), person("os-0001", Sex.F))


def test_empty_project_and_config(tmp_path: Path) -> None:
    config = ProjectConfig(data_format=1, name="Jiný", root_person=PersonId("os-0001"))
    assert make_project(tmp_path / "a", config=config).config == config
    assert make_project(tmp_path / "b").config.name == "Test"


def test_evidence_chains_of_many_persons_do_not_collide(tmp_path: Path) -> None:
    chains = [e for p in ("os-0001", "os-0002", "os-0099", "os-0100") for n in (1, 2) for e in evidence_chain(p, n)]
    by_path = {entity_path(kind_of(e), entity_key(e)): e for e in chains}
    assert len(by_path) == len(set(by_path.values())) == 1 + 4 * 2 * 3  # one shared source
    assert [str(entity_key(e)) for e in evidence_chain("os-0001")] == ["zd-0001", "ci-000001", "vy-000001", "zt-0001"]


@pytest.mark.parametrize("n", [0, 100])
def test_evidence_chain_number_out_of_range(n: int) -> None:
    with pytest.raises(ValueError):
        evidence_chain("os-0001", n)


@pytest.mark.parametrize("kind", list(FactKind))
def test_fact_of_every_kind(kind: FactKind) -> None:
    f = fact(kind, "tv-000001", "os-0001")
    assert f.kind is kind and f.person == "os-0001" and f.certainty is Certainty.PROBABLE
    assert (kind_of(f), type(f).__name__) == (
        EntityKind.FACT,
        "NameFact" if kind is FactKind.NAME else "EventFact" if kind in EVENT_FACTS else "AttributeFact",
    )


def test_new_factory_defaults() -> None:
    c = couple("vz-000001", "os-0002", "os-0001")
    assert c.partners == ("os-0001", "os-0002") and c.evidence == (evidence_ref("os-0002"),)
    assert couple("vz-000002", "os-0001").partners == ("os-0001",)
    assert lead("st-0001").kind is LeadKind.CLUE
    assert place("mi-0001", "Lhota").names[0].text == "Lhota" and place("mi-0001").kind is PlaceKind.VILLAGE
    assert name_fact("tv-000001", "os-0001", NameKind.HOUSE_NAME).value.name.surname_id is None


def test_sample_database_is_sound(tmp_path: Path) -> None:
    database = sample_database()
    assert set(sample_entities().values()) <= set(database)
    with open_store(make_project(tmp_path, *database)) as store:
        assert check_integrity(store.conn) == ()
