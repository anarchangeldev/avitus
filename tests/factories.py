"""Minimal valid entities with invented data, shared by the tests."""

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

from pydantic import TypeAdapter

from rodokmen.model.common import MediaFile, Misreading, Place, PlaceName, PlaceParent, Surname
from rodokmen.model.conclusions import (
    AttributeFact,
    AttributeValue,
    Couple,
    CoupleEvent,
    EventFact,
    EventValue,
    Fact,
    Identification,
    NameFact,
    NameValue,
    ParentChild,
    Person,
)
from rodokmen.model.enums import (
    EVENT_FACTS,
    Certainty,
    ContributionKind,
    FactKind,
    IdentificationState,
    LeadKind,
    LeadState,
    LifeStatus,
    MediaKind,
    MisreadingField,
    NameKind,
    NoteKind,
    ParentKind,
    PersonaRole,
    PlaceKind,
    QuestionState,
    ReasoningKind,
    ReasoningState,
    RecordKind,
    RepositoryKind,
    RequestState,
    SearchResult,
    Sex,
    SiteTextKey,
    SourceKind,
    SourceQuality,
    Thoroughness,
)
from rodokmen.model.family import Article, Contribution, FamilyQuestion, Note, SiteText
from rodokmen.model.ids import (
    Agent,
    AnyId,
    ArticleId,
    ContributionId,
    FactId,
    IdentificationId,
    LeadId,
    MediaId,
    MisreadingId,
    NoteId,
    PersonaId,
    PersonId,
    PlaceId,
    QuestionId,
    ReasoningId,
    RecordId,
    RelationshipId,
    RepositoryId,
    RequestId,
    SearchId,
    SourceId,
    SurnameId,
    id_sort_key,
    parse_id,
)
from rodokmen.model.kinds import Entity, EntityKind, encode_entity, entity_key, kind_of
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import ArchiveRequest, Coverage, Lead, Reasoning, Search
from rodokmen.model.sources import Persona, Record, Repository, Source
from rodokmen.model.values import Attribution, Coords, PersonaName, PersonaRelation, PersonName, SourceLocator
from rodokmen.storage.index import open_index, refresh
from rodokmen.storage.layout import entity_path


def attr() -> Attribution:
    return Attribution(by=Agent("claude"))


def person(id: str, sex: Sex = Sex.M) -> Person:
    return Person(id=PersonId(id), sex=sex, life=LifeStatus.DECEASED, attribution=attr())


def surname(id: str, name: str, stems: tuple[str, ...]) -> Surname:
    return Surname(id=SurnameId(id), name=name, stems=stems, attribution=attr())


def source(id: str) -> Source:
    return Source(
        id=SourceId(id),
        kind=SourceKind.PARISH_REGISTER,
        title="Křtěnka Testov 1800–1820",
        quality=SourceQuality.ORIGINAL,
        attribution=attr(),
    )


def repository(id: str) -> Repository:
    return Repository(id=RepositoryId(id), name="Archiv Testov", kind=RepositoryKind.ARCHIVE, attribution=attr())


def record(id: str, source: str, kind: RecordKind = RecordKind.BIRTH, external_ref: str | None = None) -> Record:
    return Record(
        id=RecordId(id),
        source=SourceId(source),
        kind=kind,
        locator=SourceLocator(external_ref=external_ref) if external_ref else SourceLocator(),
        attribution=attr(),
    )


def persona(
    id: str,
    record: str,
    surname: str | None = None,
    surname_id: str | None = None,
    relations: tuple[PersonaRelation, ...] = (),
) -> Persona:
    given = "Jan"
    original = f"{given} {surname}" if surname else given
    return Persona(
        id=PersonaId(id),
        record=RecordId(record),
        role=PersonaRole.PRINCIPAL,
        names=(
            PersonaName(
                original=original,
                given=given,
                surname=surname,
                surname_id=SurnameId(surname_id) if surname_id else None,
            ),
        ),
        relations=relations,
        attribution=attr(),
    )


def identification(
    id: str, persona: str, person: str, state: IdentificationState = IdentificationState.ACCEPTED
) -> Identification:
    return Identification(
        id=IdentificationId(id),
        persona=PersonaId(persona),
        person=PersonId(person),
        state=state,
        certainty=Certainty.PROBABLE,
        reason="shoda jména a místa",
        attribution=attr(),
    )


def _chain_number(person_id: str, n: int) -> int:
    """The number of the record, persona and identification of the `n`-th evidence chain of a person
    (os-0001: 1, 2, …; os-0002: 101, 102, …)."""
    if not 1 <= n <= 99:
        raise ValueError(f"n={n} mimo 1–99")
    return (PersonId(person_id).number - 1) * 100 + n


