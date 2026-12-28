import random
import sqlite3
import time
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Couple, ParentChild
from rodokmen.model.enums import (
    Certainty,
    IdentificationState,
    NameKind,
    ParentKind,
    PersonaRelKind,
    QuestionState,
    RecordKind,
    SearchResult,
    Sex,
)
from rodokmen.model.family import FamilyQuestion
from rodokmen.model.ids import LeadId, PersonaId, PersonId, QuestionId, RecordId, RelationshipId, SearchId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import PersonaRelation
from rodokmen.rules.integrity import Violation, check_integrity
from rodokmen.storage.index import transaction
from rodokmen.storage.layout import ID_REDIRECTS
from rodokmen.storage.lists import encode_redirects
from rodokmen.storage.rows import ENTITY_TABLES
from tests.factories import (
    attr,
    birth,
    evidence_chain,
    evidence_ref,
    identification,
    index_of,
    name_fact,
    note,
    parent_child,
    person,
    persona,
    record,
    search,
    source,
    surname,
)

FATHER, MOTHER, CHILD = "os-0001", "os-0002", "os-0003"
RECORD, PERSONA = "ci-000201", "vy-000201"  # evidence_chain(CHILD)


def _check(root: Path, *es: Entity) -> tuple[Violation, ...]:
    return check_integrity(index_of(root, *es))


def _rules(root: Path, *es: Entity) -> list[str]:
    return [v.rule for v in _check(root, *es)]


def _family(*extra: Entity) -> tuple[Entity, ...]:
    """Father, mother and child with the evidence chain the default `evidence` of the factories points at."""
    return (
        person(FATHER, Sex.M),
        person(MOTHER, Sex.F),
        person(CHILD),
        *evidence_chain(CHILD),
        *extra,
    )


def _link(id: str, parent: str, child: str, preferred: bool = True) -> ParentChild:
    """A preferred parent link between any two persons, standing on the chain of `_family`."""
    return parent_child(id, parent, child, preferred=preferred, evidence=(evidence_ref(CHILD),))


def _redirects(root: Path, *items: IdRedirect) -> None:
    path = root / ID_REDIRECTS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_redirects(items))


# --- Violation and the whole check ---


def test_violation_sorts_ids_numerically() -> None:
    v = Violation(rule="x", ids=("os-10000", "os-9999", "data/a.json"), message="m")
    assert v.ids == ("data/a.json", "os-9999", "os-10000")
    assert v.identity == ("x", ("data/a.json", "os-9999", "os-10000"))


def test_valid_database_passes(tmp_path: Path) -> None:
    es = _family(
        parent_child("vz-000001", FATHER, CHILD, preferred=True),
        parent_child("vz-000002", MOTHER, CHILD, preferred=True),
        birth("tv-000001", CHILD, preferred=True),
        name_fact("tv-000002", CHILD, preferred=True),
        note("po-0001", "Syn {os-0001} a {os-0002}."),
    )
    assert check_integrity(index_of(tmp_path, *es)) == ()


def test_result_is_sorted_and_deterministic(tmp_path: Path) -> None:
    es = (
        note("po-0002", "{os-0009}"),
        note("po-0001", "{os-0008} {os-0007}"),
        surname("pj-0001", "Novák", ("novak",)),
        surname("pj-0002", "Nowak", ("novak",)),
    )
    found = _check(tmp_path, *es)
    assert [(v.rule, v.ids) for v in found] == [
        ("missing_ref", ("os-0007", "po-0001")),
        ("missing_ref", ("os-0008", "po-0001")),
        ("missing_ref", ("os-0009", "po-0002")),
        ("stem_in_two_surnames", ("pj-0001", "pj-0002")),
    ]
    assert found == check_integrity(index_of(tmp_path))


# --- invalid_file ---


