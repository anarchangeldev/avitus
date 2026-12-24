"""Family and web entities (typy.md 5.5)."""

from typing import Self

from pydantic import model_validator

from rodokmen.model.base import Frozen
from rodokmen.model.enums import ContributionKind, NoteKind, QuestionState, Restriction, SiteTextKey
from rodokmen.model.ids import (
    AnyId,
    ArticleId,
    ContributionId,
    LeadId,
    MediaId,
    NoteId,
    PersonId,
    PlaceId,
    QuestionId,
    RecordId,
    SourceId,
)
from rodokmen.model.sets import IdSet
from rodokmen.model.text import MarkedText, Timestamp
from rodokmen.model.values import Attribution


class FamilyQuestion(Frozen):
    id: QuestionId
    text: MarkedText
    state: QuestionState
    persons: IdSet[PersonId] = ()
    audience: str | None = None
    wants_document: bool = False
    lead: LeadId | None = None  # the lead it was asked for
    attribution: Attribution


class Contribution(Frozen):
    id: ContributionId
    kind: ContributionKind
    at: Timestamp
    author: str
    author_person: PersonId | None = None
    about: PersonId | None = None  # at whose card it was sent
    text: str | None = None
    question: QuestionId | None = None
    media: tuple[MediaId, ...] = ()
    processed: bool = False
    not_relevant: bool = False
    produced: IdSet[AnyId] = ()
    external_id: str | None = None
    note: MarkedText | None = None
    attribution: Attribution

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.produced and not self.processed:
            raise ValueError("příspěvek, ze kterého něco vzniklo, musí být processed")
        return self


class Note(Frozen):
    id: NoteId
    kind: NoteKind
    text: MarkedText
    about: IdSet[AnyId] = ()
    public: bool = False
    restriction: Restriction | None = None  # a withheld note is in neither edition of the website, whatever `public`
    attribution: Attribution


class Article(Frozen):
    id: ArticleId
    title: str
    text: MarkedText
    teaser: MarkedText | None = None
    order: int
    public: bool = False
    on_home: bool = False
    sources: tuple[RecordId | SourceId, ...] = ()  # what it stands on; the website writes it out under the story
    places: IdSet[PlaceId] = ()  # where it takes place; the map of the website marks them
    attribution: Attribution


class SiteText(Frozen):  # identity is `key`, not an ID
    key: SiteTextKey
    title: str | None = None
    paragraphs: tuple[MarkedText, ...] = ()
    media: MediaId | None = None
    caption: str | None = None
    attribution: Attribution
