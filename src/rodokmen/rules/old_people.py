"""How everybody of the database is called and who of them was surely born long ago: what tells the name of an ancestor
from the same words naming a living person (`rules.name_claims`).

Pure: the website and the check of its release read the entities each in its own way and share only this rule.

Nobody private is old, whatever their dates say. Otherwise the first of these that says anything decides:

- births and baptisms, by the latest day any of them allows;
- a death, a burial, an event with a partner or a record they take part in, more than OLD_YEARS ago: they were alive
  then. A margin of a record names people of later times, so only the roles of its own day count;
- a child who is old.
Who has none of them is of an unknown age, and that is not old.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable
from datetime import date
from enum import StrEnum
from typing import Final, NamedTuple

from rodokmen.model.conclusions import Couple, Fact, Identification, NameFact, ParentChild, Person
from rodokmen.model.dates import GenDate, known_bounds
from rodokmen.model.enums import Certainty, IdentificationState, LifeStatus, ParentKind, PersonaRole, RecordKind, Sex
from rodokmen.model.ids import PersonId
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import PersonaName, PersonName
from rodokmen.rules.name_text import WORD
from rodokmen.rules.privacy import BIRTHS, DEATHS, held_events, latest_day, years_before

OLD_YEARS: Final = 100

_R = PersonaRole
_OF_THE_DAY: Final = frozenset({
    _R.CHILD, _R.FATHER, _R.MOTHER, _R.GODPARENT, _R.GRANDFATHER, _R.GRANDMOTHER, _R.WITNESS, _R.DECEASED, _R.MIDWIFE,
    _R.PRIEST, _R.SOLDIER,
})  # fmt: skip
_AT_A_WEDDING: Final = _OF_THE_DAY | {_R.GROOM, _R.BRIDE}
_RECORDS: Final = {
    RecordKind.BIRTH: _OF_THE_DAY,
    RecordKind.DEATH: _OF_THE_DAY,
    RecordKind.CASUALTY_LIST: _OF_THE_DAY,
    RecordKind.MARRIAGE: _AT_A_WEDDING,
    RecordKind.BANNS: _AT_A_WEDDING,
}
_WRONG: Final = (Certainty.DISPROVED, Certainty.DISPUTED)

type FullName = tuple[tuple[str, ...], tuple[str, ...]]  # the words of the given names, and those of the surname


class Age(StrEnum):
    OLD = "old"
    YOUNG = "young"  # dead, but not born so long ago
    UNKNOWN = "unknown"  # dead, and nothing says when they lived
    PRIVATE = "private"  # lives, or may


class Named(NamedTuple):
    """Somebody a text may name."""

    id: str  # `os-…`; `vy-…` for somebody of a record who is no person of the database, `vz-…` for a partner
    age: Age
    sex: Sex
    names: frozenset[FullName]
    births: frozenset[int] = frozenset()  # the years their dates say
    deaths: frozenset[int] = frozenset()


def is_of_old_day(record: Record, today: date) -> bool:
    """Whether a register wrote it more than OLD_YEARS ago, so that nobody living can be in it but by a later note."""
    return record.kind in _RECORDS and _is_before(record.date, years_before(today, OLD_YEARS))


def _is_before(when: GenDate | None, limit: date) -> bool:
    latest = latest_day([when]) if when is not None else None
    return latest is not None and latest < limit


class Entities(NamedTuple):
    persons: Iterable[Person]
    facts: Iterable[Fact]
    couples: Iterable[Couple]
    parents: Iterable[ParentChild]
    identifications: Iterable[Identification]
    personas: Iterable[Persona]
    records: Iterable[Record]


def everybody(entities: Entities, private: Collection[PersonId], today: date) -> tuple[Named, ...]:
    """`private` are those `rules.privacy` protects."""
    limit = years_before(today, OLD_YEARS)

    def long_ago(when: GenDate | None) -> bool:
        return _is_before(when, limit)

    names: defaultdict[str, set[FullName]] = defaultdict(set)
    events: defaultdict[str, list[tuple[bool, GenDate]]] = defaultdict(list)  # whether it is a birth
    lived: set[str] = set()  # long ago
    for fact in entities.facts:
        if isinstance(fact, NameFact):
            if not fact.negated and (fact.certainty is not Certainty.DISPROVED or fact.person in private):
                names[fact.person] |= _of_person(fact.value.name)
        elif fact.kind in BIRTHS or fact.kind in DEATHS:
            for event in held_events([fact]):
                if event.value.date is not None:
                    events[event.person].append((event.kind in BIRTHS, event.value.date))
    couples = list(entities.couples)
    for couple in couples:
        if couple.certainty in _WRONG:
            continue
        if any(e.certainty not in _WRONG and long_ago(e.date) for e in couple.events):
            lived.update(couple.partners)
    records = {record.id: record for record in entities.records}
    who: defaultdict[str, set[PersonId]] = defaultdict(set)
    sure: dict[str, PersonId] = {}
    for link in entities.identifications:
        if link.state is not IdentificationState.REJECTED:
            who[link.persona].add(link.person)
        if link.state is IdentificationState.ACCEPTED:
            sure[link.persona] = link.person
    strangers: list[Named] = []
    for persona in entities.personas:
        called = frozenset(name for written in persona.names for name in _of_persona(written))
        record = records.get(persona.record)
        old = record is not None and persona.role in _RECORDS.get(record.kind, ()) and long_ago(record.date)
        hidden = who[persona.id] & set(private)
        for id in hidden or ({sure[persona.id]} if persona.id in sure else ()):
            names[id] |= called
            if old:
                lived.add(id)
        if persona.id not in sure and not hidden:
            strangers.append(Named(persona.id, Age.OLD if old else Age.UNKNOWN, Sex.U, called))

    ages: dict[str, Age] = {}
    persons = list(entities.persons)
    for person in persons:
        births = [when for is_birth, when in events[person.id] if is_birth]
        if person.id in private or person.life is LifeStatus.LIVING:
            ages[person.id] = Age.PRIVATE
        elif births:
            latest = latest_day(births)
            ages[person.id] = Age.UNKNOWN if latest is None else Age.OLD if latest < limit else Age.YOUNG
        elif person.id in lived or any(long_ago(when) for _, when in events[person.id]):
            ages[person.id] = Age.OLD
    _add_parents(ages, entities.parents)
    found: list[Named] = []
    for person in persons:
        words = WORD.findall(person.display_name or "")
        if len(words) > 1:
            names[person.id].add((tuple(words[:-1]), (words[-1],)))
        years = [_years(events[person.id], births=births) for births in (True, False)]
        age = ages.get(person.id, Age.UNKNOWN)
        called = _all_together(names[person.id]) if age is Age.PRIVATE else frozenset(names[person.id])
        found.append(Named(person.id, age, person.sex, called, *years))
    partners = (
        Named(c.id, Age.PRIVATE, Sex.U, _of_person(c.partner_name)) for c in couples if c.partner_name is not None
    )
    return (*found, *strangers, *partners)


def _add_parents(ages: dict[str, Age], parents: Iterable[ParentChild]) -> None:
    """Who has an old child is older; those whose own dates decided stay."""
    of: defaultdict[str, list[str]] = defaultdict(list)
    for link in parents:
        if link.kind is ParentKind.BIOLOGICAL and link.certainty not in _WRONG:
            of[link.child].append(link.parent)
    pending = [id for id, age in ages.items() if age is Age.OLD]
    while pending:
        for parent in of[pending.pop()]:
            if parent not in ages:
                ages[parent] = Age.OLD
                pending.append(parent)


def _years(events: Iterable[tuple[bool, GenDate]], *, births: bool) -> frozenset[int]:
    bounds = (known_bounds(when) for is_birth, when in events if is_birth is births)
    return frozenset(day.year for b in bounds if b is not None for day in (b.earliest, b.latest) if day is not None)


def _of_person(name: PersonName) -> frozenset[FullName]:
    surnames = [f"{name.prefix or ''} {name.surname or ''}", name.surname]
    whole = [(name.given, surname) for surname in surnames]
    return _full([*whole, *((form.given or name.given, form.surname or name.surname) for form in name.forms)])


def _of_persona(name: PersonaName) -> frozenset[FullName]:
    return _full([(name.given, name.surname)])


def _full(names: Iterable[tuple[str | None, str | None]]) -> frozenset[FullName]:
    """Only whole ones, a given name and a surname."""
    split = ((tuple(WORD.findall(given or "")), tuple(WORD.findall(surname or ""))) for given, surname in names)
    return frozenset((given, surname) for given, surname in split if given and surname)


def _all_together(names: Collection[FullName]) -> frozenset[FullName]:
    """Somebody who may live is watched under each given name with each surname, as after a wedding."""
    return frozenset((given, surname) for given, _ in names for _, surname in names)