def test_invalid_file(tmp_path: Path) -> None:
    bad = tmp_path / "data/person/os-0009.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("{ not json")
    [v] = _check(tmp_path)
    assert (v.rule, v.ids) == ("invalid_file", ("data/person/os-0009.json",))
    assert "data/person/os-0009.json" in v.message


def test_valid_file_passes(tmp_path: Path) -> None:
    assert _check(tmp_path, person("os-0009")) == ()


# --- duplicate_id ---


def _couple(id: str, a: str = FATHER, b: str = MOTHER) -> Couple:
    return Couple(
        id=RelationshipId(id),
        partners=(PersonId(a), PersonId(b)),
        certainty=Certainty.PROBABLE,
        evidence=(evidence_ref(CHILD),),
        attribution=attr(),
    )


def test_duplicate_id(tmp_path: Path) -> None:
    found = _check(tmp_path, *_family(parent_child("vz-000001", FATHER, CHILD, preferred=True), _couple("vz-000001")))
    [v] = found
    assert (v.rule, v.ids) == ("duplicate_id", ("vz-000001",))
    assert "data/couple/vz-000001.json" in v.message
    assert "data/parent_child/vz-000001.json" in v.message


def test_duplicate_rows_add_no_other_violation(tmp_path: Path) -> None:
    """Rows doubled by a duplicate ID must not count as two preferred facts or parents."""
    conn = index_of(
        tmp_path,
        *_family(
            _link("vz-000001", FATHER, CHILD),
            _couple("vz-000001"),
            birth("tv-000001", CHILD, preferred=True),
        ),
    )
    assert [v.rule for v in check_integrity(conn)] == ["duplicate_id"]
    for table in ENTITY_TABLES:
        conn.execute(f"insert into {table} select * from {table}")
    assert [(v.rule, v.ids) for v in check_integrity(conn)] == [("duplicate_id", ("vz-000001",))]


def test_shared_series_different_ids_pass(tmp_path: Path) -> None:
    assert (
        _rules(tmp_path, *_family(parent_child("vz-000001", FATHER, CHILD, preferred=True), _couple("vz-000002"))) == []
    )


# --- missing_ref ---


def test_missing_ref_by_field_and_mark(tmp_path: Path) -> None:
    found = _check(
        tmp_path,
        *_family(birth("tv-000001", "os-0009", evidence=(evidence_ref(CHILD),)), note("po-0001", "o {os-0008}")),
    )
    assert [(v.rule, v.ids) for v in found] == [
        ("missing_ref", ("os-0008", "po-0001")),
        ("missing_ref", ("os-0009", "tv-000001")),
    ]
    assert "person" in found[1].message


def test_question_lead_must_exist(tmp_path: Path) -> None:
    question = FamilyQuestion(
        id=QuestionId("ot-0001"), text="Kdo?", state=QuestionState.OPEN, lead=LeadId("st-0009"), attribution=attr()
    )
    found = _check(tmp_path, *_family(question))
    assert [(v.rule, v.ids) for v in found] == [("missing_ref", ("ot-0001", "st-0009"))]


def test_existing_refs_pass(tmp_path: Path) -> None:
    assert _rules(tmp_path, *_family(birth("tv-000001", CHILD), note("po-0001", "o {os-0001}"))) == []


def test_mark_to_redirected_id_is_not_integrity_error(tmp_path: Path) -> None:
    _redirects(tmp_path, IdRedirect(old=PersonId("os-0008"), new=(PersonId(CHILD),)))
    assert _rules(tmp_path, *_family(note("po-0001", "o {os-0008}"))) == []


def test_field_ref_to_redirected_id_is_error(tmp_path: Path) -> None:
    _redirects(tmp_path, IdRedirect(old=PersonId("os-0008"), new=(PersonId(CHILD),)))
    found = _check(
        tmp_path,
        *_family(birth("tv-000001", "os-0008", evidence=(evidence_ref(CHILD),)), note("po-0001", "o {os-0008}")),
    )
    assert [(v.rule, v.ids) for v in found] == [("missing_ref", ("os-0008", "tv-000001"))]


def test_redirect_list_pointing_nowhere(tmp_path: Path) -> None:
    _redirects(tmp_path, IdRedirect(old=PersonId("os-0008"), new=(PersonId("os-0009"),)))
    found = _check(tmp_path, *_family())
    assert [(v.rule, v.ids) for v in found] == [("missing_ref", ("data/id_redirects.json", "os-0009"))]


def _moved(old: str, *new: str) -> IdRedirect:
    return IdRedirect(old=PersonId(old), new=tuple(PersonId(n) for n in new))


@pytest.mark.parametrize(
    "chain",
    [
        (_moved("os-0007", "os-0008"), _moved("os-0008", CHILD)),
        (_moved("os-0007", "os-0008"), _moved("os-0008", CHILD, FATHER)),
        (_moved("os-0007", "os-0008"), _moved("os-0008")),
    ],
    ids=["merged twice", "then split", "then deleted"],
)
def test_redirect_to_a_redirected_id_passes(tmp_path: Path, chain: tuple[IdRedirect, ...]) -> None:
    _redirects(tmp_path, *chain)
    assert _rules(tmp_path, *_family()) == []


@pytest.mark.parametrize(
    ("chain", "ids"),
    [
        ((_moved("os-0007", "os-0008"), _moved("os-0008", "os-0007")), ("os-0007", "os-0008")),
        ((_moved("os-0007", "os-0007"),), ("os-0007",)),
    ],
)
def test_redirect_cycle(tmp_path: Path, chain: tuple[IdRedirect, ...], ids: tuple[str, ...]) -> None:
    _redirects(tmp_path, *chain)
    found = _check(tmp_path, *_family())
    assert [(v.rule, v.ids) for v in found] == [("redirect_cycle", ids)]


# --- surname_stem (K1) ---


def test_surname_stem_not_in_register(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", surname="Novák", surname_id="pj-0001"),
        surname("pj-0001", "Testovský", ("testovsk",)),
    )
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("surname_stem", ("pj-0001", "vy-000001"))
    assert "novak" in v.message
    assert v.hint is not None and '{"id": "pj-0001", "append": {"stems": ["novak"]}}' in v.hint


def test_surname_stem_in_register_passes(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", surname="Nováková", surname_id="pj-0001"),
        surname("pj-0001", "Novák", ("novak", "nowak")),
    )
    assert _rules(tmp_path, *es) == []


@pytest.mark.parametrize(
    ("written", "passes"),
    [("Novakowa", True), ("Novákových", True), ("Nowakowa", False), ("Novakowsky", False), ("Novákovi", True)],
)
def test_a_common_ending_is_no_other_surname(tmp_path: Path, written: str, passes: bool) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", surname=written, surname_id="pj-0001"),
        surname("pj-0001", "Novák", ("novak",)),
    )
    assert _rules(tmp_path, *es) == ([] if passes else ["surname_stem"])


