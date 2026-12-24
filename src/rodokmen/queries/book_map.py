"""Which years of a village the known books hold, and which of them somebody has read.

It speaks only of the books in the database: a year without a book there may still have one in an archive.
"""

from collections import defaultdict
from collections.abc import Container, Iterable
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.dates import Period, YearRange
from rodokmen.model.enums import RecordKind, SourceKind, Thoroughness
from rodokmen.model.ids import PlaceId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Source
from rodokmen.output import Output
from rodokmen.queries.coverage import Searched
from rodokmen.queries.views import Clipped, clip
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import each
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_NEAR: Final = 5  # how many places a mistyped one is offered
_BOOKS: Final = (SourceKind.PARISH_REGISTER, SourceKind.PARISH_REGISTER_DUPLICATE)
_EVENTS: Final = (RecordKind.BIRTH, RecordKind.MARRIAGE, RecordKind.DEATH)

type Books = dict[tuple[PlaceId, RecordKind], list[tuple[Source, YearRange]]]


class MappedBook(Frozen):
    source: SourceId
    title: str
    years: YearRange
    index: bool
    duplicate: bool
    shelfmark: str | None
    url: str | None
    also: tuple[str, ...]  # the other places of the book: a parish kept one for its villages

    def as_text(self) -> str:
        what = " (rejstřík)" if self.index else " (druhopis)" if self.duplicate else ""
        name = self.title if self.shelfmark is None else f"sign. {self.shelfmark}"
        also = f"; také {', '.join(self.also)}" if self.also else ""
        return f"{self.source} {_span(self.years.start, self.years.end)}{what}: {name}{also}"


class BookMap(Frozen):
    place: PlaceId
    name: str
    kind: RecordKind
    books: tuple[MappedBook, ...]  # by the first year
    no_book: tuple[YearRange, ...]  # between the first and the last year of the books; an index is not a book
    duplicate_only: tuple[YearRange, ...]  # no original, which may say more than its copy
    read: tuple[YearRange, ...]
    glanced: tuple[YearRange, ...]  # only looked over, or nobody wrote down which family was looked for
    unread: tuple[YearRange, ...]

    def as_text(self) -> str:
        first, last = min(b.years.start for b in self.books), max(b.years.end for b in self.books)
        lines = [f"{self.name}, {label(self.kind)} {_span(first, last)}"]
        lines += [f"  {b.as_text()}" for b in self.books]
        for title, ranges in (
            ("bez knihy v databázi", self.no_book),
            ("jen druhopis", self.duplicate_only),
            ("přečteno", self.read),
            ("jen zběžně nebo bez jména rodu", self.glanced),
            ("nečteno", self.unread),
        ):
            if ranges:
                lines.append(f"  {title}: {', '.join(_span(r.start, r.end) for r in ranges)}")
        return "\n".join(lines)


class BookMapOutput(Output):
    maps: Clipped[BookMap]
    unclear: tuple[SourceId, ...]  # books that do not say their years or what they contain
    surname: str | None = None  # whose searches count as reading; None = anybody's

    def as_text(self) -> str:
        blocks = [m.as_text() for m in self.maps.items]
        if self.maps.more:
            blocks.append(f"… a další: {self.maps.more} (--detail)")
        if self.surname is None and any(m.read for m in self.maps.items):
            blocks.append("Přečteno znamená aspoň pro jeden rod. Pro určitý rod: --surname PŘÍJMENÍ")
        if missing := sorted({m.name for m in self.maps.items if m.no_book}):
            blocks.append(f"Chybějící svazky najde rodokmen archive search PORTÁL OBEC ({', '.join(missing)})")
        if self.unclear:
            ids = ", ".join(self.unclear)
            blocks.append(f"Chybí roky (covers) nebo obsah (contains), v mapě proto nejsou: {ids}")
        return "\n\n".join(blocks) or "Pro tuhle obec není v databázi žádná matrika ani rejstřík."


def book_map(store: Store, place: str | None, limit: int | None, *, surname: str | None = None) -> BookMapOutput:
    """The maps of one place (its ID or name), or of all, each event apart. With `surname` only a search for that
    family counts as reading."""
    places = {p.id: p.current_name for p in each(store, EntityKind.PLACE, Place)}
    wanted = set(places) if place is None else places_named(store, place)
    found, unclear = known_books(store, wanted)
    order = sorted(found, key=lambda k: (normalize(places[k[0]]), id_key(k[0]), _EVENTS.index(k[1])))
    searched = Searched(store)
    maps = [_map(searched, p, places, kind, found[p, kind], surname) for p, kind in order]
    return BookMapOutput(maps=clip(maps, limit), unclear=tuple(sorted(unclear, key=id_key)), surname=surname)


