"""Surnames of the register that may be one family written in two ways. Only a suggestion: nothing is joined."""

from collections import defaultdict
from collections.abc import Collection, Iterator
from functools import cached_property
from itertools import combinations

from rodokmen.model.base import Frozen
from rodokmen.model.common import Place, Surname
from rodokmen.model.enums import DetailKind
from rodokmen.model.ids import PersonaId, PlaceId, SurnameId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import DateDetail, PlaceDetail, TextDetail
from rodokmen.output import Output
from rodokmen.queries.views import Clipped, clip
from rodokmen.rules.warnings.base import each
from rodokmen.spelling import one_letter_apart, sound_of
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_GENERATION = 40  # years between two mentions that may still be one family in one village


class SurnameRef(Frozen):
    id: SurnameId
    name: str


class SimilarSurnames(Frozen):
    first: SurnameRef
    second: SurnameRef
    same_sound: bool  # only the spelling differs; otherwise one letter
    places: tuple[str, ...]  # where both were at about the same time
    crafts: tuple[str, ...]  # that both had

    def as_text(self) -> str:
        how = "liší se jen pravopisem" if self.same_sound else "liší se jedním písmenem"
        where = f", ve stejné době: {', '.join(self.places)}" if self.places else ", zatím bez společné obce"
        craft = f", stejné řemeslo: {', '.join(self.crafts)}" if self.crafts else ""
        return f"{self.first.name} ({self.first.id}) a {self.second.name} ({self.second.id}) {how}{where}{craft}"


class SimilarOutput(Output):
    pairs: Clipped[SimilarSurnames]

    def as_text(self) -> str:
        if not self.pairs.items:
            return "Žádná dvě příjmení v registru si nejsou podobná natolik, aby stálo za to je porovnat."
        lines = ["Možná jeden rod psaný dvěma způsoby (ověř na snímku, nic se nespojilo):"]
        lines += [f"- {pair.as_text()}" for pair in self.pairs.items]
        lines += [f"… a dalších {self.pairs.more} (--detail)"] if self.pairs.more else []
        lines.append(
            "Jsou-li to dva rody, zmiň to v poznámce jednoho z nich i s ID druhého, třeba „jiný rod než {pj-…}“."
        )
        return "\n".join(lines)


class _Mentions(Frozen):
    years: dict[PlaceId, tuple[int, ...]]
    crafts: dict[str, str]  # normalized -> as written


class SimilarNames:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._surnames = {s.id: s for s in each(store, EntityKind.SURNAME, Surname)}
        self._sounds = {id: {sound_of(stem) for stem in (*s.stems, s.name)} - {""} for id, s in self._surnames.items()}
        self._known: dict[SurnameId, _Mentions] = {}

    def pairs(self, about: Collection[SurnameId] | None = None) -> list[SimilarSurnames]:
        """All, or those with one of `about`; the most likely first. A pair somebody has already decided on, naming
        one surname in the note of the other, is left out."""
        found = [
            pair
            for a, b in combinations(self._surnames, 2)
            if (about is None or a in about or b in about) and (pair := self._pair(a, b)) is not None
        ]
        return sorted(found, key=lambda p: (not p.crafts, not p.places, not p.same_sound))

    def asked(self, surnames: Collection[str]) -> set[SurnameId]:
        """The surnames of the register that go by any of the words."""
        stems = {surname_stem(s) for s in surnames} - {""}
        return {id for id, s in self._surnames.items() if not stems.isdisjoint(s.stems)}

    def _pair(self, a: SurnameId, b: SurnameId) -> SimilarSurnames | None:
        same = bool(self._sounds[a] & self._sounds[b])
        if not same and not any(one_letter_apart(x, y) for x in self._sounds[a] for y in self._sounds[b]):
            return None
        first, second = self._surnames[a], self._surnames[b]
        if b in (first.note or "") or a in (second.note or ""):
            return None
        mine, theirs = self._mentions(a), self._mentions(b)
        places = [
            p
            for p in mine.years
            if any(abs(x - y) <= _GENERATION for x in mine.years[p] for y in theirs.years.get(p, ()))
        ]
        if not same and not places:
            return None
        return SimilarSurnames(
            first=SurnameRef(id=a, name=first.name),
            second=SurnameRef(id=b, name=second.name),
            same_sound=same,
            places=tuple(sorted((self._places[p] for p in places if p in self._places), key=normalize)),
            crafts=tuple(mine.crafts[c] for c in sorted(mine.crafts.keys() & theirs.crafts.keys())),
        )

    @cached_property
    def _places(self) -> dict[PlaceId, str]:
        return {p.id: p.current_name for p in each(self._store, EntityKind.PLACE, Place)}

    def _mentions(self, surname: SurnameId) -> _Mentions:
        if surname not in self._known:
            years: dict[PlaceId, set[int]] = defaultdict(set)
            crafts: dict[str, str] = {}
            rows = self._store.conn.execute(
                "select distinct persona from persona_name where surname_id = ?", (surname,)
            )
            for (id,) in rows.fetchall():
                persona = self._store.get_as(Persona, PersonaId(str(id)))
                for place, year in _when_where(persona, self._store.get_as(Record, persona.record)):
                    years[place].add(year)
                for d in persona.details:
                    if isinstance(d, TextDetail) and d.kind is DetailKind.OCCUPATION:
                        crafts.setdefault(normalize(d.value), d.value)
            self._known[surname] = _Mentions(years={p: tuple(sorted(y)) for p, y in years.items()}, crafts=crafts)
        return self._known[surname]


def _when_where(persona: Persona, record: Record) -> Iterator[tuple[PlaceId, int]]:
    """Every village the record names with the persona, in the year of the record or of its own event."""
    dates = [d.value for d in persona.details if isinstance(d, DateDetail) and d.kind is DetailKind.EVENT_DATE]
    start = next((d.start for d in (*dates, record.date) if d is not None and d.start is not None), None)
    if start is None:
        return
    places = [d.value for d in persona.details if isinstance(d, PlaceDetail)]
    for place in (*places, record.place):
        if place is not None and place.place is not None:
            yield place.place, start.year


def similar_surnames(store: Store, surname: SurnameId | None, limit: int | None) -> SimilarOutput:
    if surname is not None:
        store.get_as(Surname, surname)
    return SimilarOutput(pairs=clip(SimilarNames(store).pairs(None if surname is None else {surname}), limit))