def test_a_form_of_another_family_is_refused_whatever_its_ending(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", surname="Novakow", surname_id="pj-0001"),
        surname("pj-0001", "Novák", ("novak",)),
        surname("pj-0002", "Novakow", ("novakow",)),
    )
    [v] = _check(tmp_path, *es)
    assert v.rule == "surname_stem"
    assert v.hint is not None and "pj-0002" in v.hint and "append" not in v.hint


def test_surname_stem_missing_surname_is_only_missing_ref(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", surname="Novák", surname_id="pj-0001"),
    )
    assert _rules(tmp_path, *es) == ["missing_ref"]


# --- stem_in_two_surnames ---


def test_stem_in_two_surnames(tmp_path: Path) -> None:
    es = (
        surname("pj-0001", "Novák", ("novak",)),
        surname("pj-0002", "Nowak", ("novak", "nowak")),
        surname("pj-0003", "Dvořák", ("dvorak",)),
    )
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("stem_in_two_surnames", ("pj-0001", "pj-0002"))
    assert "novak" in v.message and "nowak" not in v.message


def test_two_shared_stems_two_violations(tmp_path: Path) -> None:
    """With one violation per pair, removing one of the two stems would not count as a repair."""
    novak = surname("pj-0001", "Novák", ("novacek", "novak"))
    found = _check(tmp_path, novak, surname("pj-0002", "Nováček", ("novacek", "novak")))
    assert [v.rule for v in found] == ["stem_in_two_surnames"] * 2
    assert {v.ids for v in found} == {("pj-0001", "pj-0002")}
    assert "novacek" in found[0].message and "novak" in found[1].message
    left = _check(tmp_path / "repaired", novak, surname("pj-0002", "Nováček", ("novacek",)))
    assert {v.identity for v in left} < {v.identity for v in found}


