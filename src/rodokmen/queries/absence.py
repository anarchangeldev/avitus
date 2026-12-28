"""What it proves that an event of a person was not found: which years of which books somebody really read for it.

One searches a village and finds nothing. That says something only for the years read entry by entry; an index may
leave people out, a glance proves nothing, and the event may be in another parish or under another spelling.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from enum import StrEnum
from itertools import chain
from typing import Final

from rodokmen.geo import distance_km
from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.conclusions import AttributeFact, EventFact, ParentChild
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import Certainty, FactKind, RecordKind, Thoroughness
from rodokmen.model.ids import PersonId, PlaceId, SearchId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Coverage, Search
from rodokmen.model.sources import Persona, Source
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.book_map import year_ranges
from rodokmen.queries.coverage import Sought, sought
from rodokmen.queries.gaps import EVENT_TEXT, RECORD_KIND, Gap, Missing, gaps_of, surnames_of
from rodokmen.queries.idea_data import IdeaData
from rodokmen.queries.next_step import KnownBooks
from rodokmen.queries.views import PersonRef, person_ref
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import each
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_EVENTS: Final = (RecordKind.BIRTH, RecordKind.MARRIAGE, RecordKind.DEATH)
_LAST_THINGS: Final = (FactKind.DEATH, FactKind.BURIAL, FactKind.MEMORIAL)
_NEAR_KM: Final = 10
_NEIGHBOURS: Final = 5


class Look(StrEnum):
    """How well the years of a village were searched, the best first."""

    READ = "read"  # entry by entry
    INDEX = "index"
    GLANCED = "glanced"
    UNSAID = "unsaid"  # the search does not say for whom, or for which events
    UNREAD = "unread"
    NO_BOOK = "no_book"


_LOOKS: Final = tuple(Look)
_OF_THOROUGHNESS: Final = {
    Thoroughness.WITH_EVIDENCE: Look.READ,
    Thoroughness.INDEX_ONLY: Look.INDEX,
    Thoroughness.ORIENTATION: Look.GLANCED,
}
_LOOK_TEXT: Final = {
    Look.READ: "přečteno s doklady, není tam",
    Look.INDEX: "není v rejstříku, zápisy samotné nikdo nečetl",
    Look.GLANCED: "prohlédnuto jen orientačně, nic nedokazuje",
    Look.UNSAID: "hledání neříká, koho nebo jaké zápisy hledalo, nepočítá se",
    Look.UNREAD: "nečteno",
    Look.NO_BOOK: "v databázi není kniha",
}


class LookedYears(Frozen):
    look: Look
    years: tuple[YearRange, ...]
    searches: tuple[SearchId, ...]
    books: tuple[SourceId, ...]

    def as_text(self) -> str:
        ids = ", ".join((*self.searches, *self.books))
        return f"{_spans(self.years)}: {_LOOK_TEXT[self.look]}{f' ({ids})' if ids else ''}"


class ReadFor(Frozen):
    """Unread years somebody did read entry by entry, only without saying which surname: it may have been this family
    in another spelling, so they are not counted, but nobody should open the book again before looking there."""

    search: SearchId
    years: tuple[YearRange, ...]
    searched_for: str

    def as_text(self) -> str:
        return f"{_spans(self.years)} už někdo četl, hledal: {self.searched_for} ({self.search})"


class Verdict(StrEnum):
    PROVEN = "proven"
    BY_INDEX = "by_index"
    PARTLY = "partly"
    NOTHING = "nothing"


_VERDICT_TEXT: Final = {
    Verdict.PROVEN: "není tam, všechny ty roky jsou přečtené s doklady",
    Verdict.BY_INDEX: "spíš tam není, část let ale stojí jen na rejstříku",
    Verdict.PARTLY: "nerozhodnuto, prošla se jen část let",
    Verdict.NOTHING: "nic to nedokazuje",
}


class Village(Frozen):
    place: PlaceId
    name: str
    verdict: Verdict
    looked: tuple[LookedYears, ...]
    read_for: tuple[ReadFor, ...] = ()

    def as_text(self) -> str:
        if self.without_book:
            return f"  {self.name}: kniha z těch let v databázi není"
        head = f"{self.name}: {_VERDICT_TEXT[self.verdict]}"
        lines = [*self.looked, *self.read_for]
        return "\n".join([f"  {head}", *(f"  - {x.as_text()}" for x in lines)])

    @property
    def without_book(self) -> bool:
        return {x.look for x in self.looked} == {Look.NO_BOOK}


class Neighbour(Frozen):
    place: PlaceId
    name: str
    km: int
    books: tuple[SourceId, ...]  # of the years, nobody read them all; none = the database has no book


class Absent(Frozen):
    event: Missing
    partner: PersonRef | None
    first: int | None
    last: int | None
    villages: tuple[Village, ...]
    neighbours: tuple[Neighbour, ...]

    def as_text(self) -> str:
        years = f"{self.first or '?'}–{self.last or '?'}" if self.first != self.last else str(self.first)
        who = f" s {self.partner.name} ({self.partner.id})" if self.partner else ""
        lines = [f"{EVENT_TEXT[self.event].capitalize()}{who} {years}:"]
        if self.first is None or self.last is None:
            return "\n".join([*lines, "  roky nejde ohraničit, nenalezení proto nic nedokazuje"])
        lines += [v.as_text() for v in self.villages if not v.without_book]
        if missing := [v.name for v in self.villages if v.without_book]:
            lines.append(f"  kniha z těch let v databázi není: {', '.join(missing)}")
        if not self.villages:
            lines.append("  neznáme obec, kde hledat")
        if known := [n for n in self.neighbours if n.books]:
            near = ", ".join(f"{n.name} {n.km} km ({', '.join(n.books)})" for n in known)
            lines.append(f"  v okolí zbývá přečíst: {near}")
        if unknown := [f"{n.name} {n.km} km" for n in self.neighbours if not n.books]:
            lines.append(f"  v okolí obce bez knihy v databázi: {', '.join(unknown)}")
        return "\n".join(lines)


class AbsenceOutput(Output):
    person: PersonRef
    events: tuple[Absent, ...]
    spellings: tuple[str, ...]  # of the family in the records, which no search about it names

    def as_text(self) -> str:
        lines = [f"Co se u osoby {self.person.name} ({self.person.id}) nenašlo a co to dokazuje"]
        for event in self.events:
            lines += ["", event.as_text()]
        if not self.events:
            lines.append("Narození, sňatky i úmrtí jsou doložené.")
        if self.spellings:
            lines += ["", f"Příjmení je v zápisech i takhle, hledání to nejmenují: {', '.join(self.spellings)}"]
        return "\n".join(lines)


class Looks:
    """The searches of the project asked what they say about one family."""

    def __init__(self, store: Store, books: KnownBooks) -> None:
        self._store = store
        self._books = books
        self._of: dict[SourceId, list[tuple[Search, Coverage]]] = defaultdict(list)
        for search in each(store, EntityKind.SEARCH, Search):
            for coverage in search.coverage:
                self._of[coverage.source].append((search, coverage))
        self._sought: dict[str, Sought] = {}

    def village(
        self,
        place: PlaceId,
        kind: RecordKind,
        years: YearRange,
        surnames: Sequence[str],
        persons: Iterable[PersonId],
    ) -> Village:
        """What the searches themselves say they read: every year by the best look at any book of it. What a better
        look covers, a worse one does not repeat."""
        best: dict[int, tuple[Look, set[SearchId], set[SourceId]]] = {
            y: (Look.NO_BOOK, set(), set()) for y in range(years.start, years.end + 1)
        }
        people = frozenset(persons)
        unnamed: dict[tuple[SearchId, str], set[int]] = defaultdict(set)

        def add(year: int, look: Look, search: SearchId | None, source: SourceId) -> None:
            if year not in best or _LOOKS.index(look) > _LOOKS.index(best[year][0]):
                return
            if look is not best[year][0]:
                best[year] = (look, set(), set())
            if search is None:
                best[year][2].add(source)
            else:
                best[year][1].add(search)

        for source, held in self._books.of(place, kind):
            inside = range(max(held.start, years.start), min(held.end, years.end) + 1)
            for year in inside:
                add(year, Look.UNREAD, None, source.id)
            for search, coverage in self._of.get(source.id, ()):
                if coverage.years is None:
                    continue
                read = [y for y in inside if coverage.years.start <= y <= coverage.years.end]
                look = self._look(search, coverage, source, kind, surnames, people)
                if look is not None:
                    for year in read:
                        add(year, look, search.id, source.id)
                elif coverage.searched_for and _names_nobody(coverage, kind):
                    unnamed[search.id, coverage.searched_for].update(read)
        looked = tuple(
            LookedYears(
                look=look,
                years=year_ranges(y for y, b in best.items() if b[0] is look),
                searches=tuple(sorted({s for b in best.values() if b[0] is look for s in b[1]}, key=id_key)),
                books=tuple(sorted({s for b in best.values() if b[0] is look for s in b[2]}, key=id_key)),
            )
            for look in _LOOKS
            if any(b[0] is look for b in best.values())
        )
        name = self._store.get_as(Place, place).current_name
        unread = {y for y, b in best.items() if b[0] is Look.UNREAD}
        read_for = tuple(
            ReadFor(search=search, years=year_ranges(years & unread), searched_for=said)
            for (search, said), years in unnamed.items()
            if years & unread
        )
        verdict = _verdict({b[0] for b in best.values()})
        return Village(place=place, name=name, verdict=verdict, looked=looked, read_for=read_for)

    def _look(
        self,
        search: Search,
        coverage: Coverage,
        source: Source,
        kind: RecordKind,
        surnames: Sequence[str],
        persons: frozenset[PersonId],
    ) -> Look | None:
        """None when it was for another family or for other events."""
        target = coverage.target
        kinds = target.record_kinds if target is not None else ()
        if kinds and kind not in kinds:
            return None
        named = target.surnames if target is not None else ()
        if named:
            if not self._names(named, surnames):
                return None
        elif not persons.intersection(search.persons) and not self._names(_words(search), surnames):
            return None if coverage.searched_for else Look.UNSAID
        if target is None and len([k for k in _EVENTS if k in source.contains]) > 1:
            return Look.UNSAID
        return _OF_THOROUGHNESS[coverage.thoroughness]

    def _names(self, words: Iterable[str], surnames: Sequence[str]) -> bool:
        listed = tuple(words)
        for surname in surnames:
            if surname not in self._sought:
                self._sought[surname] = sought(self._store, surname)
            if self._sought[surname].found_in(listed):
                return True
        return False

    def spellings(self, surnames: Sequence[str]) -> tuple[str, ...]:
        """How the records write the family, without the forms the searches name."""
        searches = {s.id: s for pairs in self._of.values() for s, _ in pairs}.values()
        tried = {normalize(w) for s in searches for w in chain(_words(s), _targets(s))}
        written = {
            n.surname
            for p in each(self._store, EntityKind.PERSONA, Persona)
            for n in p.names
            if n.surname and self._names((n.surname,), surnames)
        }
        return tuple(sorted(w for w in written if normalize(w) not in tried))


def absence(store: Store, project: Project, person: PersonId) -> AbsenceOutput:
    """The events of the person nobody documented yet, in every village their family is known from."""
    ref = person_ref(store, person)
    data, books = IdeaData(store, project), KnownBooks(store)
    looks = Looks(store, books)
    towns = _towns(data, books, person)
    names = surnames_of(data, person)
    events = tuple(_absent(store, data, books, looks, gap, towns) for gap in gaps_of(data, books, person, 0))
    return AbsenceOutput(person=ref, events=events, spellings=looks.spellings(names))


def _absent(
    store: Store, data: IdeaData, books: KnownBooks, looks: Looks, gap: Gap, towns: Sequence[PlaceId]
) -> Absent:
    villages: tuple[Village, ...] = ()
    neighbours: tuple[Neighbour, ...] = ()
    if gap.first is not None and gap.last is not None and gap.first <= gap.last:
        people = [gap.person.id, *([gap.partner.id] if gap.partner else [])]
        surnames = list(dict.fromkeys(n for p in people for n in surnames_of(data, p)))
        years, kind = YearRange(start=gap.first, end=gap.last), RECORD_KIND[gap.event]
        villages = tuple(looks.village(t, kind, years, surnames, people) for t in towns)
        near = [(p, km, looks.village(p.id, kind, years, surnames, people)) for p, km in _around(store, books, towns)]
        neighbours = tuple(
            Neighbour(place=p.id, name=p.current_name, km=km, books=tuple(dict.fromkeys(_unread(v))))
            for p, km, v in near
            if v.verdict not in (Verdict.PROVEN, Verdict.BY_INDEX)
        )
        neighbours = tuple(sorted(neighbours, key=lambda n: not n.books))[:_NEIGHBOURS]
    return Absent(
        event=gap.event,
        partner=gap.partner,
        first=gap.first,
        last=gap.last,
        villages=villages,
        neighbours=neighbours,
    )


def _unread(village: Village) -> Iterable[SourceId]:
    return (b for x in village.looked if x.look is Look.UNREAD for b in x.books)


def _towns(data: IdeaData, books: KnownBooks, person: PersonId) -> tuple[PlaceId, ...]:
    """Of the person first, then of the children and all possible parents; where a relative died says little."""
    relations = each(data.store, EntityKind.PARENT_CHILD, ParentChild)
    links = [x for x in relations if x.certainty is not Certainty.DISPROVED]
    children = [x.child for x in links if x.parent == person]
    family = [person, *children, *(x.parent for x in links if x.child == person)]
    refs = [
        f.value.place
        for p in family
        for f in data.facts.get(p, ())
        if isinstance(f, EventFact | AttributeFact)
        and f.value.place is not None
        and (p == person or f.kind not in _LAST_THINGS)
    ]
    return tuple(dict.fromkeys(r.place for r in refs if r.place is not None and not books.is_wide(r.place)))


def _around(store: Store, books: KnownBooks, towns: Sequence[PlaceId]) -> list[tuple[Place, int]]:
    """Other villages of the database close to the towns, the nearest first."""
    places = {p.id: p for p in each(store, EntityKind.PLACE, Place)}
    centres = [c for t in towns if t in places and (c := places[t].coords) is not None]
    found: list[tuple[float, Place]] = []
    for place in places.values():
        if place.id in towns or place.coords is None or books.is_wide(place.id) or not centres:
            continue
        if (km := min(distance_km(place.coords, c) for c in centres)) <= _NEAR_KM:
            found.append((km, place))
    return [(place, round(km)) for km, place in sorted(found, key=lambda x: (x[0], id_key(x[1].id)))]


def _names_nobody(coverage: Coverage, kind: RecordKind) -> bool:
    """Read entry by entry for the events, but the surnames looked for are not given as such."""
    target = coverage.target
    if coverage.thoroughness is not Thoroughness.WITH_EVIDENCE or (target is not None and target.surnames):
        return False
    return target is None or not target.record_kinds or kind in target.record_kinds


def _spans(years: Iterable[YearRange]) -> str:
    return ", ".join(str(r.start) if r.start == r.end else f"{r.start}–{r.end}" for r in years)


def _verdict(looks: set[Look]) -> Verdict:
    if looks == {Look.READ}:
        return Verdict.PROVEN
    if looks <= {Look.READ, Look.INDEX}:
        return Verdict.BY_INDEX
    return Verdict.PARTLY if looks & {Look.READ, Look.INDEX} else Verdict.NOTHING


def _words(search: Search) -> tuple[str, ...]:
    """Words with a capital of what the search says it looked for."""
    texts = (search.goal, search.scope, *(c.searched_for for c in search.coverage))
    return tuple(w for t in texts if t for w in _split(t) if w[:1].isupper())


def _split(text: str) -> list[str]:
    return "".join(c if c.isalpha() else " " for c in text).split()


def _targets(search: Search) -> Iterable[str]:
    return (s for c in search.coverage if c.target is not None for s in c.target.surnames)
