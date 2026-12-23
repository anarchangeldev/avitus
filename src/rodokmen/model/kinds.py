"""Registry of entity kinds and the JSON codec of entity files (typy.md 9.8)."""

from enum import StrEnum
from typing import assert_never

from pydantic import TypeAdapter

from rodokmen.model.common import MediaFile, Misreading, Place, Surname
from rodokmen.model.conclusions import (
    AttributeFact,
    Couple,
    EventFact,
    Fact,
    Identification,
    NameFact,
    ParentChild,
    Person,
)
from rodokmen.model.family import Article, Contribution, FamilyQuestion, Note, SiteText
from rodokmen.model.ids import (
    ID_CLASSES,
    ArticleId,
    ContributionId,
    EntityId,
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
)
from rodokmen.model.research import ArchiveRequest, Lead, Reasoning, Search
from rodokmen.model.sources import Persona, Record, Repository, Source


class EntityKind(StrEnum):
    REPOSITORY = "repository"
    SOURCE = "source"
    RECORD = "record"
    PERSONA = "persona"
    PERSON = "person"
    FACT = "fact"
    IDENTIFICATION = "identification"
    PARENT_CHILD = "parent_child"
    COUPLE = "couple"
    PLACE = "place"
    SURNAME = "surname"
    MISREADING = "misreading"
    MEDIA = "media"
    SEARCH = "search"
    REASONING = "reasoning"
    LEAD = "lead"
    ARCHIVE_REQUEST = "archive_request"
    FAMILY_QUESTION = "family_question"
    CONTRIBUTION = "contribution"
    NOTE = "note"
    ARTICLE = "article"
    SITE_TEXT = "site_text"


type Entity = (
    Repository
    | Source
    | Record
    | Persona
    | Person
    | NameFact
    | EventFact
    | AttributeFact
    | Identification
    | ParentChild
    | Couple
    | Place
    | Surname
    | Misreading
    | MediaFile
    | Search
    | Reasoning
    | Lead
    | ArchiveRequest
    | FamilyQuestion
    | Contribution
    | Note
    | Article
    | SiteText
)

_ID_KINDS: dict[type[EntityId], tuple[EntityKind, ...]] = {
    RepositoryId: (EntityKind.REPOSITORY,),
    SourceId: (EntityKind.SOURCE,),
    RecordId: (EntityKind.RECORD,),
    PersonaId: (EntityKind.PERSONA,),
    PersonId: (EntityKind.PERSON,),
    FactId: (EntityKind.FACT,),
    IdentificationId: (EntityKind.IDENTIFICATION,),
    RelationshipId: (EntityKind.PARENT_CHILD, EntityKind.COUPLE),
    PlaceId: (EntityKind.PLACE,),
    SurnameId: (EntityKind.SURNAME,),
    MisreadingId: (EntityKind.MISREADING,),
    MediaId: (EntityKind.MEDIA,),
    SearchId: (EntityKind.SEARCH,),
    ReasoningId: (EntityKind.REASONING,),
    LeadId: (EntityKind.LEAD,),
    RequestId: (EntityKind.ARCHIVE_REQUEST,),
    QuestionId: (EntityKind.FAMILY_QUESTION,),
    ContributionId: (EntityKind.CONTRIBUTION,),
    NoteId: (EntityKind.NOTE,),
    ArticleId: (EntityKind.ARTICLE,),
}
# ID prefix -> kinds that share it; the prefixes come from ID_CLASSES only (a class missing above fails the import)
_PREFIX_KINDS: dict[str, tuple[EntityKind, ...]] = {prefix: _ID_KINDS[c] for prefix, c in ID_CLASSES.items()}
_KIND_IDS: dict[EntityKind, type[EntityId]] = {kind: c for c, kinds in _ID_KINDS.items() for kind in kinds}