def test_distinct_stems_pass(tmp_path: Path) -> None:
    es = (surname("pj-0001", "Novák", ("novak",)), surname("pj-0002", "Nowak", ("nowak",)))
    assert _rules(tmp_path, *es) == []


# --- fact_unidentified (K12) ---


def test_fact_on_persona_of_other_person(tmp_path: Path) -> None:
    [v] = _check(tmp_path, *_family(birth("tv-000001", FATHER, evidence=(evidence_ref(CHILD),))))
    assert (v.rule, v.ids) == ("fact_unidentified", ("tv-000001", PERSONA))
    assert FATHER in v.message


def test_fact_on_proposed_identification_only(tmp_path: Path) -> None:
    es = (
        person(CHILD),
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001"),
        identification("zt-0001", "vy-000001", CHILD, state=IdentificationState.PROPOSED),
        birth(
            "tv-000001", CHILD, evidence=(EvidenceRef(record=RecordId("ci-000001"), persona=PersonaId("vy-000001")),)
        ),
    )
    assert _rules(tmp_path, *es) == ["fact_unidentified"]


def test_fact_on_identified_persona_passes(tmp_path: Path) -> None:
    assert _rules(tmp_path, *_family(birth("tv-000001", CHILD))) == []


# --- persona_two_persons (K13) ---


def test_persona_accepted_with_two_persons(tmp_path: Path) -> None:
    [v] = _check(tmp_path, *_family(identification("zt-0002", PERSONA, FATHER)))
    assert (v.rule, v.ids) == ("persona_two_persons", (FATHER, CHILD, PERSONA))
    assert FATHER in v.message and CHILD in v.message


def test_persona_rejected_for_second_person_passes(tmp_path: Path) -> None:
    es = _family(identification("zt-0002", PERSONA, FATHER, state=IdentificationState.REJECTED))
    assert _rules(tmp_path, *es) == []


# --- identification_pair ---


def test_one_pair_identified_twice(tmp_path: Path) -> None:
    twice = identification("zt-0009", PERSONA, CHILD, state=IdentificationState.REJECTED)
    [v] = _check(tmp_path, *_family(twice))
    assert (v.rule, len(v.ids), v.ids[0]) == ("identification_pair", 2, "zt-0009")
    assert PERSONA in v.message and CHILD in v.message


def test_one_persona_of_two_persons_is_no_pair_twice(tmp_path: Path) -> None:
    other = identification("zt-0009", PERSONA, FATHER, state=IdentificationState.REJECTED)
    assert _rules(tmp_path, *_family(other)) == []


# --- preferred_fact ---


def test_two_preferred_birth_names(tmp_path: Path) -> None:
    conn = index_of(
        tmp_path,
        person("os-0001"),
        *evidence_chain("os-0001"),
        name_fact("tv-000001", "os-0001", preferred=True),
        name_fact("tv-000002", "os-0001", preferred=True),
    )
    assert [v.rule for v in check_integrity(conn)] == ["preferred_fact"]
    [v] = check_integrity(conn)
    assert v.ids == ("tv-000001", "tv-000002")


def test_two_preferred_married_names_allowed(tmp_path: Path) -> None:
    conn = index_of(
        tmp_path,
        person("os-0001"),
        *evidence_chain("os-0001"),
        name_fact("tv-000001", "os-0001", kind=NameKind.MARRIED, preferred=True),
        name_fact("tv-000002", "os-0001", kind=NameKind.MARRIED, preferred=True),
    )
    assert check_integrity(conn) == ()


def test_two_preferred_births(tmp_path: Path) -> None:
    es = _family(birth("tv-000001", CHILD, preferred=True), birth("tv-000002", CHILD, preferred=True))
    assert _rules(tmp_path, *es) == ["preferred_fact"]


