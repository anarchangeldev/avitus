"""Conclusion entities (typy.md 5.2): person, facts, identification, relationships."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from rodokmen.model.base import Frozen
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    EvidenceKind,
    FactKind,
    IdentificationState,
    LifeStatus,
    ParentKind,
    PrivacyOverride,
    Restriction,
    Sex,
)
from rodokmen.model.ids import (
    FactId,
    IdentificationId,
    MediaId,
    PersonaId,
    PersonId,
    ReasoningId,
    RelationshipId,
    SearchId,
    id_sort_key,
)
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.text import MarkedText
from rodokmen.model.values import Age, Attribution, ExternalId, PersonName, PlaceRef


class Person(Frozen):
    id: PersonId
    sex: Sex
    life: LifeStatus
    privacy: PrivacyOverride | None = None
    display_name: str | None = None
    media: tuple[MediaId, ...] = ()  # ordered as on the card
    external_ids: tuple[ExternalId, ...] = ()
    couple_order: tuple[RelationshipId, ...] = ()  # only when the dates of the couples' first events cannot order them
    attribution: Attribution


class NameValue(Frozen):
    name: PersonName


class EventValue(Frozen):
    date: GenDate | None = None
    place: PlaceRef | None = None
    age: Age | None = None
    cause: str | None = None


class AttributeValue(Frozen):
    text: str | None = None
    date: GenDate | None = None  # attested at a date ("residence 1871")
    period: Period | None = None  # holds from-to
    place: PlaceRef | None = None

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if not (self.text or self.place):
            raise ValueError("atribut bez textu i místa")
        if self.date and self.period:
            raise ValueError("date nebo period, ne obojí")
        return self


class FactBase(Frozen):
    id: FactId
    kind: FactKind
    person: PersonId
    certainty: Certainty
    preferred: bool = False
    negated: bool = False
    evidence: Annotated[tuple[EvidenceRef | SearchId, ...], Field(min_length=1)]
    description: MarkedText | None = None
    restriction: Restriction | None = None
    attribution: Attribution

    @model_validator(mode="after")
    def _neg(self) -> Self:
        if not self.negated and any(isinstance(e, SearchId) for e in self.evidence):
            raise ValueError("hledání jako doklad jen u negativního faktu")
        return self


class NameFact(FactBase):
    kind: Literal[FactKind.NAME]  # pyright: ignore[reportIncompatibleVariableOverride]
    value: NameValue


class EventFact(FactBase):
    kind: Literal[  # pyright: ignore[reportIncompatibleVariableOverride]
        FactKind.BIRTH,
        FactKind.BAPTISM,
        FactKind.DEATH,
        FactKind.BURIAL,
        FactKind.LEGITIMATION,
        FactKind.ADOPTION,
        FactKind.CONFIRMATION,
        FactKind.EMIGRATION,
        FactKind.IMMIGRATION,
    ]
    value: EventValue


class AttributeFact(FactBase):
    kind: Literal[  # pyright: ignore[reportIncompatibleVariableOverride]
        FactKind.OCCUPATION,
        FactKind.SOCIAL_STATUS,
        FactKind.RESIDENCE,
        FactKind.DOMICILE,
        FactKind.RELIGION,
        FactKind.MILITARY_SERVICE,
        FactKind.RANK,
        FactKind.TITLE,
        FactKind.EDUCATION,
        FactKind.PROPERTY,
        FactKind.ORIGIN,
        FactKind.MEMORIAL,
        FactKind.OTHER,
    ]
    value: AttributeValue


Fact = Annotated[NameFact | EventFact | AttributeFact, Field(discriminator="kind")]


class Identification(Frozen):
    id: IdentificationId
    persona: PersonaId
    person: PersonId
    state: IdentificationState
    certainty: Certainty
    evidence_kind: EvidenceKind | None = None
    reason: MarkedText | None = None
    reasoning: ReasoningId | None = None
    search: SearchId | None = None
    attribution: Attribution

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if not (self.reason or self.reasoning):
            raise ValueError("ztotožnění potřebuje reason nebo reasoning")
        return self


class ParentChild(Frozen):
    id: RelationshipId
    parent: PersonId
    child: PersonId
    kind: ParentKind
    certainty: Certainty
    preferred: bool = False
    evidence: Annotated[tuple[EvidenceRef, ...], Field(min_length=1)]
    attribution: Attribution

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.parent == self.child:
            raise ValueError("rodič = dítě")
        return self


class CoupleEvent(Frozen):
    kind: CoupleEventKind
    date: GenDate | None = None
    place: PlaceRef | None = None
    certainty: Certainty
    preferred: bool = False
    evidence: tuple[EvidenceRef, ...] = ()
    description: MarkedText | None = None


class Couple(Frozen):
    id: RelationshipId
    partners: tuple[PersonId] | tuple[PersonId, PersonId]
    partner_name: PersonName | None = None  # only for an unknown partner, as the source names him
    events: tuple[CoupleEvent, ...] = ()
    child_order: tuple[PersonId, ...] = ()
    certainty: Certainty
    evidence: tuple[EvidenceRef, ...] = ()
    attribution: Attribution

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if len(self.partners) == 2:
            a, b = self.partners
            if a == b or id_sort_key(a) > id_sort_key(b):
                raise ValueError("partneři: dvě různé osoby, seřazené podle ID")
            if self.partner_name:
                raise ValueError("partner_name jen u jednoho známého partnera")
        if not self.evidence and not any(e.evidence for e in self.events):
            raise ValueError("pár bez dokladu")
        return self
