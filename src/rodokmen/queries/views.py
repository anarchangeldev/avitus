"""The lines and references listings are built from: what a command shows of an entity, with Czech texts."""

import contextlib
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated

from pydantic import AfterValidator

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.conclusions import AttributeValue, EventValue, NameFact
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import (
    Certainty,
    DateQuality,
    FactKind,
    IdentificationState,
    LeadState,
    NameKind,
    NoteKind,
    PersonaRole,
    ReasoningKind,
    SearchResult,
)
from rodokmen.model.family import Note
from rodokmen.model.ids import FactId, LeadId, NoteId, PersonaId, PersonId, ReasoningId, RecordId, SearchId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import Lead, Reasoning, Search
from rodokmen.model.sources import Persona
from rodokmen.model.text import Timestamp, mark_targets, replace_marks
from rodokmen.model.values import PlaceRef
from rodokmen.queries.facts import NO_NAME, AnyFact, display_name, life_years, name_text
from rodokmen.queries.resolve import resolve_id
from rodokmen.storage.store import Store

DEFAULT_LIMIT = 10
_TEXT_LIMIT = 120


def cut(text: str) -> str:
    return text if len(text) <= _TEXT_LIMIT else text[: _TEXT_LIMIT - 1] + "…"


ShortText = Annotated[str, AfterValidator(cut)]


class PersonRef(Frozen):
    id: PersonId
    name: str
    years: str


class FactLine(Frozen):
    id: FactId
    kind: FactKind
    name_kind: NameKind | None
    text: str
    certainty: Certainty
    preferred: bool
    evidence: tuple[str, ...]  # the persona (else the record) of each evidence, or the search


class LeadRef(Frozen):
    id: LeadId
    title: str
    state: LeadState


class NoteRef(Frozen):
    id: NoteId
    kind: NoteKind
    text: ShortText


class ReasoningRef(Frozen):
    id: ReasoningId
    kind: ReasoningKind
    text: ShortText


class SearchLine(Frozen):
    id: SearchId
    goal: str
    started: Timestamp
    result: SearchResult | None  # None = running
    coverage: int  # number of covered parts


class PersonaLine(Frozen):
    id: PersonaId
    record: RecordId
    role: PersonaRole
    name: str
    state: IdentificationState | None  # None = none, or (no person asked) only rejected ones


class Clipped[T](Frozen):
    items: tuple[T, ...]
    more: int = 0  # how many were left out


def clip[T](items: Sequence[T], limit: int | None) -> Clipped[T]:
    """The first `limit` items and the number of the others; None (`--detail`) keeps all."""
    kept = tuple(items) if limit is None else tuple(items[:limit])
    return Clipped(items=kept, more=len(items) - len(kept))


def person_ref(store: Store, id: PersonId) -> PersonRef:
    return PersonRef(id=id, name=display_name(store, id), years=life_years(store, id))


def fact_line(store: Store, fact: AnyFact) -> FactLine:
    return FactLine(
        id=fact.id,
        kind=fact.kind,
        name_kind=fact.value.name.kind if isinstance(fact, NameFact) else None,
        text=_fact_text(store, fact),
        certainty=fact.certainty,
        preferred=fact.preferred,
        evidence=tuple(
            dict.fromkeys(str(e.persona or e.record) if isinstance(e, EvidenceRef) else str(e) for e in fact.evidence)
        ),
    )


def lead_ref(store: Store, id: LeadId) -> LeadRef:
    lead = store.get_as(Lead, id)
    return LeadRef(id=id, title=lead.title, state=lead.state)


def note_ref(store: Store, id: NoteId) -> NoteRef:
    note = store.get_as(Note, id)
    return NoteRef(id=id, kind=note.kind, text=note.text)


def reasoning_ref(store: Store, id: ReasoningId) -> ReasoningRef:
    reasoning = store.get_as(Reasoning, id)
    return ReasoningRef(id=id, kind=reasoning.kind, text=reasoning.text)


def search_line(store: Store, id: SearchId) -> SearchLine:
    search = store.get_as(Search, id)
    return SearchLine(
        id=id, goal=search.goal, started=search.started, result=search.result, coverage=len(search.coverage)
    )