def test_one_preferred_birth_and_name_pass(tmp_path: Path) -> None:
    es = _family(
        birth("tv-000001", CHILD, preferred=True),
        birth("tv-000002", CHILD),
        name_fact("tv-000003", CHILD, preferred=True),
    )
    assert _rules(tmp_path, *es) == []


# --- parent_candidates ---


def test_parent_candidates_none_preferred(tmp_path: Path) -> None:
    es = _family(
        person("os-0004", Sex.M),
        parent_child("vz-000001", FATHER, CHILD),
        parent_child("vz-000002", "os-0004", CHILD),
    )
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("parent_candidates", ("vz-000001", "vz-000002"))
    assert CHILD in v.message and "otce" in v.message


def test_parent_candidates_two_preferred(tmp_path: Path) -> None:
    es = _family(
        person("os-0004", Sex.F),
        parent_child("vz-000001", MOTHER, CHILD, preferred=True),
        parent_child("vz-000002", "os-0004", CHILD, preferred=True),
    )
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("parent_candidates", ("vz-000001", "vz-000002"))
    assert "matk" in v.message


def test_parent_candidates_single_candidate_must_be_preferred(tmp_path: Path) -> None:
    assert _rules(tmp_path, *_family(parent_child("vz-000001", FATHER, CHILD))) == ["parent_candidates"]


def test_parent_candidates_both_disproved_ok(tmp_path: Path) -> None:
    es = _family(
        person("os-0004", Sex.M),
        parent_child("vz-000001", FATHER, CHILD, certainty=Certainty.DISPROVED),
        parent_child("vz-000002", "os-0004", CHILD, certainty=Certainty.DISPROVED),
    )
    assert _rules(tmp_path, *es) == []


def test_parent_candidates_one_preferred_father_and_mother_ok(tmp_path: Path) -> None:
    es = _family(
        person("os-0004", Sex.M),
        parent_child("vz-000001", FATHER, CHILD, preferred=True),
        parent_child("vz-000002", "os-0004", CHILD),
        parent_child("vz-000003", MOTHER, CHILD, preferred=True),
    )
    assert _rules(tmp_path, *es) == []


_NOT_BIOLOGICAL = [k for k in ParentKind if k is not ParentKind.BIOLOGICAL]


@pytest.mark.parametrize("kind", _NOT_BIOLOGICAL)
def test_adoptive_and_step_parents_are_not_candidates(tmp_path: Path, kind: ParentKind) -> None:
    """Next to a preferred biological father: another preferred man of another kind is not a second preferred."""
    es = _family(
        person("os-0004", Sex.M),
        person("os-0005", Sex.M),
        parent_child("vz-000001", FATHER, CHILD, preferred=True),
        parent_child("vz-000002", "os-0004", CHILD, kind=kind, preferred=True),
        parent_child("vz-000003", "os-0005", CHILD, kind=kind),
    )
    assert _rules(tmp_path, *es) == []


@pytest.mark.parametrize("kind", _NOT_BIOLOGICAL)
def test_only_non_biological_parents_need_no_preferred(tmp_path: Path, kind: ParentKind) -> None:
    es = _family(
        parent_child("vz-000001", FATHER, CHILD, kind=kind), parent_child("vz-000002", MOTHER, CHILD, kind=kind)
    )
    assert _rules(tmp_path, *es) == []


def test_parent_with_sex_u_not_counted(tmp_path: Path) -> None:
    es = _family(
        person("os-0004", Sex.U),
        _link("vz-000001", FATHER, CHILD),
        _link("vz-000002", "os-0004", CHILD),
        _link("vz-000003", "os-0004", FATHER, preferred=False),
    )
    assert _rules(tmp_path, *es) == []


# --- parent_cycle ---


def test_cycle(tmp_path: Path) -> None:
    es = _family(
        _link("vz-000001", FATHER, MOTHER),
        _link("vz-000002", MOTHER, FATHER),
    )
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("parent_cycle", (FATHER, MOTHER))


