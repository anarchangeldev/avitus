"""Warnings about the events of one life: what cannot have happened in the order the dates say."""

from collections.abc import Iterator
from itertools import product
from typing import NamedTuple

from rodokmen.labels import label
from rodokmen.model.conclusions import Couple, EventFact
from rodokmen.model.dates import GenDate, known_bounds
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import Certainty, CoupleEventKind, FactKind
from rodokmen.model.ids import PersonId, id_sort_key
from rodokmen.model.kinds import EntityKind
from rodokmen.project import Project
from rodokmen.rules.warnings.base import ResearchWarning, WarningRule, each
from rodokmen.storage.store import Store

type _Kind = FactKind | CoupleEventKind

_BIRTH, _BAPTISM, _DEATH, _BURIAL = FactKind.BIRTH, FactKind.BAPTISM, FactKind.DEATH, FactKind.BURIAL
_MARRIAGE = CoupleEventKind.MARRIAGE
# (earlier, later): the later one cannot come before the earlier one
_ORDER: tuple[tuple[_Kind, _Kind], ...] = (
    (_BIRTH, _BAPTISM),
    (_BIRTH, _MARRIAGE),
    (_BIRTH, _DEATH),
    (_BIRTH, _BURIAL),
    (_BAPTISM, _DEATH),
    (_BAPTISM, _BURIAL),
    (_MARRIAGE, _DEATH),
    (_MARRIAGE, _BURIAL),
    (_DEATH, _BURIAL),
)


class _Event(NamedTuple):
    kind: _Kind
    id: str  # of the fact, of the couple for a marriage
    date: GenDate


def _event_order(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """Two events of a person in an impossible order, such as a wedding after the death."""
    lives = _lives(store)
    for person in sorted(lives, key=id_sort_key):
        for kinds in _ORDER:
            earlier, later = ([e for e in lives[person] if e.kind is kind] for kind in kinds)
            for first, then in product(earlier, later):
                if _surely_before(then.date, first.date):
                    yield ResearchWarning(
                        rule="event_order",
                        ids=(person, first.id, then.id),
                        message=f"{person}: {_said(then)} je dřív než {_said(first)}",
                        hint=f"rodokmen person show {person}",
                    )


def _lives(store: Store) -> dict[PersonId, list[_Event]]:
    """The dated events that hold, by person."""
    lives: dict[PersonId, list[_Event]] = {}
    for fact in each(store, EntityKind.FACT, EventFact):
        date = fact.value.date
        if date is not None and not fact.negated and fact.certainty is not Certainty.DISPROVED:
            lives.setdefault(fact.person, []).append(_Event(fact.kind, fact.id, date))
    for couple in each(store, EntityKind.COUPLE, Couple):
        if couple.certainty is Certainty.DISPROVED:
            continue
        for event in couple.events:
            if event.kind is _MARRIAGE and event.date is not None and event.certainty is not Certainty.DISPROVED:
                for partner in couple.partners:
                    lives.setdefault(partner, []).append(_Event(event.kind, couple.id, event.date))
    return lives


def _surely_before(a: GenDate, b: GenDate) -> bool:
    """Every day `a` can mean comes before every day `b` can mean."""
    first, second = known_bounds(a), known_bounds(b)
    if first is None or second is None or first.latest is None or second.earliest is None:
        return False
    return first.latest < second.earliest


def _said(event: _Event) -> str:
    word = label(event.kind) if isinstance(event.kind, FactKind) else "sňatek"  # couple events have no labels
    return f"{word} {format_cs(event.date)} ({event.id})"


EVENT_RULES: tuple[tuple[str, WarningRule], ...] = (("event_order", _event_order),)
