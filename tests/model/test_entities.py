from datetime import date

import pytest
from pydantic import TypeAdapter, ValidationError

from rodokmen.model.base import evolve
from rodokmen.model.common import Misreading, Surname
from rodokmen.model.conclusions import AttributeFact, Couple, Fact
from rodokmen.model.enums import (
    Certainty,
    ContributionKind,
    FactKind,
    MediaSide,
    MisreadingField,
    NoteKind,
    PathMode,
    PathOwner,
    PathState,
    RecordKind,
    Restriction,
)
from rodokmen.model.family import Contribution, Note
from rodokmen.model.ids import (
    Agent,
    ContributionId,
    LeadId,
    MisreadingId,
    NoteId,
    PersonaId,
    PersonId,
    PlaceId,
    ReasoningId,
    RecordId,
    RelationshipId,
    RepositoryId,
    SearchId,
    SourceId,
    SurnameId,
)
from rodokmen.model.kinds import Entity, EntityKind, decode_entity, encode_entity, kind_of
from rodokmen.model.log import LogEntry, NetworkLog, SearchEndLog
from rodokmen.model.research import ResearchPath, SearchTarget
from rodokmen.model.values import EvidenceRef, PlaceRef
from tests.factories import attr, birth, fact, parent_child, sample_entities


def test_fact_union_narrows_by_kind():
    ta = TypeAdapter(Fact)
    f = ta.validate_python(
        {
            "id": "tv-000001",
            "kind": "occupation",
            "person": "os-0001",
            "certainty": "probable",
            "evidence": [{"record": "ci-000001"}],
            "value": {"text": "mlynář"},
            "attribution": {"by": "claude"},
        }
    )
    assert isinstance(f, AttributeFact)


def test_positive_fact_cannot_cite_search():
    with pytest.raises(ValidationError, match="negativ"):
        birth("tv-000001", "os-0001", evidence=(SearchId("hl-0001"),))


def test_negated_fact_may_cite_search():
    b = birth("tv-000001", "os-0001", evidence=(SearchId("hl-0001"),), negated=True)
    assert b.negated


def test_set_fields_sorted():
    n = Note(
        id=NoteId("po-0001"),
        kind=NoteKind.WORKING,
        text="x",
        about=(PersonId("os-0002"), PlaceId("mi-0001"), PersonId("os-0001")),
        attribution=attr(),
    )
    assert n.about == (PlaceId("mi-0001"), PersonId("os-0001"), PersonId("os-0002"))


def test_search_target_sorted():
    t = SearchTarget(
        surnames=("Novák", "Dvořák", "Novák"),
        given=("Jan", "Adam"),
        record_kinds=(RecordKind.INDEX, RecordKind.BIRTH, RecordKind.INDEX),
    )
    assert t.surnames == ("Dvořák", "Novák") and t.given == ("Adam", "Jan")
    assert t.record_kinds == (RecordKind.BIRTH, RecordKind.INDEX)


def test_misreading_scope_and_surname_stems_sorted():
    m = Misreading(
        id=MisreadingId("zc-0001"),
        reading="a",
        correct="b",
        field=MisreadingField.SURNAME,
        scope=(RecordId("ci-000002"), PersonaId("vy-000001"), RecordId("ci-000001")),
        proof=ReasoningId("uv-0001"),
        attribution=attr(),
    )
    assert m.scope == (RecordId("ci-000001"), RecordId("ci-000002"), PersonaId("vy-000001"))
    s = Surname(id=SurnameId("pj-0001"), name="X", stems=("b", "a", "b"), attribution=attr())
    assert s.stems == ("a", "b")


def _couple(a: str, b: str) -> Couple:
    return Couple(
        id=RelationshipId("vz-000001"),
        partners=(PersonId(a), PersonId(b)),
        certainty=Certainty.PROBABLE,
        evidence=(EvidenceRef(record=RecordId("ci-000001")),),
        attribution=attr(),
    )


