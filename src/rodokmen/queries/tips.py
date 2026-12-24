"""What may still be found of a person by who they were: a soldier has a muster sheet, a farmer a land register.

The tips are data (`tips.toml`, read by `sources.py`). They stand on recorded facts, the years of the life and the
country; what a lead, a search or a request of the person already deals with is not offered again. A book of a whole
town is one tip for all its people: who looks into it once has looked for everybody.
"""

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from functools import cached_property
from typing import Final
from urllib.parse import urlsplit

from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.conclusions import AttributeFact, EventFact, Person
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import Certainty, FactKind, IdentificationState, PlaceKind, Restriction
from rodokmen.model.ids import AnyId, PersonaId, PersonId, PlaceId, RecordId, parse_id
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import ArchiveRequest, Lead, Search
from rodokmen.model.sources import Persona, Record
from rodokmen.project import Project
from rodokmen.queries.facts import AnyFact
from rodokmen.queries.lineage import numbered_ancestors
from rodokmen.queries.views import PersonRef, person_ref
from rodokmen.rules.privacy import is_private_in, limits_of
from rodokmen.rules.warnings.base import each, find, find_fact
from rodokmen.sources import DISTRICT_ARCHIVE, OWN_ARCHIVE, REGISTERS, Role, SourceSite, Tip, Years, load_signpost
from rodokmen.storage.store import Store

SHOWN: Final = 3
_SAYS_WHO: Final = (FactKind.OCCUPATION, FactKind.SOCIAL_STATUS, FactKind.RANK, FactKind.TITLE, FactKind.PROPERTY)
_SOLDIER: Final = "voják"  # `military_service` makes one whatever its text says, and tells nothing of other roles
_GROWN_UP, _LONG_LIFE = 15, 70
_HOME: Final = "Česko"  # where a person of no known country is looked for
_WITHIN: Final = (PlaceKind.BUILDING, PlaceKind.STREET, PlaceKind.TOWN_PART)  # the books are those of the town around


class TipSite(Frozen):
    name: str
    url: str | None  # None = the archive of the region, not known which
    access: str


class TownRef(Frozen):
    id: PlaceId
    name: str


class TipLine(Frozen):
    id: str
    find: str
    who: str  # the role
    because: str  # `tv-…`, or the `vy-…` the role stands in
    sites: tuple[TipSite, ...]
    book: str | None = None  # of the whole town
    town: TownRef | None = None  # whose book it is; None = no book, or the town is not known

    def as_text(self) -> str:
        where = ", ".join(s.name for s in self.sites)
        town = f", {self.town.name}" if self.town else ""
        return f"{self.id}: {self.find}{town} ({self.who} podle {self.because}) → {where}"

    def same_book(self, other: "TipLine") -> bool:
        return self.town is not None and (self.book, self.town) == (other.book, other.town)


class PersonTip(Frozen):
    person: PersonRef
    tip: TipLine
    others: tuple[PersonRef, ...] = ()  # ancestors the same book of the town may tell of


def tips_of(store: Store, project: Project, person: PersonId) -> list[TipLine]:
    """The best tip of each role first; nobody who may be living has any."""
    return [line for line, _ in _tips(store, project, person, _Books(store))]


def tips_on_line(store: Store, project: Project, root: PersonId) -> list[PersonTip]:
    """One tip, the best, of every ancestor who has any: by the order of the roles, then from the nearest.

    A role somebody already looks into is left to the card of the person, so that a finished tip does not bring the
    next one of the same role. A book of a town is told once, with all the ancestors it may tell of."""
    order = [role.who for role in load_signpost().roles]
    books = _Books(store)
    all_tips = {who: _tips(store, project, who, books) for who, _ in numbered_ancestors(store, root)}
    best = [(who, line) for who, tips in all_tips.items() if (line := next((t for t, new in tips if new), None))]
    found: list[PersonTip] = []
    for who, line in sorted(best, key=lambda x: order.index(x[1].who)):
        if not any(line.same_book(f.tip) for f in found):
            others = (o for o, tips in all_tips.items() if o != who and any(line.same_book(t) for t, _ in tips))
            found.append(
                PersonTip(person=person_ref(store, who), tip=line, others=tuple(person_ref(store, o) for o in others))
            )
    return found


def people_of_book(store: Store, project: Project, root: PersonId, tip: TipLine) -> list[PersonId]:
    """The ancestors the book of the town may tell of."""
    books = _Books(store)
    line = (who for who, _ in numbered_ancestors(store, root))
    return [who for who in line if any(tip.same_book(t) for t, _ in _tips(store, project, who, books))]


