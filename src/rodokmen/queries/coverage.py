"""Has anybody searched this part of a source already?"""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from rodokmen.model.base import Frozen
from rodokmen.model.common import Surname
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import RecordKind, SearchResult, Thoroughness
from rodokmen.model.ids import SearchId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Coverage, Search, SearchTarget
from rodokmen.model.sources import Source
from rodokmen.queries.names import registry_forms
from rodokmen.stem import stems_without_ending, surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_ORDER = (Thoroughness.WITH_EVIDENCE, Thoroughness.INDEX_ONLY, Thoroughness.ORIENTATION)


class CoverageHit(Frozen):
    search: SearchId
    years: YearRange | None
    frames: str | None
    thoroughness: Thoroughness
    result: SearchResult | None  # of the whole search; None = running
    target: SearchTarget | None


def coverages_of(searches: Iterable[Search], source: SourceId) -> Iterator[tuple[Search, Coverage]]:
    """What the searches covered of `source`, in their order; which searches to read is the caller's choice."""
    return ((search, c) for search in searches for c in search.coverage if c.source == source)


class Searched:
    """The searches of the project, read once for many questions about its sources."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._of: dict[SourceId, list[tuple[Search, Coverage]]] = defaultdict(list)
        for search in store.iter(EntityKind.SEARCH):
            if isinstance(search, Search):
                for c in search.coverage:
                    self._of[c.source].append((search, c))
        self._sought: dict[str, Sought] = {}
        self._registry: list[Surname] | None = None

    def covered(
        self, source: SourceId, years: YearRange | None, surname: str | None, kind: RecordKind | None
    ) -> tuple[CoverageHit, ...]:
        """Coverages of `source` that may answer the query, the most thorough first, then by search ID.

        What a coverage does not say (years, target) counts as a match: the caller sees the gap in the hit."""
        found = self._of.get(source)
        if not found:
            return ()
        if surname is not None and surname not in self._sought:
            if self._registry is None:
                self._registry = _surnames(self._store)
            self._sought[surname] = _sought(self._store, self._registry, surname)
        family = None if surname is None else self._sought[surname]
        hits = [
            CoverageHit(
                search=search.id,
                years=c.years,
                frames=c.frames,
                thoroughness=c.thoroughness,
                result=search.result,
                target=c.target,
            )
            for search, c in found
            if _overlap(c.years, years) and _aims_at(c.target, family, kind)
        ]
        return tuple(sorted(hits, key=lambda h: _ORDER.index(h.thoroughness)))  # stable: `iter` goes by ID


def covered(
    store: Store, source: SourceId, years: YearRange | None, surname: str | None, kind: RecordKind | None
) -> tuple[CoverageHit, ...]:
    with store.read():
        store.get_as(Source, source)  # an unknown source is an error, not "nobody searched it"
        return Searched(store).covered(source, years, surname, kind)


def _overlap(a: YearRange | None, b: YearRange | None) -> bool:
    return a is None or b is None or (a.start <= b.end and b.start <= a.end)


@dataclass(frozen=True)
class Sought:
    """A searched surname in every form it may have been written as."""

    keys: frozenset[str]  # stems (`_key`)
    feminines: frozenset[str]  # of the register, normalized
    others: frozenset[str]  # stems of the other surnames of the register

    def found_in(self, surnames: tuple[str, ...]) -> bool:
        return any(self._is(s) for s in surnames)

    def _is(self, surname: str) -> bool:
        key = _key(surname)
        if key in self.keys or normalize(surname) in self.feminines:
            return True
        return key not in self.others and not self.keys.isdisjoint(stems_without_ending(surname))


def _aims_at(target: SearchTarget | None, sought: Sought | None, kind: RecordKind | None) -> bool:
    if target is None:
        return True
    if sought is not None and target.surnames and not sought.found_in(target.surnames):
        return False
    return kind is None or not target.record_kinds or kind in target.record_kinds


def sought(store: Store, surname: str) -> Sought:
    """The surname with what the surname register puts to it, as `person find` does."""
    return _sought(store, _surnames(store), surname)


def _surnames(store: Store) -> list[Surname]:
    return [s for s in store.iter(EntityKind.SURNAME) if isinstance(s, Surname)]


def _sought(store: Store, registry: list[Surname], surname: str) -> Sought:
    stems, feminines = registry_forms(store, registry, normalize(surname))
    registered = {s for entry in registry for s in entry.stems}
    if _key(surname) not in registered:  # Nowakowa asks for Nowak, unless it is a surname of its own
        for stem in stems_without_ending(surname):
            more, women = registry_forms(store, registry, stem)
            stems, feminines = stems | more, feminines | women
    keys = stems | {_key(surname)}
    return Sought(keys=keys, feminines=feminines, others=frozenset(registered - keys))


def _key(surname: str) -> str:
    """The stem; a surname without one ("???", not Latin) stands for itself."""
    return surname_stem(surname) or surname.strip().casefold()