def persona_line(store: Store, id: PersonaId, person: PersonId | None = None) -> PersonaLine:
    """`state`: of the identification with `person`; without one, accepted, else proposed, else None."""
    persona = store.get_as(Persona, id)
    return PersonaLine(
        id=id,
        record=persona.record,
        role=persona.role,
        name=persona.names[0].original,
        state=_identification_state(store, id, person),
    )


def _identification_state(store: Store, persona: PersonaId, person: PersonId | None) -> IdentificationState | None:
    rows = store.conn.execute(
        "select state from identification where persona = ? and (? is null or person = ?)", (persona, person, person)
    )
    states = {IdentificationState(str(r[0])) for r in rows}
    preference = [IdentificationState.ACCEPTED, IdentificationState.PROPOSED]
    if person is not None:  # a rejection says something about this pair only
        preference.append(IdentificationState.REJECTED)
    return next((s for s in preference if s in states), None)


def marked_names(store: Store, texts: Iterable[str]) -> dict[str, str]:
    """Of the persons marked in `texts`, by the ID as written; one that cannot be read is left out."""
    found: dict[str, str] = {}
    for id in (target for text in texts for target in mark_targets(text)):
        with contextlib.suppress(RodokmenError):
            if isinstance(now := resolve_id(store, id).id, PersonId):
                found[id] = display_name(store, now)
    return found


def with_names(text: str, names: Mapping[str, str]) -> str:
    """The marks as words: their own text, else the name; what has neither stays an ID."""
    return replace_marks(text, lambda id, own, _: own or names.get(id, str(id)))


def when_where(store: Store, date: GenDate | None, place: PlaceRef | None) -> str:
    """„1875, Testov č. 3“: the date and the place of an event, as far as they are known."""
    return ", ".join(p for p in (_date(date), _place(store, place)) if p)


def _fact_text(store: Store, fact: AnyFact) -> str:
    """The data of the fact; without any its description, else a placeholder."""
    description = cut(fact.description) if fact.description else ""
    if isinstance(fact, NameFact):
        name = fact.value.name
        shown = name_text(name) or description or NO_NAME
        text = " ".join(p for p in (shown, _period(name.period)) if p)
    else:
        text = _value_text(store, fact.value) or description
    if fact.negated:
        return f"nenastalo: {text}" if text else "nenastalo"
    return text or "(bez údajů)"


def _value_text(store: Store, value: EventValue | AttributeValue) -> str:
    if isinstance(value, EventValue):
        parts = (
            _date(value.date) + _reserve(value.date),
            _place(store, value.place),
            f"věk {value.age.original}" if value.age else "",
            f"příčina: {value.cause}" if value.cause else "",
        )
    else:
        when = _date(value.date) or _period(value.period)
        parts = (" ".join(p for p in (value.text, when) if p), _place(store, value.place))
    return ", ".join(p for p in parts if p)


def _date(date: GenDate | None) -> str:
    return format_cs(date) if date else ""


def _reserve(date: GenDate | None) -> str:
    """An age in a register is rounded or wrong by years, however exact the date counted from it looks."""
    return " (z věku, hledej ±2 roky)" if date and date.quality is DateQuality.CALCULATED else ""


def _period(period: Period | None) -> str:
    if period is None:
        return ""
    if period.start and period.end:
        return f"{format_cs(period.start)}–{format_cs(period.end)}"
    if period.start:
        return f"od {format_cs(period.start)}"
    return f"do {format_cs(period.end)}" if period.end else ""


def _place(store: Store, ref: PlaceRef | None) -> str:
    """The current name of the place (else the source's wording), the wording when it differs, the house number."""
    if ref is None:
        return ""
    name = store.get_as(Place, ref.place).current_name if ref.place else ref.original
    wording = f"(„{ref.original}“)" if ref.original and ref.original != name else ""
    text = " ".join(p for p in (name, wording, ref.house_text(), "(?)" if ref.uncertain else "") if p)
    return ", ".join(p for p in (text, ref.sub_location) if p)