def _tips(store: Store, project: Project, person: PersonId, books: "_Books") -> list[tuple[TipLine, bool]]:
    """Each with whether its role is new: nobody looked into any of its tips yet."""
    who = store.get_as(Person, person)
    if is_private_in(store, who, limits_of(project.config)):
        return []
    known = _Known(store, person)
    found: list[tuple[int, TipLine, bool]] = []
    for role, because in known.roles():
        town = known.town(because)
        timely = [t for t in role.tips if known.in_time(t)]
        left = [t for t in timely if not known.looked_for(t) and not (town and t.book and town in books.done(t))]
        for rank, tip in enumerate(left):
            if sites := known.sites(tip, town):
                line = TipLine(
                    id=tip.id,
                    find=tip.find,
                    who=role.who,
                    because=because,
                    sites=sites,
                    book=tip.book,
                    town=town if tip.book else None,
                )
                found.append((rank, line, len(left) == len(timely)))
    return [(line, new) for _, line, new in sorted(found, key=lambda x: x[0])]


class _Books:
    """In which towns somebody already looks into a book: what is found out of it once holds for all the people."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._done: dict[str, frozenset[TownRef]] = {}

    def done(self, tip: Tip) -> frozenset[TownRef]:
        if tip.seen not in self._done:
            self._done[tip.seen] = frozenset(
                town for text, ids in self._research if re.search(tip.seen, text) for town in self._towns(ids)
            )
        return self._done[tip.seen]

    @cached_property
    def _research(self) -> list[tuple[str, tuple[AnyId, ...]]]:
        """The texts of each lead, search and request, and what it is about."""
        return [
            *((_text(e), e.about) for e in each(self._store, EntityKind.LEAD, Lead)),
            *((_text(e), e.persons) for e in each(self._store, EntityKind.SEARCH, Search)),
            *((_text(e), e.related) for e in each(self._store, EntityKind.ARCHIVE_REQUEST, ArchiveRequest)),
        ]

    def _towns(self, ids: Sequence[AnyId]) -> Iterator[TownRef]:
        """The towns it names, else those of its people."""
        named = [town for id in ids if isinstance(id, PlaceId) and (town := _town(self._store, id))]
        if named:
            yield from named
            return
        for id in ids:
            if isinstance(id, PersonId):
                known = _Known(self._store, id)
                yield from (town for _, because in known.roles() if (town := known.town(because)))


class _Known:
    """What the database says about one person, read only as far as it is asked."""

    def __init__(self, store: Store, person: PersonId) -> None:
        self._store, self._person = store, person
        self._facts = [f for f in self._read_facts() if not f.negated and f.certainty is not Certainty.DISPROVED]

    def roles(self) -> list[tuple[Role, str]]:
        """Each with what it stands on: a fact, else how an entry calls them."""
        found: list[tuple[Role, str]] = []
        texts = [(f.id, f.kind, f.value.text or "") for f in self._facts if isinstance(f, AttributeFact)]
        for role in load_signpost().roles:
            words = re.compile(rf"\b(?:{role.words})")
            facts = (
                str(id)
                for id, kind, text in texts
                if (kind is FactKind.MILITARY_SERVICE and role.who == _SOLDIER)
                or (kind in _SAYS_WHO and words.search(text.casefold()))
            )
            called = (str(p.id) for p in self._personas if words.search(_common_words(p.names[0].original)))
            if because := next(facts, None) or next(called, None):
                found.append((role, because))
        return found

    def in_time(self, tip: Tip) -> bool:
        spans = ((tip.years, self._grown_up), (tip.born, self._born), (tip.died, self._died))
        return all(wanted is None or _overlap(wanted, known) for wanted, known in spans)

    def looked_for(self, tip: Tip) -> bool:
        return re.search(tip.seen, self._research) is not None

    def town(self, because: str) -> TownRef | None:
        """Where they did it, else where most is known of them; where they were born only when nothing else is known."""
        places = [
            (f, f.value.place.place)
            for f in self._facts
            if isinstance(f, EventFact | AttributeFact) and f.value.place and f.value.place.place
        ]
        there = [p for f, p in places if f.id == because]
        later = [p for f, p in places if f.kind not in (FactKind.BIRTH, FactKind.BAPTISM)]
        towns = [t for p in there or later or [p for _, p in places] if (t := _town(self._store, p))]
        return Counter(towns).most_common(1)[0][0] if towns else None

    def sites(self, tip: Tip, town: TownRef | None) -> tuple[TipSite, ...]:
        by_id = {s.id: s for s in load_signpost().sources}
        found: list[TipSite] = []
        for id in tip.sources:
            if id == OWN_ARCHIVE:
                found += self._archives
            elif id == DISTRICT_ARCHIVE:
                if _HOME in self._lands:
                    found.append(TipSite(name="státní okresní archiv", url=None, access="badatelna"))
            elif self._has(by_id[id], town):
                found.append(_site(by_id[id]))
        return tuple(dict.fromkeys(found))

    def _has(self, site: SourceSite, town: TownRef | None) -> bool:
        in_land = not site.lands or bool(self._lands & set(site.lands))
        return in_land and (not site.towns or (town is not None and town.name in site.towns))

    def _read_facts(self) -> Iterable[AnyFact]:
        for (id,) in self._store.conn.execute("select id from fact where person = ? order by id", (self._person,)):
            fact = find_fact(self._store, str(id))
            if fact and fact.restriction not in (Restriction.CONFIDENTIAL, Restriction.PRIVACY):
                yield fact

    @cached_property
    def _personas(self) -> list[Persona]:
        rows = self._store.conn.execute(
            "select persona from identification where person = ? and state = ? order by persona",
            (self._person, IdentificationState.ACCEPTED),
        )
        return [p for (id,) in rows if (p := find(self._store, Persona, PersonaId(str(id))))]

    @cached_property
    def _archives(self) -> tuple[TipSite, ...]:
        """Where the entries of the person are from; it keeps the other books of the region too."""
        records = [r for p in self._personas if (r := find(self._store, Record, RecordId(p.record)))]
        hosts = {_host(r.url) for r in records if r.url}
        registers = (s for s in load_signpost().sources if s.topic == REGISTERS)
        found = tuple(_site(s) for s in registers if _host(s.url) in hosts)
        return found or (TipSite(name="archiv oblasti", url=None, access="prohlížeč"),)

    @cached_property
    def _lands(self) -> set[str]:
        """The countries of today their places lie in."""
        places = [f.value.place for f in self._facts if isinstance(f, EventFact | AttributeFact) and f.value.place]
        found = {land for p in places if p.place is not None and (land := _land(self._store, p.place))}
        return found or {_HOME}

    @cached_property
    def _born(self) -> Years | None:
        return _span(self._dates(FactKind.BIRTH, FactKind.BAPTISM))

    @cached_property
    def _died(self) -> Years | None:
        return _span(self._dates(FactKind.DEATH, FactKind.BURIAL))

    @cached_property
    def _grown_up(self) -> Years | None:
        """From the birth and the death; an end nobody knows is closed by the other dates of the person."""
        known = _span(self._dates(*FactKind))
        if known is None:
            return None
        first = self._born[0] + _GROWN_UP if self._born else known[0]
        last = self._died[1] if self._died else max(known[1], self._born[0] + _LONG_LIFE if self._born else 0)
        return (first, last) if first <= last else None

    def _dates(self, *kinds: FactKind) -> list[GenDate]:
        found: list[GenDate | None] = []
        for fact in self._facts:
            if fact.kind not in kinds:
                continue
            if isinstance(fact, EventFact | AttributeFact):
                found.append(fact.value.date)
            if isinstance(fact, AttributeFact) and fact.value.period:
                found += [fact.value.period.start, fact.value.period.end]
        return [d for d in found if d]

    @cached_property
    def _research(self) -> str:
        """All the texts of the leads, searches and requests that name the person."""
        rows = self._store.conn.execute(
            """select distinct r.src from ref r join entity e on e.id = r.src
               where r.dst = ? and e.kind in (?, ?, ?)""",
            (self._person, EntityKind.LEAD, EntityKind.SEARCH, EntityKind.ARCHIVE_REQUEST),
        )
        found = (self._store.get(parse_id(str(id))) for (id,) in rows)
        return "\n".join(_text(e) for e in found if isinstance(e, Lead | Search | ArchiveRequest))


def _text(entity: Lead | Search | ArchiveRequest) -> str:
    return entity.model_dump_json(exclude={"attribution"}).casefold()


def _common_words(original: str) -> str:
    """Without the words with a capital: Sedlák or Mistr is a surname there."""
    return " ".join(w for w in original.split() if w[:1].islower())


def _site(site: SourceSite) -> TipSite:
    return TipSite(name=site.name, url=site.url, access=site.access)


def _host(url: str) -> str:
    return (urlsplit(str(url)).hostname or "").removeprefix("www.").removeprefix("data.")


def _town(store: Store, id: PlaceId, below: frozenset[PlaceId] = frozenset()) -> TownRef | None:
    """The town a house or a quarter lies in, else the place itself."""
    place = find(store, Place, id)
    if place is None or id in below:
        return None
    if place.kind in _WITHIN:
        around = (town for p in place.parents if (town := _town(store, p.place, below | {id})))
        if town := next(around, None):
            return town
    return TownRef(id=id, name=place.current_name)


def _land(store: Store, id: PlaceId, below: frozenset[PlaceId] = frozenset()) -> str | None:
    place = find(store, Place, id)
    if place is None or id in below:
        return None
    if place.kind is PlaceKind.COUNTRY:
        return place.current_name
    if place.coords and place.coords.label:  # „Lhota, okres Kolín, Česko“
        return place.coords.label.rsplit(", ", 1)[-1]
    return next((land for p in place.parents if (land := _land(store, p.place, below | {id}))), None)


def _overlap(wanted: Years, known: Years | None) -> bool:
    return known is not None and known[0] <= wanted[1] and wanted[0] <= known[1]


def _span(dates: Sequence[GenDate]) -> Years | None:
    bounds = [b for d in dates if (b := d.bounds())]
    years = [day.year for b in bounds for day in (b.earliest, b.latest) if day]
    return (min(years), max(years)) if years else None