def test_couple_partners_numeric_order():
    assert _couple("os-0999", "os-10000").partners == (PersonId("os-0999"), PersonId("os-10000"))
    with pytest.raises(ValidationError):
        _couple("os-10000", "os-0999")
    with pytest.raises(ValidationError):
        _couple("os-0001", "os-0001")


def test_couple_needs_evidence():
    with pytest.raises(ValidationError, match="doklad"):
        Couple(
            id=RelationshipId("vz-000001"),
            partners=(PersonId("os-0001"),),
            certainty=Certainty.PROBABLE,
            attribution=attr(),
        )


def test_parent_child_not_self():
    with pytest.raises(ValidationError):
        parent_child("vz-000001", "os-0001", "os-0001")


def _contribution(processed: bool) -> Contribution:
    return Contribution(
        id=ContributionId("pr-000001"),
        kind=ContributionKind.MESSAGE,
        at=date(2026, 1, 2),
        author="Teta",
        processed=processed,
        produced=(PersonId("os-0001"),),
        attribution=attr(),
    )


def test_contribution_produced_implies_processed():
    assert _contribution(True).processed
    with pytest.raises(ValidationError, match="processed"):
        _contribution(False)


def test_log_entry_union():
    ta = TypeAdapter(LogEntry)
    e = ta.validate_python({"event": "network", "at": "2026-01-02T10:00:00+01:00", "url": "https://example.org/x"})
    assert isinstance(e, NetworkLog)
    e2 = ta.validate_python({"event": "search_end", "at": "2026-01-02T10:00:00+01:00", "result": "found"})
    assert isinstance(e2, SearchEndLog)
    with pytest.raises(ValidationError):
        ta.validate_python({"event": "network", "at": "2026-01-02T10:00:00", "url": "https://example.org/x"})


def test_agent_in_attribution():
    assert attr().by == Agent("claude")


def test_research_path_target_and_owner_are_optional():
    path = ResearchPath(text="Matrika", mode=PathMode.FAMILY, state=PathState.OPEN)
    assert path.target is None and path.owner is None
    data = {"text": "Matrika", "mode": "written", "state": "open", "owner": "user", "target": "ar-0001"}
    loaded = ResearchPath.model_validate(data)
    assert (loaded.owner, type(loaded.target)) == (PathOwner.USER, RepositoryId)
    assert type(ResearchPath.model_validate(data | {"target": "zd-0001"}).target) is SourceId
    assert type(ResearchPath.model_validate(data | {"target": "ci-000001"}).target) is RecordId
    with pytest.raises(ValidationError):
        ResearchPath.model_validate(data | {"target": "os-0001"})


def test_place_certainty_needs_a_place():
    ref = PlaceRef(place=PlaceId("mi-0001"), place_certainty=Certainty.PROBABLE)
    assert ref.place_certainty is Certainty.PROBABLE
    with pytest.raises(ValidationError, match="place_certainty"):
        PlaceRef(original="Testov", place_certainty=Certainty.PROBABLE)


def test_new_fields_are_optional_and_not_written_when_empty():
    entities = sample_entities()
    assert b"restriction" not in encode_entity(fact(FactKind.DEATH, "tv-000001", "os-0001"))
    assert b"side" not in encode_entity(entities[EntityKind.MEDIA])
    assert b"lead" not in encode_entity(entities[EntityKind.FAMILY_QUESTION])


@pytest.mark.parametrize(
    "entity",
    [
        *(evolve(birth("tv-000001", "os-0001"), restriction=r) for r in Restriction),
        *(evolve(sample_entities()[EntityKind.MEDIA], side=s) for s in MediaSide),
        evolve(sample_entities()[EntityKind.FAMILY_QUESTION], lead=LeadId("st-0001")),
    ],
)
def test_restriction_side_and_lead_round_trip(entity: Entity):
    assert decode_entity(kind_of(entity), encode_entity(entity)) == entity