def test_longer_cycle_reported_once(tmp_path: Path) -> None:
    es = _family(
        person("os-0004", Sex.M),
        _link("vz-000001", FATHER, "os-0004"),
        _link("vz-000002", "os-0004", CHILD),
        _link("vz-000003", CHILD, FATHER),
        _link("vz-000004", MOTHER, CHILD),
    )
    found = _check(tmp_path, *es)
    assert [(v.rule, v.ids) for v in found] == [("parent_cycle", (FATHER, CHILD, "os-0004"))]


def test_pedigree_collapse_is_not_a_cycle(tmp_path: Path) -> None:
    # grandfather is the father of both parents: two paths to the child, no cycle
    es = _family(
        person("os-0004", Sex.M),
        _link("vz-000001", "os-0004", FATHER),
        _link("vz-000002", "os-0004", MOTHER),
        _link("vz-000003", FATHER, CHILD),
        _link("vz-000004", MOTHER, CHILD),
    )
    assert _rules(tmp_path, *es) == []


# --- negative_evidence ---


def _negated(id: str, search_id: str) -> Entity:
    return birth(id, CHILD, negated=True, evidence=(SearchId(search_id),))


def test_negative_fact_on_search_with_result_found(tmp_path: Path) -> None:
    es = _family(search("hl-0001", SearchResult.FOUND, with_evidence=True), _negated("tv-000001", "hl-0001"))
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("negative_evidence", ("hl-0001", "tv-000001"))


def test_negative_fact_on_orientation_search(tmp_path: Path) -> None:
    es = _family(search("hl-0001", SearchResult.NOT_FOUND), _negated("tv-000001", "hl-0001"))
    assert _rules(tmp_path, *es) == ["negative_evidence"]


def test_negative_fact_on_thorough_not_found_passes(tmp_path: Path) -> None:
    es = _family(search("hl-0001", SearchResult.NOT_FOUND, with_evidence=True), _negated("tv-000001", "hl-0001"))
    assert _rules(tmp_path, *es) == []


# --- persona_relation_scope ---


def _rel(to: str) -> tuple[PersonaRelation, ...]:
    return (PersonaRelation(to=PersonaId(to), kind=PersonaRelKind.SPOUSE_OF),)


def test_relation_to_persona_of_other_record(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        record("ci-000002", "zd-0001"),
        persona("vy-000001", "ci-000001", relations=_rel("vy-000002")),
        persona("vy-000002", "ci-000002"),
    )
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("persona_relation_scope", ("vy-000001", "vy-000002"))


def test_relation_within_record_passes(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", relations=_rel("vy-000002")),
        persona("vy-000002", "ci-000001"),
    )
    assert _rules(tmp_path, *es) == []


def _tree(second_source: str) -> tuple[Entity, ...]:
    return (
        source("zd-0001"),
        source("zd-0002"),
        record("ci-000001", "zd-0001", RecordKind.FAMILY_TREE_PERSON, external_ref="@I1@"),
        record("ci-000002", second_source, RecordKind.FAMILY_TREE_FAMILY, external_ref="@F1@"),
        persona("vy-000001", "ci-000001", relations=_rel("vy-000002")),
        persona("vy-000002", "ci-000002"),
    )


def test_tree_relation_within_source_passes(tmp_path: Path) -> None:
    assert _rules(tmp_path, *_tree("zd-0001")) == []


def test_tree_relation_to_other_source(tmp_path: Path) -> None:
    assert _rules(tmp_path, *_tree("zd-0002")) == ["persona_relation_scope"]


# --- external_ref ---


def test_external_ref_twice_in_source(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        record("ci-000001", "zd-0001", RecordKind.FAMILY_TREE_PERSON, external_ref="@I1@"),
        record("ci-000002", "zd-0001", RecordKind.FAMILY_TREE_PERSON, external_ref="@I1@"),
    )
    [v] = _check(tmp_path, *es)
    assert (v.rule, v.ids) == ("external_ref", ("ci-000001", "ci-000002"))
    assert "@I1@" in v.message


