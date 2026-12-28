"""Who appears in one house over the years: the same number often holds a family together when its name changes.

A clue, never a proof: houses were sold and numbers changed. Registers mostly give the number alone, so the village is
often only supposed, and then every line says so.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from enum import StrEnum
from typing import Final

from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.common import Place, Surname
from rodokmen.model.conclusions import AttributeFact, EventFact
from rodokmen.model.dates import GenDate
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import HouseNumberKind, IdentificationState
from rodokmen.model.ids import PersonaId, PersonId, PlaceId, RecordId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, Record, Source
from rodokmen.model.values import PlaceDetail, PlaceRef
from rodokmen.output import Output
from rodokmen.queries.book_map import places_named
from rodokmen.queries.calendar import renumbering
from rodokmen.queries.facts import display_name
from rodokmen.queries.lands import land_of
from rodokmen.queries.names import registry_forms
from rodokmen.queries.views import Clipped, ShortText, clip
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import each, find, find_fact
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_PREFIX: Final = re.compile(r"^(?:č\.?\s*p\.?|č\.?|nr\.?|no\.?|n\.)\s*(?=\d)", re.IGNORECASE)
_NO_HOUSE: Final = "0"  # registers write it for people without a house
_SEVERAL: Final = 2  # records that make a house worth listing

_CAPITAL: Final = "[A-ZÁČĎÉĚÍĽŇÓŘŠŤÚŮÝŽ]"
# „v Podlesí u Testova č. “: the words with a capital before a house number, and whether a preposition leads to them
_VILLAGE: Final = (
    rf"(?P<before>\b(?:v|ve|z|ze|do|na)\s+)?"
    rf"(?P<village>{_CAPITAL}\w+(?:\s+(?:(?:u|nad|pod|n\.|p\.)\s*)?{_CAPITAL}\w*\.?)*)\s+(?:č\.\s*p\.|čp\.|č\.)\s*"
)
_ENDING: Final = re.compile(r"(?:eho|emu|ich|ach|em|ych|e|u|a|o|y|i)$")  # of a declined name without accents

type HouseKey = tuple[PlaceId | str | None, str]  # the village (its text when it is not in the database) and the number


class VillageFrom(StrEnum):
    RECORD = "record"  # the source says it
    NOTE = "note"  # our note of the person names it before the number
    SUPPOSED = "supposed"  # nobody says it, the record is only connected with one village


class Occupant(Frozen):
    persona: PersonaId | None
    person: PersonId | None  # by an accepted identification, or of the fact
    record: RecordId | None
    name: str
    what: str  # the role in the record, or the kind of the fact
    date: str | None
    year: int | None
    note: ShortText | None  # of the persona: it may name the village
    village_from: VillageFrom


class House(Frozen):
    place: PlaceId | None
    village: str
    number: str
    records: int
    years: str
    surnames: tuple[str, ...]  # as written, by the first year
    occupants: tuple[Occupant, ...]  # by the year
    renumbered: str | None = None  # when it happened between the records: they may be of two houses

    def as_text(self, *, full: bool) -> str:
        unsure = sum(o.village_from is VillageFrom.SUPPOSED for o in self.occupants)
        head = f"{self.village} č. {self.number}: {self.records}× zápis{f' {self.years}' if self.years else ''}"
        head += f", {', '.join(self.surnames)}" if self.surnames else ""
        head += f" (obec jen odvozená u {unsure} z {len(self.occupants)})" if unsure else ""
        if not full:
            return f"- {head}"
        return "\n".join([head, *([self.renumbered] if self.renumbered else []), *(_line(o) for o in self.occupants)])


class HousesOutput(Output):
    houses: Clipped[House]
    full: bool  # one place and number, or only the unsure ones: with the people

    def as_text(self) -> str:
        lines = [h.as_text(full=self.full) for h in self.houses.items]
        if self.houses.more:
            lines.append(f"… a další domy: {self.houses.more} (--detail)")
        if not self.full and lines:
            lines.append("Kdo v domě byl: rodokmen house OBEC ČÍSLO")
        return "\n".join(lines) or "Žádný takový dům v zápisech není."


_VILLAGE_TEXT: Final = {
    VillageFrom.RECORD: "",
    VillageFrom.NOTE: " [obec z poznámky]",
    VillageFrom.SUPPOSED: " [obec odvozená]",
}


def _line(o: Occupant) -> str:
    who = f" = {o.person}" if o.person is not None and o.persona is not None else ""
    ids = ", ".join(i for i in (o.record, o.persona) if i)
    note = f" – {o.note}" if o.note else ""
    return f"- {o.date or '?'} {o.name}{who}, {o.what} ({ids}){_VILLAGE_TEXT[o.village_from]}{note}"


def houses(
    store: Store, place: str | None, number: str | None, limit: int | None, *, surname: str | None, unsure: bool
) -> HousesOutput:
    """The houses of a village (its ID or name) or of all; when nothing narrows them, only those with more
    records than one. `surname`: only where somebody of that family is; `unsure`: only people whose village is
    supposed."""
    asked = None if number is None else house_key(number)
    names = {p.id: p.current_name for p in each(store, EntityKind.PLACE, Place)}
    found = residents(store)
    wanted = None if place is None else _villages(store, place, found)
    family = None if surname is None else _of_family(store, surname)
    everything = wanted is None and asked is None and family is None and not unsure
    shown: list[House] = []
    for (village, key), occupants in found.items():
        if (wanted is not None and village not in wanted) or (asked is not None and key != asked):
            continue
        if family is not None and not any(o.persona in family for o in occupants):
            continue
        kept = [o for o in occupants if o.village_from is VillageFrom.SUPPOSED] if unsure else occupants
        records = len({o.record for o in kept})
        if not kept or (records < _SEVERAL and everything):
            continue
        id = village if isinstance(village, PlaceId) else None
        shown.append(_house(store, id, names.get(id, str(id)) if id else str(village or "obec neznámá"), key, kept))
    shown.sort(key=lambda h: (-h.records, normalize(h.village), _number_key(h.number)))
    return HousesOutput(houses=clip(shown, limit), full=unsure or asked is not None)


def residents(store: Store) -> dict[HouseKey, list[Occupant]]:
    """Everybody recorded in a house, by the village and the number."""
    return _Reader(store).read()


def _villages(store: Store, text: str, found: Iterable[HouseKey]) -> set[PlaceId | str]:
    """The places of that name; else the villages only a record or a note names."""
    stems = _stems(text)
    unknown = {v for v, _ in found if isinstance(v, str) and not isinstance(v, PlaceId) and _same(_stems(v), stems)}
    return {*unknown} if unknown else {*places_named(store, text)}


def house_key(number: str) -> str:
    """„čp. 12“, „Nr. 12“ and „12“ are one house, „12a“ is another."""
    return re.sub(r"\s+", "", _PREFIX.sub("", number.strip())).casefold()


def _number_key(number: str) -> tuple[int, str]:
    digits = re.match(r"\d+", number)
    return int(digits[0]) if digits else 0, number


def _house(store: Store, id: PlaceId | None, village: str, number: str, occupants: list[Occupant]) -> House:
    order = sorted(occupants, key=lambda o: (o.year is None, o.year or 0, id_key(o.record or ""), o.persona or ""))
    years = [o.year for o in order if o.year is not None]
    surnames: dict[str, None] = {}
    for o in order:
        persona = find(store, Persona, o.persona) if o.persona is not None else None
        if persona is not None and persona.names[0].surname:
            surnames[persona.names[0].surname] = None
    span = "" if not years else str(years[0]) if years[0] == years[-1] else f"{years[0]}–{years[-1]}"
    return House(
        place=id,
        village=village,
        number=number,
        records=len({o.record for o in occupants}),
        years=span,
        surnames=tuple(surnames),
        occupants=tuple(order),
        renumbered=_renumbered(store, id, years),
    )


def _renumbered(store: Store, id: PlaceId | None, years: list[int]) -> str | None:
    if not years or (event := renumbering(land_of(store, id) if id else None, years[0], years[-1])) is None:
        return None
    return f"pozor, v letech {event.years} se domy někde přečíslovaly: starší a mladší zápisy mohou být z různých domů"


def _of_family(store: Store, surname: str) -> frozenset[PersonaId]:
    """Personas with the surname in any form of the register."""
    stems, feminines = registry_forms(store, each(store, EntityKind.SURNAME, Surname), normalize(surname))
    return frozenset(
        p.id
        for p in each(store, EntityKind.PERSONA, Persona)
        if any(
            n.surname and (surname_stem(normalize(n.surname)) in stems or normalize(n.surname) in feminines)
            for n in p.names
        )
    )


class _Reader:
    """Collects the occupants from the personas, then what only a record or a fact says."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._found: dict[HouseKey, list[Occupant]] = defaultdict(list)
        self._by_name: dict[str, PlaceId | None] = {}  # None = more places of that name
        self._stems: list[tuple[tuple[str, ...], PlaceId]] = []
        self._unknown: dict[str, str] = {}  # villages only the notes know, by the stem of the first word
        for p in each(store, EntityKind.PLACE, Place):
            for text in {normalize(n.text) for n in p.names}:
                self._by_name[text] = None if text in self._by_name else p.id
                if stems := _stems(text):
                    self._stems.append((stems, p.id))
        rows = store.conn.execute(
            "select persona, person from identification where state = ?", (IdentificationState.ACCEPTED.value,)
        )
        self._person_of = {PersonaId(str(persona)): PersonId(str(person)) for persona, person in rows}
        self._personas: dict[RecordId, list[Persona]] = defaultdict(list)
        for persona in each(store, EntityKind.PERSONA, Persona):
            self._personas[persona.record].append(persona)

    def read(self) -> dict[HouseKey, list[Occupant]]:
        for record in each(self._store, EntityKind.RECORD, Record):
            self._record(record)
        for id in self._facts():
            self._fact(id)
        return self._found

    def _record(self, record: Record) -> None:
        personas = self._personas.get(record.id, [])
        for persona in personas:
            seen: set[HouseKey] = set()
            for ref in _homes(persona):
                village, village_from = self._village(ref, persona, record, personas)
                house = (village, house_key(ref.house_number or ""))
                if house in seen:
                    continue
                seen.add(house)
                self._found[house].append(self._occupant(persona, record, village_from))
        if record.place is None or not is_house(record.place):
            return
        house = (self._stated(record.place), house_key(record.place.house_number or ""))
        if house[0] is None or any(o.record == record.id for o in self._found.get(house, ())):
            return
        self._found[house].append(
            Occupant(
                persona=None,
                person=None,
                record=record.id,
                name=record.title or (personas[0].names[0].original if personas else str(record.id)),
                what=label(record.kind),
                date=_date(record.date),
                year=_year(record.date),
                note=None,
                village_from=VillageFrom.RECORD,
            )
        )

    def _occupant(self, persona: Persona, record: Record, village_from: VillageFrom) -> Occupant:
        return Occupant(
            persona=persona.id,
            person=self._person_of.get(persona.id),
            record=record.id,
            name=persona.names[0].original,
            what=label(persona.role),
            date=_date(record.date),
            year=_year(record.date),
            note=persona.note,
            village_from=village_from,
        )

    def _stated(self, ref: PlaceRef) -> PlaceId | str | None:
        """The village the reference itself names; its text when the database does not know which place it is."""
        if ref.place is not None or not ref.original:
            return ref.place
        return self._by_name.get(normalize(ref.original)) or ref.original

    def _village(
        self, ref: PlaceRef, persona: Persona, record: Record, personas: list[Persona]
    ) -> tuple[PlaceId | str | None, VillageFrom]:
        """The village and who says it: the reference, another one of the record with the same number, our note. Else it
        is the only one of the persona, the place of the record, the only one of its people or of its source."""
        if (stated := self._stated(ref)) is not None:
            return stated, VillageFrom.RECORD
        number = house_key(ref.house_number or "")
        there = [r for p in personas for r in _places(p)]
        if record.place is not None:
            there.append(record.place)
        same = {r.place for r in there if r.place and r.house_number and house_key(r.house_number) == number}
        if len(same) == 1:
            return same.pop(), VillageFrom.RECORD
        if (noted := self._noted(persona.note, number)) is not None:
            return noted, VillageFrom.NOTE
        source = find(self._store, Source, record.source)
        for places in (
            {r.place for r in _places(persona) if r.place},
            {record.place.place} if record.place is not None and record.place.place else set[PlaceId](),
            {r.place for r in there if r.place},
            set(source.places) if source is not None else set[PlaceId](),
        ):
            if len(places) == 1:
                return next(iter(places)), VillageFrom.SUPPOSED
        return None, VillageFrom.SUPPOSED

    def _noted(self, note: str | None, number: str) -> PlaceId | str | None:
        """The village our note names right before the number; one the database does not have as the note first wrote
        it, whatever case the next notes use."""
        found = re.search(_VILLAGE + re.escape(number) + r"(?!\w)", note or "")
        if found is None:
            return None
        text = found["village"]
        stems = _stems(text)
        known = {id for words, id in self._stems if _same(words, stems)}
        if len(known) == 1:
            return known.pop()
        return self._unknown.setdefault(stems[0], text) if found["before"] and not known else None

    def _facts(self) -> Iterator[str]:
        rows = self._store.conn.execute("select id from fact where negated = 0")
        yield from sorted((str(r[0]) for r in rows), key=id_key)

    def _fact(self, id: str) -> None:
        """What a fact says beyond the records it stands on."""
        fact = find_fact(self._store, id)
        if not isinstance(fact, EventFact | AttributeFact) or fact.value.place is None:
            return
        ref = fact.value.place
        if not is_house(ref) or (village := self._stated(ref)) is None:
            return
        house = (village, house_key(ref.house_number or ""))
        here = self._found.get(house, [])
        records = [e.record for e in fact.evidence if isinstance(e, EvidenceRef)]
        if any(o.record in records or (o.person == fact.person and o.record is None) for o in here):
            return
        date = fact.value.date if isinstance(fact, EventFact) else None
        self._found[house].append(
            Occupant(
                persona=None,
                person=fact.person,
                record=records[0] if records else None,
                name=f"{display_name(self._store, fact.person)} ({fact.person})",
                what=label(fact.kind),
                date=_date(date),
                year=_year(date),
                note=None,
                village_from=VillageFrom.RECORD,
            )
        )