def evidence_ref(person_id: str, n: int = 1) -> EvidenceRef:
    """The record and persona of `evidence_chain(person_id, n)`."""
    k = _chain_number(person_id, n)
    return EvidenceRef(record=RecordId(f"ci-{k:06d}"), persona=PersonaId(f"vy-{k:06d}"))


def birth(
    id: str,
    person: str,
    *,
    preferred: bool = False,
    negated: bool = False,
    evidence: tuple[EvidenceRef | SearchId, ...] | None = None,
) -> EventFact:
    return EventFact(
        id=FactId(id),
        kind=FactKind.BIRTH,
        person=PersonId(person),
        certainty=Certainty.PROBABLE,
        preferred=preferred,
        negated=negated,
        evidence=(evidence_ref(person),) if evidence is None else evidence,
        value=EventValue(),
        attribution=attr(),
    )


def name_fact(
    id: str,
    person: str,
    kind: NameKind = NameKind.BIRTH,
    preferred: bool = False,
    *,
    evidence: tuple[EvidenceRef | SearchId, ...] | None = None,
) -> NameFact:
    return NameFact(
        id=FactId(id),
        kind=FactKind.NAME,
        person=PersonId(person),
        certainty=Certainty.PROBABLE,
        preferred=preferred,
        evidence=(evidence_ref(person),) if evidence is None else evidence,
        value=NameValue(name=PersonName(kind=kind, given="Jan", surname="Testovský")),
        attribution=attr(),
    )


_FACT: TypeAdapter[Fact] = TypeAdapter(Fact)


def fact(
    kind: FactKind,
    id: str,
    person: str,
    *,
    value: NameValue | EventValue | AttributeValue | None = None,
    certainty: Certainty = Certainty.PROBABLE,
    preferred: bool = False,
    negated: bool = False,
    evidence: tuple[EvidenceRef | SearchId, ...] | None = None,
) -> NameFact | EventFact | AttributeFact:
    """A fact of any kind; the default value and evidence are valid for it. A `value` of the wrong type for the
    kind fails validation."""
    if value is None:
        if kind is FactKind.NAME:
            value = NameValue(name=PersonName(given="Jan", surname="Testovský"))
        else:
            value = EventValue() if kind in EVENT_FACTS else AttributeValue(text="mlynář")
    return _FACT.validate_python(
        {
            "id": FactId(id),
            "kind": kind,
            "person": PersonId(person),
            "certainty": certainty,
            "preferred": preferred,
            "negated": negated,
            "evidence": (evidence_ref(person),) if evidence is None else evidence,
            "value": value,
            "attribution": attr(),
        }
    )


def parent_child(
    id: str,
    parent: str,
    child: str,
    *,
    kind: ParentKind = ParentKind.BIOLOGICAL,
    preferred: bool = False,
    certainty: Certainty = Certainty.PROBABLE,
    evidence: tuple[EvidenceRef, ...] | None = None,
) -> ParentChild:
    """The default evidence is the child's first chain."""
    return ParentChild(
        id=RelationshipId(id),
        parent=PersonId(parent),
        child=PersonId(child),
        kind=kind,
        certainty=certainty,
        preferred=preferred,
        evidence=(evidence_ref(child),) if evidence is None else evidence,
        attribution=attr(),
    )


def couple(
    id: str,
    first: str,
    second: str | None = None,
    *,
    partner_name: PersonName | None = None,
    events: tuple[CoupleEvent, ...] = (),
    certainty: Certainty = Certainty.PROBABLE,
    evidence: tuple[EvidenceRef, ...] | None = None,
) -> Couple:
    """Partners in any order (sorted by ID); the default evidence is the first chain of `first`."""
    partners = (PersonId(first),)
    if second is not None:
        a, b = sorted((partners[0], PersonId(second)), key=id_sort_key)
        partners = (a, b)
    return Couple(
        id=RelationshipId(id),
        partners=partners,
        partner_name=partner_name,
        events=events,
        certainty=certainty,
        evidence=(evidence_ref(first),) if evidence is None else evidence,
        attribution=attr(),
    )


def place(
    id: str,
    name: str = "Testov",
    *,
    kind: PlaceKind = PlaceKind.VILLAGE,
    parents: tuple[PlaceParent, ...] = (),
    coords: Coords | None = None,
) -> Place:
    return Place(
        id=PlaceId(id), kind=kind, names=(PlaceName(text=name),), parents=parents, coords=coords, attribution=attr()
    )


def lead(
    id: str,
    title: str = "Stopa",
    *,
    kind: LeadKind = LeadKind.CLUE,
    state: LeadState = LeadState.NEW,
    about: tuple[str, ...] = (),
) -> Lead:
    return Lead(
        id=LeadId(id),
        kind=kind,
        state=state,
        title=title,
        description="Popis stopy",
        about=tuple(cast(AnyId, parse_id(a)) for a in about),
        attribution=attr(),
    )


