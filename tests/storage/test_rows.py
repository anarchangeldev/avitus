from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventFact
from rodokmen.model.enums import NameKind, PersonaRelKind, Sex
from rodokmen.model.ids import PersonaId, RecordId, SearchId
from rodokmen.model.kinds import entity_key, kind_of
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import PersonaRelation
from rodokmen.storage.layout import entity_path
from rodokmen.storage.rows import refs_of, rows_for
from tests.factories import (
    birth,
    name_fact,
    note,
    parent_child,
    person,
    persona,
    record,
    sample_entities,
    search,
    surname,
)


def _birth_with_mark() -> EventFact:
    f = birth(
        "tv-000001",
        "os-0001",
        evidence=(EvidenceRef(record=RecordId("ci-000001"), persona=PersonaId("vy-000001")),),
    )
    return evolve(f, description="viz {os-0002} a {os-0002:roky}")


def test_refs_include_nested_ids_and_marks() -> None:
    refs = refs_of(_birth_with_mark())
    assert set(refs) >= {
        ("os-0001", "person"),
        ("ci-000001", "evidence.0.record"),
        ("vy-000001", "evidence.0.persona"),
        ("os-0002", "mark"),
    }
    assert ("tv-000001", "id") not in refs
    assert refs.count(("os-0002", "mark")) == 1  # duplicates collapsed


def test_refs_of_search_id_in_evidence() -> None:
    f = birth("tv-000002", "os-0001", negated=True, evidence=(SearchId("hl-0001"),))
    assert ("hl-0001", "evidence.0") in refs_of(f)


def test_refs_do_not_include_enums_agents_or_plain_text() -> None:
    assert refs_of(person("os-0001")) == ()
    assert refs_of(note("po-0001", "bez značek, jen text os-0002")) == ()


def test_every_sample_entity_gives_rows() -> None:
    for e in sample_entities().values():
        rows = rows_for(e, entity_path(kind_of(e), entity_key(e)))
        assert rows.entity == ((entity_key(e), kind_of(e).value, str(entity_path(kind_of(e), entity_key(e)))),)


def test_typed_rows() -> None:
    p = person("os-0001", sex=Sex.F)
    assert rows_for(p, entity_path(kind_of(p), "os-0001")).person == (("os-0001", "F"),)

    vy = persona(
        "vy-000002",
        "ci-000001",
        surname="Procházková",
        surname_id="pj-0001",
        relations=(PersonaRelation(to=PersonaId("vy-000001"), kind=PersonaRelKind.CHILD_OF),),
    )
    r = rows_for(vy, entity_path(kind_of(vy), "vy-000002"))
    assert r.persona == (("vy-000002", "ci-000001"),)
    assert r.persona_name == (("vy-000002", 0, "birth", "Procházková", "pj-0001", "prochazk"),)
    assert r.persona_relation == (("vy-000002", "vy-000001"),)

    rc = record("ci-000002", "zd-0001", external_ref="X-1")
    assert rows_for(rc, entity_path(kind_of(rc), "ci-000002")).record == (("ci-000002", "zd-0001", "birth", "X-1"),)

    nf = name_fact("tv-000003", "os-0001", kind=NameKind.MARRIED, preferred=True)
    r = rows_for(nf, entity_path(kind_of(nf), "tv-000003"))
    assert r.fact == (("tv-000003", "os-0001", "name", "married", 1, 0, 0),)
    assert r.fact_evidence == (("tv-000003", "ci-000001", "vy-000001", None),)

    b = birth("tv-000004", "os-0001", negated=True, evidence=(SearchId("hl-0001"),))
    r = rows_for(b, entity_path(kind_of(b), "tv-000004"))
    assert r.fact == (("tv-000004", "os-0001", "birth", None, 0, 1, 1),)
    assert r.fact_evidence == (("tv-000004", None, None, "hl-0001"),)

    pc = parent_child("vz-000001", "os-0001", "os-0002", preferred=True)
    assert rows_for(pc, entity_path(kind_of(pc), "vz-000001")).parent_child == (
        ("vz-000001", "os-0001", "os-0002", "biological", 1, "probable"),
    )

    sn = surname("pj-0001", "Procházka", ("prochazk", "prochaszk"))
    assert set(rows_for(sn, entity_path(kind_of(sn), "pj-0001")).surname_stem) == {
        ("pj-0001", "prochazk"),
        ("pj-0001", "prochaszk"),
    }

    hl = search("hl-0001", with_evidence=True)
    assert rows_for(hl, entity_path(kind_of(hl), "hl-0001")).search == (("hl-0001", None, 1),)