def _stems(name: str) -> tuple[str, ...]:
    """The words of a place name without accents, prepositions and endings: „Lhotce u Testova“ -> lhotc, testov."""
    words = [w for w in re.findall(r"\w+", normalize(name)) if w not in ("u", "nad", "pod", "n", "p")]
    return tuple(_ENDING.sub("", w) if len(w) > 4 else w[:3] for w in words)


def _same(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """One name may be longer: „Podlesí“ is „Podlesí u Testova“."""
    return bool(a and b) and all(x == y for x, y in zip(a, b, strict=False))


def _places(persona: Persona) -> list[PlaceRef]:
    return [d.value for d in persona.details if isinstance(d, PlaceDetail)]


def _homes(persona: Persona) -> list[PlaceRef]:
    return [ref for ref in _places(persona) if is_house(ref)]


def is_house(ref: PlaceRef) -> bool:
    """An orientation number belongs to a street and says nothing here."""
    return (
        bool(ref.house_number)
        and house_key(ref.house_number or "") not in ("", _NO_HOUSE)
        and ref.house_number_kind is not HouseNumberKind.ORIENTATION
        and not ref.uncertain
    )


def _date(date: GenDate | None) -> str | None:
    return None if date is None else format_cs(date)


def _year(date: GenDate | None) -> int | None:
    return date.start.year if date is not None and date.start is not None else None
