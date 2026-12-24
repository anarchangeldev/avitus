"""Who is private (a living person, or one who may still be living), and how old people are: the one rule for the
website, the GEDCOM export and its report, the import of a tree and what is adopted from it (typy.md 5.6
`privacy_born_from`).

`may_be_living` decides over dates alone, so whoever has a person in another shape (a person of a GEDCOM file, a persona
of a tree) only gathers their `LifeDates`. When in doubt a person is living:

- all births and baptisms that hold count and the latest day any of them allows decides; one that is uninterpreted,
  open-ended or of a year before FIRST_YEAR is not long ago;
- a death or a burial counts when somebody states it (`states_death`), also without a date; not when it is negated,
  disproved, disputed or withheld by its restriction (to treat the person as dead would give it away), nor when a birth
  is after it.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final, NamedTuple

from rodokmen import clock
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Couple, EventFact, EventValue, FactBase, Person
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates import GenDate, known_bounds
from rodokmen.model.enums import Certainty, FactKind, LifeStatus, PrivacyOverride, Restriction
from rodokmen.model.family import Note
from rodokmen.model.ids import PersonId, parse_id
from rodokmen.queries.facts import AnyFact
from rodokmen.storage.store import Store

LIVING_BIRTH_YEARS: Final = 100  # no death and born less than this ago: may be living
RECENT_YEARS: Final = 100  # who was born or died less than this ago is recent
_PARTNER_YEARS: Final = 30  # a partner known only by name may be this much younger

BIRTHS: Final = (FactKind.BIRTH, FactKind.BAPTISM)
DEATHS: Final = (FactKind.DEATH, FactKind.BURIAL)
_WITHHELD: Final = (Restriction.CONFIDENTIAL, Restriction.PRIVACY)
# The only texts of an uninterpreted date that close it from above; every other one may mean any later time.
_CLOSED: Final = re.compile(
    r"(?:(?:asi|kolem|okolo|před|do)\s+)?"
    r"(?:\d{1,2}\.\s*\d{1,2}\.\s*(?P<day_year>[1-9]\d{3})"  # a day, also an impossible one
    r"|(?P<year>[1-9]\d{3})(?:\s*[/\-–]\s*(?P<second>[1-9]\d{3}|\d{2}))?)"  # a year, or two of them
)


class LivingLimits(NamedTuple):
    born_from: int  # config `privacy_born_from`
    today: date

    @property
    def born_by(self) -> date:
        """Who was surely born by this day is not living: LIVING_BIRTH_YEARS ago AND before 1 January of `born_from`,
        the stricter of the two, so `born_from` can only widen the protection."""
        return min(years_before(self.today, LIVING_BIRTH_YEARS), date(max(self.born_from - 1, 1), 12, 31))


def limits_of(config: ProjectConfig, today: date | None = None) -> LivingLimits:
    return LivingLimits(config.privacy_born_from, today or clock.now().date())


@dataclass(frozen=True)
class LifeDates:
    births: tuple[GenDate, ...] = ()  # of births and baptisms
    deaths: tuple[GenDate | None, ...] = ()  # of deaths and burials that are stated; None = without a date


def states_death(date: GenDate | None, *details: object) -> bool:
    """Whether a death or a burial says that the person died. A date nobody can interpret („?“, „prý žije“) does not,
    unless a place, an age or a cause stands with it; no date at all is no doubt."""
    return date is None or known_bounds(date) is not None or any(details)


def says_died(value: EventValue) -> bool:
    """`states_death` of the value of a death or a burial."""
    return states_death(value.date, value.place, value.age, value.cause)


def is_withheld(entity: FactBase | MediaFile | Note) -> bool:
    """`locked` is not: it only says that the entity must not be changed."""
    return entity.restriction in _WITHHELD


def may_be_living(
    dates: LifeDates,
    limits: LivingLimits,
    *,
    life: LifeStatus = LifeStatus.UNKNOWN,
    estimated_birth: int | None = None,
) -> bool:
    """`estimated_birth` (a year, from descendants) stands in only when no birth date can be interpreted and none of
    their texts holds a digit; it counts as that whole year. `about` does not widen the limits (`GenDate.bounds`)."""
    if life is not LifeStatus.UNKNOWN:
        return life is LifeStatus.LIVING
    if dates.deaths:
        latest = latest_day([d for d in dates.deaths if d is not None])
        if latest is None or not any(born_after(d, latest) for d in dates.births):
            return False
    born = latest_birth(dates.births, estimated_birth)
    return born is None or born > limits.born_by


def life_dates(facts: Iterable[AnyFact]) -> LifeDates:
    held = held_events(facts)
    return LifeDates(
        births=tuple(f.value.date for f in held if f.kind in BIRTHS and f.value.date is not None),
        deaths=tuple(
            f.value.date
            for f in held
            if f.kind in DEATHS and f.certainty is not Certainty.DISPUTED and not is_withheld(f) and says_died(f.value)
        ),
    )


def is_private(person: Person, facts: Iterable[AnyFact], limits: LivingLimits) -> bool:
    """`Person.privacy` wins, then `may_be_living`."""
    if person.privacy is not None:
        return person.privacy is PrivacyOverride.HIDE
    return may_be_living(life_dates(facts), limits, life=person.life)


def is_private_in(store: Store, person: Person, limits: LivingLimits) -> bool:
    """`is_private` with the facts from the database; they are read only for who needs them."""
    asks = person.privacy is None and person.life is LifeStatus.UNKNOWN
    return is_private(person, life_facts(store, person.id) if asks else (), limits)


def life_facts(store: Store, person: PersonId) -> tuple[AnyFact, ...]:
    """Births, baptisms, deaths and burials that are not negated."""
    rows = store.conn.execute(
        "select distinct id from fact where person = ? and negated = 0 and kind in (?, ?, ?, ?)",
        (person, *(kind.value for kind in (*BIRTHS, *DEATHS))),
    ).fetchall()
    found = (store.get(parse_id(str(id))) for (id,) in rows)
    return tuple(f for f in found if isinstance(f, EventFact))


# ---------------------------------------------------------------- a partner known only by name


def unknown_partner_may_live(couple: Couple, *, late: bool, today: date) -> bool:
    """Whether the couple has an unknown partner, named or not, who may be living. What happened to the couple decides:
    an event of the last hundred years, or only older ones; without a dated event whether the known partner is `late`
    (recent, or born so late that a younger partner may live)."""
    if len(couple.partners) != 1:
        return False
    dates = [e.date for e in couple.events if e.date is not None and e.certainty is not Certainty.DISPROVED]
    if dates:
        return any(may_be_recent(d, today=today) for d in dates)
    return late


def is_late(year: int, limits: LivingLimits) -> bool:
    """Whether the partner of somebody born in `year` may be living."""
    return year >= limits.born_from - _PARTNER_YEARS


def named_partner_may_live(store: Store, couple: Couple, limits: LivingLimits) -> bool:
    """The stricter answer for a website, which names the partner to everybody: only the age of the known partner says
    anything, and an old wedding is no excuse for somebody whose age nobody knows."""
    if couple.partner_name is None:
        return False
    year = known_birth(life_facts(store, couple.partners[0]))
    return year is None or is_late(year, limits)


# ---------------------------------------------------------------- how old


def is_recent(facts: Iterable[AnyFact], *, today: date, estimated_birth: int | None = None) -> bool:
    """A person of the last RECENT_YEARS (the export leaves out their note and cause of death): some birth or death
    date may fall within them, or nothing dates the person. `estimated_birth` stands in as in `classify`."""
    events = held_events(facts)
    birth_dates = [f.value.date for f in events if f.kind in BIRTHS and f.value.date is not None]
    death_dates = [f.value.date for f in events if f.kind in DEATHS and f.value.date is not None]
    latest: list[date | None] = []
    if birth_dates or estimated_birth is not None:
        latest.append(latest_birth(birth_dates, estimated_birth))
    if death_dates:
        latest.append(latest_day(death_dates))
    return not latest or any(_within_recent_years(day, today) for day in latest)


def may_be_recent(when: GenDate, *, today: date) -> bool:
    """Whether `when` may fall within the last RECENT_YEARS; so may a date without an upper bound, or one nobody
    interpreted."""
    return _within_recent_years(latest_day([when]), today)


def _within_recent_years(latest: date | None, today: date) -> bool:
    return latest is None or latest > years_before(today, RECENT_YEARS)


def known_birth(facts: Iterable[AnyFact]) -> int | None:
    """The year of birth a person gives to `estimate_births`: the latest their birth dates name, else the latest year of
    death (they may have died at birth). None if neither names a year, or if the birth has no upper bound.

    An uninterpreted date names a year only in a closed shape: a day, a year or two years (`1935/36`), optionally after
    asi, kolem, okolo, před or do. Any other text is open: it gives no year (see `is_open_born`); an open death is
    ignored once a birth names a year."""
    events = held_events(facts)
    if open_ended(events):
        return None
    born = _latest_year(f.value.date for f in events if f.kind in BIRTHS and f.value.date is not None)
    if born is not None:
        return born
    return _latest_year(f.value.date for f in events if f.kind in DEATHS and f.value.date is not None)


def held_events(facts: Iterable[AnyFact]) -> list[EventFact]:
    kept = (f for f in facts if isinstance(f, EventFact))
    return [f for f in kept if not f.negated and f.certainty is not Certainty.DISPROVED]


def latest_day(dates: Iterable[GenDate]) -> date | None:
    """The latest day any of `dates` allows; None if there is none or one of them has no upper bound."""
    days: list[date] = []
    for d in dates:
        bounds = known_bounds(d)
        if bounds is None or bounds.latest is None:
            return None
        days.append(bounds.latest)
    return max(days, default=None)


def latest_birth(dates: Sequence[GenDate], estimated: int | None) -> date | None:
    """`latest_day` of the birth dates; the whole estimated year where they say nothing in numbers."""
    if estimated is not None and all(known_bounds(d) is None and not any(map(str.isdigit, d.original)) for d in dates):
        return date(max(estimated, 1), 12, 31)
    return latest_day(dates)


def _latest_year(dates: Iterable[GenDate]) -> int | None:
    return max((year for d in dates for year in _named_years(d)), default=None)


def _named_years(value: GenDate) -> list[int]:
    """The years `value` names: its upper bound, else its lower one; an uninterpreted date needs a closed shape."""
    bounds = known_bounds(value)
    if bounds is not None:
        day = bounds.latest or bounds.earliest
        return [] if day is None else [day.year]
    shape = _closed_shape(value)
    if shape is None:
        return []
    if shape["day_year"]:
        return [int(shape["day_year"])]
    first, second = int(shape["year"]), shape["second"]
    if second is None:
        return [first]
    if len(second) == 4:
        return [first, int(second)]
    short = first - first % 100 + int(second)  # `1945/55`; `1999/01` turns the century
    return [first, short if short >= first else short + 100]


def _closed_shape(value: GenDate) -> re.Match[str] | None:
    return _CLOSED.fullmatch(value.original.strip().lower())


def open_ended(events: list[EventFact]) -> bool:
    """A birth date without an upper bound, or such a death date where no birth date names a year."""
    births = [f.value.date for f in events if f.kind in BIRTHS and f.value.date is not None]
    deaths = [f.value.date for f in events if f.kind in DEATHS and f.value.date is not None]
    named = any(_named_years(d) for d in births)
    return any(_unbounded(d) for d in (births if named else births + deaths))


def _unbounded(value: GenDate) -> bool:
    bounds = known_bounds(value)
    return _closed_shape(value) is None if bounds is None else bounds.latest is None


def born_after(birth: GenDate, death: date) -> bool:
    bounds = known_bounds(birth)
    return bounds is not None and bounds.earliest is not None and bounds.earliest > death


def years_before(day: date, years: int) -> date:
    """The same day `years` earlier; 29 February falls back to the 28th."""
    year = day.year - years
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)