def test_external_ref_unique_per_source_passes(tmp_path: Path) -> None:
    es = (
        source("zd-0001"),
        source("zd-0002"),
        record("ci-000001", "zd-0001", external_ref="@I1@"),
        record("ci-000002", "zd-0002", external_ref="@I1@"),
        record("ci-000003", "zd-0001"),
        record("ci-000004", "zd-0001"),
    )
    assert _rules(tmp_path, *es) == []


# --- partial repair: shrinking a group 3 → 2 gives a strict subset of identities (write gate of task 10) ---


def _identities(root: Path, *es: Entity) -> set[tuple[str, tuple[str, ...]]]:
    return {v.identity for v in _check(root, *es)}


def _assert_shrinks(tmp_path: Path, three: tuple[Entity, ...], two: tuple[Entity, ...], rule: str) -> None:
    before = _identities(tmp_path / "before", *three)
    after = _identities(tmp_path / "after", *two)
    assert {r for r, _ in before} == {rule}
    assert len(before) == 3
    assert after < before
    assert len(after) == 1


def test_preferred_fact_partial_repair(tmp_path: Path) -> None:
    facts = [birth(f"tv-00000{i}", CHILD, preferred=True) for i in (1, 2, 3)]
    fixed = birth("tv-000003", CHILD)
    _assert_shrinks(tmp_path, _family(*facts), _family(*facts[:2], fixed), "preferred_fact")


def test_parent_candidates_partial_repair(tmp_path: Path) -> None:
    fathers = (person("os-0004", Sex.M), person("os-0005", Sex.M))
    rels = [
        parent_child(f"vz-00000{i}", p, CHILD, preferred=True) for i, p in ((1, FATHER), (2, "os-0004"), (3, "os-0005"))
    ]
    fixed = parent_child("vz-000003", "os-0005", CHILD)
    _assert_shrinks(tmp_path, _family(*fathers, *rels), _family(*fathers, *rels[:2], fixed), "parent_candidates")


def test_stem_in_two_surnames_partial_repair(tmp_path: Path) -> None:
    three = tuple(surname(f"pj-000{i}", "Novák", ("novak",)) for i in (1, 2, 3))
    two = (*three[:2], surname("pj-0003", "Nowak", ("nowak",)))
    _assert_shrinks(tmp_path, three, two, "stem_in_two_surnames")


def test_external_ref_partial_repair(tmp_path: Path) -> None:
    three = tuple(record(f"ci-00000{i}", "zd-0001", external_ref="@I1@") for i in (1, 2, 3))
    two = (*three[:2], record("ci-000003", "zd-0001", external_ref="@I2@"))
    _assert_shrinks(tmp_path, (source("zd-0001"), *three), (source("zd-0001"), *two), "external_ref")


def test_identification_pair_partial_repair(tmp_path: Path) -> None:
    again = [identification(f"zt-000{n}", PERSONA, CHILD, state=IdentificationState.PROPOSED) for n in (8, 9)]
    _assert_shrinks(tmp_path, _family(*again), _family(again[0]), "identification_pair")


def test_persona_two_persons_partial_repair(tmp_path: Path) -> None:
    extra = (identification("zt-0002", PERSONA, FATHER), identification("zt-0003", PERSONA, MOTHER))
    rejected = identification("zt-0003", PERSONA, MOTHER, state=IdentificationState.REJECTED)
    _assert_shrinks(tmp_path, _family(*extra), _family(extra[0], rejected), "persona_two_persons")


def _cycles(conn: sqlite3.Connection) -> list[Violation]:
    return [v for v in check_integrity(conn) if v.rule == "parent_cycle"]


def test_self_parent_is_a_cycle(tmp_path: Path) -> None:
    conn = index_of(tmp_path)
    conn.execute("insert into parent_child(id, parent, child) values ('vz-000001', ?, ?)", (FATHER, FATHER))
    assert [(v.rule, v.ids) for v in _cycles(conn)] == [("parent_cycle", (FATHER,))]


