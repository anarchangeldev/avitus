"""How hard a missing event is to find: is there a book to open, or does one have to be found first?"""

from collections.abc import Iterable
from enum import StrEnum
from typing import Final

from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import PlaceKind, RecordKind
from rodokmen.model.ids import PlaceId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Source
from rodokmen.queries.book_map import known_books, seen_years
from rodokmen.queries.coverage import Searched
from rodokmen.rules.warnings.base import each
from rodokmen.storage.store import Store


class Step(StrEnum):
    """From the easiest."""

    OPEN_BOOK = "open_book"
    FIND_BOOK = "find_book"
    BEEN_THERE = "been_there"  # the known books of those years were read for the family
    NO_CLUE = "no_clue"  # no village to look in, or no surname to look for
    AT_OFFICE = "at_office"


STEP_TEXT: Final = {
    Step.OPEN_BOOK: "Kniha je v databázi a aspoň v části těch let v ní tenhle rod ještě nikdo nehledal:",
    Step.FIND_BOOK: "Knihu je potřeba nejdřív najít v archivu:",
    Step.BEEN_THERE: "Známé knihy z té obce a doby už někdo prošel, zkusit jinou obec nebo pramen:",
    Step.NO_CLUE: "Chybí, podle čeho hledat (obec nebo příjmení), nejdřív jiná událost té osoby:",
    Step.AT_OFFICE: "Možná ještě na matričním úřadě:",
}


_WIDE: Final = (PlaceKind.COUNTRY, PlaceKind.REGION, PlaceKind.DISTRICT)  # says little about where the book is


class NextStep(Frozen):
    step: Step
    books: tuple[SourceId, ...] = ()  # to open, the years nobody read first


class KnownBooks:
    def __init__(self, store: Store) -> None:
        places = {p.id: p for p in each(store, EntityKind.PLACE, Place)}
        self._above = {id: tuple(above.place for above in p.parents) for id, p in places.items()}
        self._wide = {id for id, p in places.items() if p.kind in _WIDE}
        self._books, _ = known_books(store, places)
        self._searched = Searched(store)
        self._seen: dict[tuple[SourceId, YearRange, str, RecordKind], set[int]] = {}

    def is_wide(self, place: PlaceId) -> bool:
        """A country, a region or a district: to share it says nothing."""
        return place in self._wide

    def step(
        self, place: PlaceId | None, kind: RecordKind, first: int | None, last: int | None, surnames: Iterable[str]
    ) -> NextStep:
        """What to do about an event of the years; an unknown end of them is taken as any year."""
        families = tuple(dict.fromkeys(surnames))
        if place is None or place in self._wide or not families:
            return NextStep(step=Step.NO_CLUE)
        inside: list[tuple[SourceId, set[int]]] = []
        read: set[int] = set()
        for source, years in self.of(place, kind):
            held = {
                y for y in range(years.start, years.end + 1) if (first or y) <= y <= (last or y)
            }  # fmt: skip
            if held:
                inside.append((source.id, held))
                read = read.union(*(self._read(source.id, years, name, kind) for name in families))
        if not inside:
            return NextStep(step=Step.FIND_BOOK)
        left = [(source, len(held - read)) for source, held in inside if held - read]
        if not left:
            return NextStep(step=Step.BEEN_THERE)
        left.sort(key=lambda x: -x[1])
        return NextStep(step=Step.OPEN_BOOK, books=tuple(dict.fromkeys(source for source, _ in left)))

    def of(self, place: PlaceId, kind: RecordKind) -> list[tuple[Source, YearRange]]:
        """Of the place, or of the nearest above it that has any: a part of a village is written in its books."""
        level, seen = [place], {place}
        while level:
            if found := [b for p in level for b in self._books.get((p, kind), ())]:
                return found
            level = [a for p in level for a in self._above.get(p, ()) if a not in self._wide and a not in seen]
            seen.update(level)
        return []

    def _read(self, source: SourceId, years: YearRange, surname: str, kind: RecordKind) -> set[int]:
        key = (source, years, surname, kind)
        if key not in self._seen:
            self._seen[key] = seen_years(self._searched, source, years, surname, kind)[0]
        return self._seen[key]