def known_books(store: Store, wanted: Container[PlaceId]) -> tuple[Books, set[SourceId]]:
    """The books and indexes of the places by event, and those that do not say their years or what they contain."""
    found: Books = defaultdict(list)
    unclear: set[SourceId] = set()
    for source in each(store, EntityKind.SOURCE, Source):
        here = [p for p in source.places if p in wanted]
        if not here or source.kind not in (*_BOOKS, SourceKind.INDEX):
            continue
        for p in here:
            events = [kind for kind in _EVENTS if kind in source.contains]
            if not events:
                unclear.add(source.id)
            for kind in events:
                for period in _periods(source, p, kind):
                    if (years := _years(period)) is None:
                        unclear.add(source.id)
                    else:
                        found[p, kind].append((source, years))
    return found, unclear


def seen_years(
    searched: Searched, source: SourceId, years: YearRange, surname: str | None, kind: RecordKind
) -> tuple[set[int], set[int]]:
    """Which of the years somebody read, and which were only looked over or nobody said for which family."""
    read: set[int] = set()
    glanced: set[int] = set()
    inside = set(range(years.start, years.end + 1))
    for hit in searched.covered(source, years, surname, kind):
        if hit.years is None:
            continue
        named = surname is None or (hit.target is not None and bool(hit.target.surnames))
        sure = named and hit.thoroughness is not Thoroughness.ORIENTATION
        (read if sure else glanced).update(inside & set(range(hit.years.start, hit.years.end + 1)))
    return read, glanced


def _map(
    searched: Searched,
    place: PlaceId,
    places: dict[PlaceId, str],
    kind: RecordKind,
    books: list[tuple[Source, YearRange]],
    surname: str | None,
) -> BookMap:
    held: set[int] = set()
    originals: set[int] = set()
    indexed: set[int] = set()
    read: set[int] = set()
    glanced: set[int] = set()
    for source, years in books:
        inside = set(range(years.start, years.end + 1))
        (held if source.kind in _BOOKS else indexed).update(inside)
        if source.kind is SourceKind.PARISH_REGISTER:
            originals.update(inside)
        surely, maybe = seen_years(searched, source.id, years, surname, kind)
        read |= surely
        glanced |= maybe
    known = held | indexed
    return BookMap(
        place=place,
        name=places[place],
        kind=kind,
        books=tuple(
            MappedBook(
                source=s.id,
                title=s.title,
                years=years,
                index=s.kind is SourceKind.INDEX,
                duplicate=s.kind is SourceKind.PARISH_REGISTER_DUPLICATE,
                shelfmark=s.shelfmark,
                url=s.url,
                also=tuple(sorted((places[p] for p in s.places if p != place and p in places), key=normalize)),
            )
            for s, years in sorted(books, key=lambda b: (b[1].start, b[1].end, id_key(b[0].id)))
        ),
        no_book=year_ranges(set(range(min(known), max(known) + 1)) - held),
        duplicate_only=year_ranges(held - originals),
        read=year_ranges(read),
        glanced=year_ranges(glanced - read),
        unread=year_ranges(held - read - glanced),
    )


def places_named(store: Store, text: str) -> set[PlaceId]:
    """The places of that ID or name, in any of their names."""
    places, wanted = tuple(each(store, EntityKind.PLACE, Place)), normalize(text)
    found = {p.id for p in places if p.id == text or any(normalize(n.text) == wanted for n in p.names)}
    if not found:
        near = sorted({n.text for p in places for n in p.names if wanted and wanted in normalize(n.text)})
        hint = f"Podobné: {', '.join(near[:_NEAR])}." if near else "Bez obce vypíše příkaz všechny."
        raise RodokmenError("not_found", f"Obec „{text}“ v databázi není.", hint)
    return found


def _periods(source: Source, place: PlaceId, kind: RecordKind) -> tuple[Period | None, ...]:
    """When the source has records of the kind from the place; none when it says so only of other kinds."""
    here = [x for x in source.place_periods if x.place == place]
    if not here:
        return (source.covers,)
    return tuple(x.period for x in here if kind in x.kinds) or tuple(x.period for x in here if not x.kinds)[:1]


def _years(period: Period | None) -> YearRange | None:
    if period is None or period.start is None or period.end is None:
        return None
    first, last = period.start.start, period.end.start
    return None if first is None or last is None else YearRange(start=first.year, end=last.year)


def year_ranges(years: Iterable[int]) -> tuple[YearRange, ...]:
    ranges: list[YearRange] = []
    for year in sorted(years):
        if ranges and ranges[-1].end == year - 1:
            ranges[-1] = YearRange(start=ranges[-1].start, end=year)
        else:
            ranges.append(YearRange(start=year, end=year))
    return tuple(ranges)


def _span(first: int, last: int) -> str:
    return str(first) if first == last else f"{first}–{last}"