def test_parent_cycle_fast_on_wide_graph(tmp_path: Path) -> None:
    """Random pedigree of 3000 persons with 3 parent links each: the old recursive CTE needed seconds."""
    conn = index_of(tmp_path)
    rnd = random.Random(1)
    rows = [
        (f"vz-{c * 3 + k:06d}", f"os-{rnd.randrange(1, c):04d}", f"os-{c:04d}")
        for c in range(2, 3000)
        for k in range(3)
    ]
    rows.append(("vz-999999", "os-2999", "os-0001"))  # closes a cycle through os-0001 … os-2999
    with transaction(conn):  # one commit, not one per row
        conn.executemany("insert into parent_child(id, parent, child) values (?, ?, ?)", rows)
    started = time.perf_counter()
    found = list(_cycles(conn))
    assert time.perf_counter() - started < 2  # generous for a loaded machine; the CTE took several seconds
    assert len(found) == 1
    assert "os-0001" in found[0].ids


def test_parent_cycle_on_deep_chain(tmp_path: Path) -> None:
    """A chain of 5000 generations closed into a cycle: recursion would hit Python's limit."""
    conn = index_of(tmp_path)
    rows = [(f"vz-{c:06d}", f"os-{c:04d}", f"os-{c + 1:04d}") for c in range(1, 5000)]
    rows.append(("vz-999999", "os-5000", "os-0001"))
    with transaction(conn):
        conn.executemany("insert into parent_child(id, parent, child) values (?, ?, ?)", rows)
    [v] = _cycles(conn)
    assert len(v.ids) == 5000
    assert v.message.startswith("cyklus v rodičích: os-0001, os-0002, os-0003")


def test_two_separate_cycles_reported_apart(tmp_path: Path) -> None:
    conn = index_of(tmp_path)
    edges = [
        ("os-0001", "os-0002"),
        ("os-0002", "os-0001"),
        ("os-0003", "os-0004"),
        ("os-0004", "os-0003"),
        ("os-0002", "os-0003"),
    ]
    conn.executemany(
        "insert into parent_child(id, parent, child) values (?, ?, ?)",
        [(f"vz-{i:06d}", p, c) for i, (p, c) in enumerate(edges, start=1)],
    )
    assert sorted(v.ids for v in _cycles(conn)) == [("os-0001", "os-0002"), ("os-0003", "os-0004")]


# --- couple_order ---


def _ordered(*couples: str) -> tuple[Entity, ...]:
    """`os-0001` with `couple_order`; `vz-000001` and `vz-000002` are its couples, `vz-000003` is somebody else's,
    `vz-000004` links it to a child."""
    others = (person("os-0002", Sex.F), person("os-0003", Sex.F), person("os-0004"))
    ordered = evolve(person("os-0001"), couple_order=tuple(RelationshipId(c) for c in couples))
    return (
        ordered,
        *others,
        *evidence_chain(CHILD),
        *evidence_chain("os-0004"),
        _couple("vz-000001", "os-0001", "os-0002"),
        _couple("vz-000002", "os-0001", "os-0003"),
        _couple("vz-000003", "os-0002", "os-0004"),
        parent_child("vz-000004", "os-0001", "os-0004", preferred=True),
    )


def test_couple_order_of_own_couples_passes(tmp_path: Path) -> None:
    assert _rules(tmp_path, *_ordered("vz-000002", "vz-000001")) == []


@pytest.mark.parametrize("wrong", ["vz-000003", "vz-000004"])
def test_couple_order_with_foreign_couple_or_parent_link(tmp_path: Path, wrong: str) -> None:
    [v] = _check(tmp_path, *_ordered("vz-000001", wrong))
    assert (v.rule, v.ids) == ("couple_order", ("os-0001", wrong))
    assert "partnerem" in v.message


def test_couple_order_repeated_couple(tmp_path: Path) -> None:
    [v] = _check(tmp_path, *_ordered("vz-000001", "vz-000002", "vz-000001"))
    assert (v.rule, v.ids) == ("couple_order", ("os-0001", "vz-000001"))
    assert "víckrát" in v.message


def test_couple_order_missing_couple_is_only_missing_ref(tmp_path: Path) -> None:
    assert _rules(tmp_path, *_ordered("vz-000009")) == ["missing_ref"]
