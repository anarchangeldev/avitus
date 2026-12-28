"""Who a persona may be (K3, plan 4 decision 6): the persons with the surname, scored by independent parts.

The one module that matches a persona against persons; the comparison of family trees (plan 7) uses it too.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from rodokmen.given_names import is_variant
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact, Person
from rodokmen.model.dates import DateBounds, GenDate, has_misread_year
from rodokmen.model.enums import (
    AgeQualifier,
    DateQuality,
    DetailKind,
    FactKind,
    IdentificationState,
    NameKind,
    PersonaRole,
    RecordKind,
    Sex,
)
from rodokmen.model.ids import PersonaId, PersonId, PlaceId, SurnameId, id_sort_key
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import Age, AgeDetail, DateDetail, PersonName, PlaceDetail, SexDetail
from rodokmen.queries.facts import candidate_facts, preferred_fact
from rodokmen.queries.names import related_stems
from rodokmen.queries.persona_links import KnownRelative, PersonaLinks
from rodokmen.queries.views import PersonRef, person_ref
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

PROPOSE_MIN = 6
_RELATIVE_POINTS, _RELATIVES_MAX = 2, 6  # for one accepted relative, for all of them
SAME_GIVEN = "křestní jméno"  # reasons of a score that others look for
SAME_BIRTH = "rok narození"
NEAR_BIRTH = "blízký rok narození"
SAME_DAY = "přesný den narození"  # with another surname: a second marriage of the mother, a stepfather, a misreading

_FEMALE_ROLES = (
    PersonaRole.MOTHER,
    PersonaRole.BRIDE,
    PersonaRole.WIFE,
    PersonaRole.GRANDMOTHER,
    PersonaRole.MIDWIFE,
    PersonaRole.FOSTER_MOTHER,
)
_MALE_ROLES = (PersonaRole.FATHER, PersonaRole.GROOM, PersonaRole.HUSBAND, PersonaRole.GRANDFATHER, PersonaRole.PRIEST)
_VARIANT_POINTS, _SAME_BIRTH_POINTS = 2, 3
_SAME_YEARS, _NEAR_YEARS = 2, 10  # the gap between the two ranges of the birth year
_WORD = re.compile(r"[^\W\d_]+")
_PLACE_DETAILS = (
    DetailKind.EVENT_PLACE,
    DetailKind.RESIDENCE,
    DetailKind.BIRTH_PLACE,
    DetailKind.BAPTISM_PLACE,
    DetailKind.DEATH_PLACE,
    DetailKind.BURIAL_PLACE,
)


class CandidateScore(Frozen):
    person: PersonId
    score: int
    reasons: tuple[str, ...]
    given_differs: bool = False  # both have a given name and no word of them agrees (`_given_differs`)


class Candidate(Frozen):
    person: PersonRef
    score: int
    reasons: tuple[str, ...]


class _Part(Frozen):
    points: int = 0
    reason: str | None = None


class _Years(Frozen):
    earliest: int | None  # None = open
    latest: int | None


class _Sought(Frozen):
    """What the persona and its record say."""

    stems: frozenset[str]
    surname_ids: frozenset[SurnameId]
    sex: Sex
    givens: frozenset[str]
    born: _Years | None
    places: frozenset[PlaceId]
    day: date | None  # of birth, when the record of a later event states it


@dataclass
class ScoringCache:
    """Facts of persons already read, for scoring many personas. It forgets them by itself when it meets another
    `Store` or the database has been written meanwhile (by this process or another)."""

    names: dict[PersonId, list[PersonName]] = field(default_factory=dict[PersonId, list[PersonName]])
    births: dict[PersonId, EventFact | None] = field(default_factory=dict[PersonId, EventFact | None])
    residences: dict[PersonId, frozenset[PlaceId]] = field(default_factory=dict[PersonId, frozenset[PlaceId]])
    by_day: dict[date, list[PersonId]] | None = None  # all persons with an exactly known day of birth
    _links: PersonaLinks | None = None
    _filled_from: tuple[Store, int, int] | None = None  # the store and its `data_version`

    def refresh(self, store: Store) -> PersonaLinks:
        state = (store, *store.data_version())
        if state != self._filled_from or self._links is None:
            self.names.clear()
            self.births.clear()
            self.residences.clear()
            self.by_day = None
            self._links = PersonaLinks(store)
            self._filled_from = state
        return self._links


def persona_candidates(store: Store, persona: PersonaId) -> tuple[Candidate, ...]:
    """`score_candidates` with the name and years of each person."""
    return tuple(
        Candidate(person=person_ref(store, c.person), score=c.score, reasons=c.reasons)
        for c in score_candidates(store, persona)
    )


def score_candidates(store: Store, persona: PersonaId, cache: ScoringCache | None = None) -> tuple[CandidateScore, ...]:
    """Persons the persona may be, the best first (then by ID): those with the surname, and those of the same given
    name born exactly on the day the record states. A person the persona already has an accepted or
    rejected identification with is left out, as is one born more than ten years apart."""
    cache = cache or ScoringCache()
    links = cache.refresh(store)
    sought = _sought(store, links.persona(persona))
    relatives = links.known_relatives(persona)
    mentioned = _mentioned(store, sought.places)
    found: list[CandidateScore] = []
    same_day = _born_that_day(store, cache, persona, sought)
    for person in dict.fromkeys([*_bearers(store, persona, sought), *same_day]):
        born = _birth_part(sought.born, None if sought.born is None else _person_born(_birth(store, cache, person)))
        if born is None:
            continue
        names = _names(store, cache, person)
        if not any(_has_surname(n, sought) for n in names):  # the index knows negated names, not disproved ones
            if person not in same_day or _given_part(sought, names).points < _VARIANT_POINTS:
                continue
            born = _Part(points=_SAME_BIRTH_POINTS, reason=SAME_DAY)
        place = _place_part(store, cache, sought, person) if person in mentioned else _Part()
        parts = (_given_part(sought, names), born, place)
        reasons = tuple(p.reason for p in parts if p.reason is not None)
        points, whose = _relatives_part(relatives, person)
        found.append(
            CandidateScore(
                person=person,
                score=sum(p.points for p in parts) + points,
                reasons=(*reasons, *whose),
                given_differs=_given_differs(sought, names),
            )
        )
    return tuple(sorted(found, key=lambda c: (-c.score, id_sort_key(c.person))))


def _relatives_part(relatives: tuple[KnownRelative, ...], person: PersonId) -> tuple[int, tuple[str, ...]]:
    """2 points for every parent, partner and child of the persona accepted as a parent, partner or child of the
    person, 6 at most, and who they are. A mere proposal does not count."""
    counted = [r.label for r in relatives if person in r.relative_of][: _RELATIVES_MAX // _RELATIVE_POINTS]
    return _RELATIVE_POINTS * len(counted), tuple(counted)


def _sought(store: Store, persona: Persona) -> _Sought:
    record = store.get_as(Record, persona.record)
    names = [n for n in persona.names if n.kind is not NameKind.HOUSE_NAME]
    surnames = [n.surname for n in names if n.surname is not None]
    return _Sought(
        stems=frozenset(s for surname in surnames for s in related_stems(store, surname_stem(surname))),
        surname_ids=frozenset(n.surname_id for n in names if n.surname_id is not None),
        sex=_sex(persona, surnames),
        givens=frozenset(normalize(n.given) for n in persona.names if n.given),
        born=_persona_born(persona, record),
        places=_persona_places(persona, record),
        day=_stated_day(persona, record),
    )


def _persona_places(persona: Persona, record: Record) -> frozenset[PlaceId]:
    refs = [d.value for d in persona.details if isinstance(d, PlaceDetail) and d.kind in _PLACE_DETAILS]
    if record.place is not None:
        refs.append(record.place)
    return frozenset(r.place for r in refs if r.place is not None)


def _sex(persona: Persona, surnames: list[str]) -> Sex:
    stated = next((d.value for d in persona.details if isinstance(d, SexDetail)), Sex.U)
    if stated is not Sex.U:
        return stated
    if persona.role in _FEMALE_ROLES or any(s.lower().endswith("á") for s in surnames):
        return Sex.F
    return Sex.M if persona.role in _MALE_ROLES else Sex.U


def _bearers(store: Store, persona: PersonaId, sought: _Sought) -> list[PersonId]:
    """From the index: persons of a compatible sex with a name of a related stem or of the same registered
    surname, without a decided identification with the persona."""
    stems, surnames = sorted(sought.stems), sorted(sought.surname_ids)
    rows = store.conn.execute(
        f"""select distinct f.person from fact f join person p on p.id = f.person
            where f.id in (
                    select fact from name where owner_kind = 'person' and stem in ({_marks(stems)})
                    union
                    select src from ref where field = 'value.name.surname_id' and dst in ({_marks(surnames)}))
              and f.negated = 0 and f.name_kind is not ?
              and (? = ? or p.sex in (?, ?))
              and f.person not in (select person from identification where persona = ? and state in (?, ?))""",
        (
            *stems,
            *surnames,
            NameKind.HOUSE_NAME.value,
            sought.sex.value,
            Sex.U.value,
            sought.sex.value,
            Sex.U.value,
            persona,
            IdentificationState.ACCEPTED.value,
            IdentificationState.REJECTED.value,
        ),
    )
    return [PersonId(str(r[0])) for r in rows]


def _born_that_day(store: Store, cache: ScoringCache, persona: PersonaId, sought: _Sought) -> frozenset[PersonId]:
    """Persons born exactly on the stated day, whatever their surname; as in `_bearers`, of a compatible sex and
    without a decided identification with the persona."""
    if sought.day is None:
        return frozenset()
    if cache.by_day is None:
        cache.by_day = {}
        rows = store.conn.execute(
            "select distinct person from fact where kind = ? and negated = 0", (FactKind.BIRTH.value,)
        )
        for person in [PersonId(str(r[0])) for r in rows]:
            birth = _birth(store, cache, person)
            if birth is not None and (day := _exact_day(birth.value.date)) is not None:
                cache.by_day.setdefault(day, []).append(person)
    decided = store.conn.execute(
        "select person from identification where persona = ? and state in (?, ?)",
        (persona, IdentificationState.ACCEPTED.value, IdentificationState.REJECTED.value),
    )
    known = {str(r[0]) for r in decided}
    return frozenset(
        p
        for p in cache.by_day.get(sought.day, ())
        if p not in known and {sought.sex, store.get_as(Person, p).sex} != {Sex.M, Sex.F}
    )


def _marks(values: list[str] | list[SurnameId] | list[PlaceId]) -> str:
    return ", ".join("?" * len(values))


def _names(store: Store, cache: ScoringCache, person: PersonId) -> list[PersonName]:
    if person not in cache.names:
        facts = candidate_facts(store, person, FactKind.NAME)
        cache.names[person] = [f.value.name for f in facts if isinstance(f, NameFact)]
    return cache.names[person]


def _has_surname(name: PersonName, sought: _Sought) -> bool:
    if name.kind is NameKind.HOUSE_NAME:
        return False
    if name.surname_id in sought.surname_ids:
        return True
    return name.surname is not None and surname_stem(name.surname) in sought.stems


def _birth(store: Store, cache: ScoringCache, person: PersonId) -> EventFact | None:
    if person not in cache.births:
        fact = preferred_fact(store, person, FactKind.BIRTH)
        cache.births[person] = fact if isinstance(fact, EventFact) else None
    return cache.births[person]


# --- the parts of the score ------------------------------------------------------------------------------------


def _given_part(sought: _Sought, names: list[PersonName]) -> _Part:
    """A variant of the name (Jan, Johann) is worth less than the name itself, so that with the surname and the year
    of birth alone it stays under `PROPOSE_MIN`."""
    theirs = {normalize(n.given) for n in names if n.given}
    if sought.givens & theirs:
        return _Part(points=3, reason=SAME_GIVEN)
    if any(is_variant(a, b) for a in _words(sought.givens) for b in _words(theirs)):
        return _Part(points=_VARIANT_POINTS, reason="obdoba křestního jména")
    if {g[:3] for g in sought.givens if len(g) >= 3} & {g[:3] for g in theirs if len(g) >= 3}:
        return _Part(points=1, reason="podobné křestní jméno")
    return _Part()


def _given_differs(sought: _Sought, names: list[PersonName]) -> bool:
    """Stricter than the points: no word of one is a word of the other, nor its beginning („Frant.“), nor has the
    same first four letters (Marie, Maria), nor is its variant (Jan, Johann). False when either side has no given
    name."""
    mine = _words(sought.givens)
    theirs = _words(normalize(n.given) for n in names if n.given)
    return bool(mine and theirs) and not any(_same_given(a, b) for a in mine for b in theirs)


def _words(givens: Iterable[str]) -> set[str]:
    return {w for g in givens for w in _WORD.findall(g)}


def _same_given(a: str, b: str) -> bool:
    short, long = sorted((a, b), key=len)
    return short == long or (len(short) >= 3 and long.startswith(short[:4])) or is_variant(a, b)


def _birth_part(persona: _Years | None, person: _Years | None) -> _Part | None:
    """None = born too far apart to be the same person."""
    if persona is None or person is None:
        return _Part()
    gap = max(_distance(persona.latest, person.earliest), _distance(person.latest, persona.earliest))
    if gap <= _SAME_YEARS:
        return _Part(points=_SAME_BIRTH_POINTS, reason=SAME_BIRTH)
    if gap <= _NEAR_YEARS:
        return _Part(points=1, reason=NEAR_BIRTH)
    return None


def _place_part(store: Store, cache: ScoringCache, sought: _Sought, person: PersonId) -> _Part:
    """The place of birth or of a residence."""
    birth = _birth(store, cache, person)
    born_at = birth.value.place if birth is not None else None
    if (born_at is not None and born_at.place in sought.places) or sought.places & _residences(store, cache, person):
        return _Part(points=2, reason="místo")
    return _Part()


def _residences(store: Store, cache: ScoringCache, person: PersonId) -> frozenset[PlaceId]:
    if person not in cache.residences:
        facts = candidate_facts(store, person, FactKind.RESIDENCE)
        refs = [f.value.place for f in facts if isinstance(f, AttributeFact)]
        cache.residences[person] = frozenset(r.place for r in refs if r is not None and r.place is not None)
    return cache.residences[person]


def _mentioned(store: Store, places: frozenset[PlaceId]) -> frozenset[PersonId]:
    """Persons with a birth or residence fact naming one of the places, holding or not: whose facts are worth
    reading for the place. One query for all of them, from the index."""
    if not places:
        return frozenset()
    wanted = sorted(places)
    rows = store.conn.execute(
        f"""select distinct f.person from ref r join fact f on f.id = r.src
            where r.dst in ({_marks(wanted)}) and r.field = 'value.place.place' and f.kind in (?, ?)""",
        (*wanted, FactKind.BIRTH.value, FactKind.RESIDENCE.value),
    )
    return frozenset(PersonId(str(r[0])) for r in rows)


# --- birth years -----------------------------------------------------------------------------------------------


def _distance(latest: int | None, earliest: int | None) -> int:
    """Years from the end of one range to the start of the other; 0 where they overlap or are open."""
    return 0 if latest is None or earliest is None else max(0, earliest - latest)


def _person_born(birth: EventFact | None) -> _Years | None:
    bounds = _bounds(birth.value.date) if birth is not None else None
    return None if bounds is None else _Years(earliest=_year(bounds.earliest), latest=_year(bounds.latest))


def _persona_born(persona: Persona, record: Record) -> _Years | None:
    """From the stated birth date; else from the age (a year either way) or the date of a child's birth or
    baptism, both counted from the date of the record (else of the event)."""
    stated = _detail_bounds(persona, DetailKind.BIRTH_DATE)
    if stated is not None:
        return _Years(earliest=_year(stated.earliest), latest=_year(stated.latest))
    bounds = _bounds(record.date) or _detail_bounds(persona, DetailKind.EVENT_DATE)
    if bounds is None:
        return None
    earliest, latest = _year(bounds.earliest), _year(bounds.latest)
    ages = (d.value for d in persona.details if isinstance(d, AgeDetail))
    age = next((a for a in ages if _full_years(a) is not None), None)
    if age is not None:
        return _born_at_age(age, earliest, latest)
    if persona.role is PersonaRole.CHILD and record.kind is RecordKind.BIRTH:
        return _Years(earliest=earliest, latest=latest)
    return None


def _born_at_age(age: Age, earliest: int | None, latest: int | None) -> _Years:
    """A year either way; "more than" the age leaves the earliest year open, "less than" the latest."""
    years = _full_years(age)
    assert years is not None  # the caller picks a readable age
    if age.qualifier is AgeQualifier.MORE_THAN:
        earliest = None
    if age.qualifier is AgeQualifier.LESS_THAN:
        latest = None
    return _Years(
        earliest=None if earliest is None else earliest - years - 1,
        latest=None if latest is None else latest - years + 1,
    )


def _stated_day(persona: Persona, record: Record) -> date | None:
    """Not of a child at its own baptism: two children of a village are often baptised alike on one day."""
    if persona.role is PersonaRole.CHILD and record.kind is RecordKind.BIRTH:
        return None
    stated = (d.value for d in persona.details if isinstance(d, DateDetail) and d.kind is DetailKind.BIRTH_DATE)
    return next((day for when in stated if (day := _exact_day(when)) is not None), None)


def _exact_day(when: GenDate | None) -> date | None:
    bounds = _bounds(when)
    if when is None or bounds is None or when.quality is not DateQuality.STATED or bounds.earliest != bounds.latest:
        return None
    return bounds.earliest


def _detail_bounds(persona: Persona, kind: DetailKind) -> DateBounds | None:
    found = (_bounds(d.value) for d in persona.details if isinstance(d, DateDetail) and d.kind is kind)
    return next((b for b in found if b is not None), None)


def _bounds(when: GenDate | None) -> DateBounds | None:
    """None also for a misread year, which would else agree with anybody."""
    return None if when is None or has_misread_year(when) else when.bounds()


def _full_years(age: Age) -> int | None:
    """0 for an age in months, weeks or days only; None when no number was read."""
    if age.years is not None:
        return age.years
    return None if (age.months, age.weeks, age.days) == (None, None, None) else 0


def _year(day: date | None) -> int | None:
    return None if day is None else day.year