def search(id: str, result: SearchResult | None = None, with_evidence: bool = False) -> Search:
    coverage = (Coverage(source=SourceId("zd-0001"), thoroughness=Thoroughness.WITH_EVIDENCE),) if with_evidence else ()
    return Search(
        id=SearchId(id),
        goal="Najít křest Jana Testovského",
        started=date(2026, 1, 2),
        result=result,
        coverage=coverage,
        attribution=attr(),
    )


def note(id: str, text: str) -> Note:
    return Note(id=NoteId(id), kind=NoteKind.CONTEXT, text=text, attribution=attr())


def evidence_chain(person_id: str, n: int = 1) -> tuple[Entity, ...]:
    """Source, record, persona and an accepted identification of the persona with `person_id`; the default
    `evidence` of the fact and relationship factories points at chain 1 (`evidence_ref`). IDs are derived from
    `person_id` and `n`, so chains do not collide; the source zd-0001 is shared (the same entity in every chain).
    """
    ref = evidence_ref(person_id, n)
    assert ref.persona is not None
    return (
        source("zd-0001"),
        record(ref.record, "zd-0001"),
        persona(ref.persona, ref.record),
        identification(f"zt-{_chain_number(person_id, n):04d}", ref.persona, person_id),
    )


def sample_entities() -> dict[EntityKind, Entity]:
    """One valid entity of every kind (fully invented); closed only within `sample_database`."""
    ts = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
    out: list[Entity] = [
        Repository(id=RepositoryId("ar-0001"), kind=RepositoryKind.ARCHIVE, name="Archiv Testov", attribution=attr()),
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", surname="Testovský", surname_id="pj-0001"),
        person("os-0001"),
        fact(FactKind.OCCUPATION, "tv-000002", "os-0001"),
        identification("zt-0001", "vy-000001", "os-0001"),
        parent_child("vz-000001", "os-0001", "os-0002", preferred=True, evidence=(evidence_ref("os-0001"),)),
        couple("vz-000002", "os-0001", "os-0003"),
        place("mi-0001"),
        surname("pj-0001", "Testovský", ("testovsk",)),
        Misreading(
            id=MisreadingId("zc-0001"),
            reading="Chybné",
            correct="Správné",
            field=MisreadingField.SURNAME,
            proof=ReasoningId("uv-0001"),
            attribution=attr(),
        ),
        MediaFile(
            id=MediaId("so-000001"),
            kind=MediaKind.SCAN,
            path="media/scan-1.jpg",
            sha256="0" * 64,
            size=1234,
            mime="image/jpeg",
            attribution=attr(),
        ),
        search("hl-0001", SearchResult.FOUND),
        Reasoning(
            id=ReasoningId("uv-0001"),
            kind=ReasoningKind.CONCLUSION,
            state=ReasoningState.VALID,
            text="Šťastná shoda jména a místa.",
            attribution=attr(),
        ),
        lead("st-0001"),
        ArchiveRequest(
            id=RequestId("zr-0001"),
            label="ZA-01",
            title="Žádost o kopii",
            state=RequestState.COLLECTED,
            attribution=attr(),
        ),
        FamilyQuestion(id=QuestionId("ot-0001"), text="Kdo to byl?", state=QuestionState.OPEN, attribution=attr()),
        Contribution(
            id=ContributionId("pr-000001"),
            kind=ContributionKind.MESSAGE,
            at=ts,
            author="Teta",
            text="Pamatuji si to.",
            attribution=attr(),
        ),
        note("po-0001", "Poznámka"),
        Article(id=ArticleId("za-0001"), title="Zajímavost", text="Text", order=1, attribution=attr()),
        SiteText(key=SiteTextKey.INTRO, title="Úvod", paragraphs=("Odstavec",), attribution=attr()),
    ]
    return {kind_of(e): e for e in out}


def sample_database() -> tuple[Entity, ...]:
    """`sample_entities` with the two other persons its relationships name: passes every integrity rule."""
    return (person("os-0002"), person("os-0003", Sex.F), *sample_entities().values())


def write_entity(root: Path, e: Entity) -> None:
    """Write `data/<kind>/<key>.json` outside any transaction (for index tests)."""
    path = root / entity_path(kind_of(e), entity_key(e))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_entity(e))


def index_of(root: Path, *es: Entity) -> sqlite3.Connection:
    """Write the entities, open the index of `root` and refresh it; returns the connection."""
    for e in es:
        write_entity(root, e)
    conn = open_index(root)
    refresh(conn, root)
    return conn