def kind_of(e: Entity) -> EntityKind:
    match e:
        case Repository():
            return EntityKind.REPOSITORY
        case Source():
            return EntityKind.SOURCE
        case Record():
            return EntityKind.RECORD
        case Persona():
            return EntityKind.PERSONA
        case Person():
            return EntityKind.PERSON
        case NameFact() | EventFact() | AttributeFact():
            return EntityKind.FACT
        case Identification():
            return EntityKind.IDENTIFICATION
        case ParentChild():
            return EntityKind.PARENT_CHILD
        case Couple():
            return EntityKind.COUPLE
        case Place():
            return EntityKind.PLACE
        case Surname():
            return EntityKind.SURNAME
        case Misreading():
            return EntityKind.MISREADING
        case MediaFile():
            return EntityKind.MEDIA
        case Search():
            return EntityKind.SEARCH
        case Reasoning():
            return EntityKind.REASONING
        case Lead():
            return EntityKind.LEAD
        case ArchiveRequest():
            return EntityKind.ARCHIVE_REQUEST
        case FamilyQuestion():
            return EntityKind.FAMILY_QUESTION
        case Contribution():
            return EntityKind.CONTRIBUTION
        case Note():
            return EntityKind.NOTE
        case Article():
            return EntityKind.ARTICLE
        case SiteText():
            return EntityKind.SITE_TEXT
        case _:
            assert_never(e)


def entity_key(e: Entity) -> str:
    """File stem: the ID, for SiteText its key."""
    if isinstance(e, SiteText):
        return e.key.value
    return str(e.id)


def kinds_for_prefix(prefix: str) -> tuple[EntityKind, ...]:
    return _PREFIX_KINDS.get(prefix, ())


def id_class(kind: EntityKind) -> type[EntityId]:
    """The ID class of a kind; `site_text` has none (its identity is `key`) and raises ValueError."""
    cls = _KIND_IDS.get(kind)
    if cls is None:
        raise ValueError(f"druh {kind.value} nemá ID")
    return cls


_ADAPTERS: dict[EntityKind, TypeAdapter[Entity]] = {
    EntityKind.REPOSITORY: TypeAdapter(Repository),
    EntityKind.SOURCE: TypeAdapter(Source),
    EntityKind.RECORD: TypeAdapter(Record),
    EntityKind.PERSONA: TypeAdapter(Persona),
    EntityKind.PERSON: TypeAdapter(Person),
    EntityKind.FACT: TypeAdapter(Fact),
    EntityKind.IDENTIFICATION: TypeAdapter(Identification),
    EntityKind.PARENT_CHILD: TypeAdapter(ParentChild),
    EntityKind.COUPLE: TypeAdapter(Couple),
    EntityKind.PLACE: TypeAdapter(Place),
    EntityKind.SURNAME: TypeAdapter(Surname),
    EntityKind.MISREADING: TypeAdapter(Misreading),
    EntityKind.MEDIA: TypeAdapter(MediaFile),
    EntityKind.SEARCH: TypeAdapter(Search),
    EntityKind.REASONING: TypeAdapter(Reasoning),
    EntityKind.LEAD: TypeAdapter(Lead),
    EntityKind.ARCHIVE_REQUEST: TypeAdapter(ArchiveRequest),
    EntityKind.FAMILY_QUESTION: TypeAdapter(FamilyQuestion),
    EntityKind.CONTRIBUTION: TypeAdapter(Contribution),
    EntityKind.NOTE: TypeAdapter(Note),
    EntityKind.ARTICLE: TypeAdapter(Article),
    EntityKind.SITE_TEXT: TypeAdapter(SiteText),
}
_ENTITY: TypeAdapter[Entity] = TypeAdapter(Entity)


def decode_entity(kind: EntityKind, data: bytes) -> Entity:
    return _ADAPTERS[kind].validate_json(data)


def encode_entity(e: Entity) -> bytes:
    return _ENTITY.dump_json(e, indent=1, exclude_defaults=True) + b"\n"
