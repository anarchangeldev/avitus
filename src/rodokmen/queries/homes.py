"""Where a person lived in which year, as far as the dated facts and weddings tell; computed, nothing is stored.

Between two places in different lands nobody knows when they moved, unless the emigration is recorded: such a year
belongs to both, and so do the events of either: one too many does less harm than one missing.
"""

from collections.abc import Iterable, Iterator
from typing import Final, NamedTuple

from rodokmen.model.conclusions import AttributeFact, CoupleEvent, EventFact
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import Certainty, FactKind
from rodokmen.model.ids import PlaceId
from rodokmen.queries.calendar import HistoricEvent
from rodokmen.queries.facts import AnyFact
from rodokmen.queries.lands import areas_of, land_of
from rodokmen.storage.store import Store

_NOT_A_HOME: Final = (
    FactKind.BURIAL,
    FactKind.MEMORIAL,
    FactKind.MILITARY_SERVICE,  # a front is not where one lived
    FactKind.ORIGIN,
)
_MOVES: Final = (FactKind.EMIGRATION, FactKind.IMMIGRATION)
_CZECH: Final = "Česko"
_ABROAD: Final = "?"  # they left and nobody knows where to


class Home(NamedTuple):
    year: int | None
    land: str | None  # a country of today
    areas: frozenset[str]


class Homes:
    def __init__(self, homes: Iterable[Home], left: Iterable[int] = ()) -> None:
        """`left`: the years of emigration."""
        all_homes = tuple(homes)
        self._undated = tuple(h for h in all_homes if h.year is None)
        self._dated = sorted((h.year, h) for h in all_homes if h.year is not None and h.land is not None)
        self._places = sorted((h.year, h.areas) for h in all_homes if h.year is not None)
        self._left = tuple(sorted(left))

    def lands_at(self, year: int) -> frozenset[str]:
        """More than one when it is not known in which of them they were."""
        before = next((h for y, h in reversed(self._dated) if y <= year), None)
        after = next((h for y, h in self._dated if y >= year), None)
        if moved := next((y for y in reversed(self._left) if y <= year), None):
            if before is None or before.year is None or before.year < moved:
                before = None
                if after is None:
                    return frozenset({_ABROAD})
        elif after is not None and before is not None and any(year < y <= (after.year or y) for y in self._left):
            after = None
        known = frozenset(h.land for h in (before, after) if h is not None and h.land is not None)
        return known or frozenset(h.land for h in self._undated if h.land is not None) or frozenset({_CZECH})

    def areas_at(self, year: int) -> frozenset[str]:
        """Of the places next to the year on both sides, and of those without a date."""
        before = next((areas for y, areas in reversed(self._places) if y <= year), frozenset[str]())
        after = next((areas for y, areas in self._places if y >= year), frozenset[str]())
        return before.union(after, *(h.areas for h in self._undated))

    def lived_through(self, event: HistoricEvent, first: int, last: int | None = None) -> bool:
        """Whether in some of the years the event was where they lived, or may have lived."""
        return any(
            event.concerns(self.areas_at(year), land)
            for year in range(first, (last or first) + 1)
            for land in self.lands_at(year)
        )


def homes_of(store: Store, facts: Iterable[AnyFact], weddings: Iterable[CoupleEvent]) -> Homes:
    """From the facts of a person and the events of their couples."""
    kept = [f for f in facts if f.certainty is not Certainty.DISPROVED and not f.negated]
    left = [year for f in kept if f.kind in _MOVES and (year := _year(_date(f))) is not None]
    return Homes(_homes(store, kept, weddings), left)


def _homes(store: Store, facts: Iterable[AnyFact], weddings: Iterable[CoupleEvent]) -> Iterator[Home]:
    for f in facts:
        if isinstance(f, EventFact | AttributeFact) and f.kind not in (*_NOT_A_HOME, *_MOVES) and f.value.place:
            yield from _home(store, _year(_date(f)), f.value.place.place)
    for e in weddings:
        if e.certainty is not Certainty.DISPROVED and e.place is not None:
            yield from _home(store, _year(e.date), e.place.place)


def _home(store: Store, year: int | None, place: PlaceId | None) -> Iterator[Home]:
    if place is not None:
        yield Home(year, land_of(store, place), areas_of(store, place))


def _date(fact: AnyFact) -> GenDate | None:
    if isinstance(fact, EventFact):
        return fact.value.date
    if isinstance(fact, AttributeFact):
        return fact.value.date or (fact.value.period.start if fact.value.period else None)
    return None


def _year(date: GenDate | None) -> int | None:
    return date.start.year if date is not None and date.start is not None else None
