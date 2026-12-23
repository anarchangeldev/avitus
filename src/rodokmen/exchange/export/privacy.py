"""Privacy classes of the GEDCOM export (plan 7, decision 12): the rules of the old `ged_export.py`, decided on days.

Who may be living says `rules.privacy`, common to everything; here the dead are divided into public and protected.

Only facts that are neither negated nor disproved count, all of them and not only the preferred one; where they
disagree or a date is doubtful, the more protected answer wins. A year before FIRST_YEAR makes its date open-ended.
Birth is BIRTH or BAPTISM, death is DEATH or BURIAL. A person without a birth date can be dated by their
descendants: see `known_birth` and `estimate_births`.
"""

from collections.abc import Collection, Iterable, Mapping
from datetime import date
from enum import StrEnum
from heapq import heapify, heappop, heappush
from typing import Final

from rodokmen.model.conclusions import Person
from rodokmen.model.enums import LifeStatus, PrivacyOverride
from rodokmen.model.ids import PersonId
from rodokmen.queries.facts import AnyFact
from rodokmen.rules.privacy import (
    DEATHS,
    LivingLimits,
    born_after,
    held_events,
    known_birth,
    latest_birth,
    latest_day,
    life_dates,
    may_be_living,
    open_ended,
    years_before,
)

PROTECT_DEATH_YEARS: Final = 30  # died less than this ago: protected
GENERATION_YEARS: Final = 20  # a parent is estimated this much older than the child; low, so on the safe side


class ExportPrivacy(StrEnum):
    PUBLIC = "public"
    LIVING = "living"
    PROTECTED = "protected"


def classify(
    person: Person, facts: Iterable[AnyFact], *, today: date, born_from: int, estimated_birth: int | None = None
) -> ExportPrivacy:
    """The class of `person` with its `facts`.

    `Person.privacy` wins (`hide` -> living, `publish` -> public), then the common rule `may_be_living`; the rest is
    about the dead. A dated death decides by PROTECT_DEATH_YEARS. It protects too when it is uninterpreted or
    open-ended, or when a birth can only be after it (the dates contradict each other). Without a dated death the
    person has to be born long ago (`LivingLimits.born_by`), else they are protected.

    `estimated_birth` (a year, from `estimate_births`) stands in as in `may_be_living`.
    """
    if person.privacy is not None:
        return ExportPrivacy.LIVING if person.privacy is PrivacyOverride.HIDE else ExportPrivacy.PUBLIC
    held, limits = held_events(facts), LivingLimits(born_from, today)
    dates = life_dates(held)
    if may_be_living(dates, limits, life=person.life, estimated_birth=estimated_birth):
        return ExportPrivacy.LIVING
    deaths = [f.value.date for f in held if f.kind in DEATHS and f.value.date is not None]  # also a disputed one
    if deaths:
        latest = latest_day(deaths)
        cutoff = years_before(today, PROTECT_DEATH_YEARS)
        doubtful = latest is None or latest > cutoff or any(born_after(d, latest) for d in dates.births)
        return ExportPrivacy.PROTECTED if doubtful else ExportPrivacy.PUBLIC
    born = latest_birth(dates.births, estimated_birth)
    return ExportPrivacy.PUBLIC if born is not None and born <= limits.born_by else ExportPrivacy.PROTECTED


def is_open_born(person: Person, facts: Iterable[AnyFact]) -> bool:
    """Whether `person` may be born recently though no year says so. Their undated ancestors get no estimate
    (`estimate_births`, whose caller has to ask this about everyone in `parents`). True for:

    - a birth date without an upper bound (`after X`, or an uninterpreted text of no closed shape, see `known_birth`),
    - such a death date where no birth names a year,
    - `life = living` or `privacy = hide` without any year.

    Another undated person is not counted: that would hide deep ancestors because of one side child nobody has dated."""
    events = held_events(facts)
    hidden = person.life is LifeStatus.LIVING or person.privacy is PrivacyOverride.HIDE
    return open_ended(events) or (hidden and known_birth(facts) is None)


def estimate_births(
    born: Mapping[PersonId, int], parents: Iterable[tuple[PersonId, PersonId]], *, open_born: Collection[PersonId]
) -> Mapping[PersonId, int]:
    """Estimated years of birth of the ancestors missing in `born`: the latest `year - GENERATION_YEARS * generations`
    over all their lines of descendants, each line ending at its first person with a year. `parents` are
    (parent, child) pairs; the caller passes the links it believes (preferred, not disproved, biological, as in the
    old tool).

    `open_born` (`is_open_born`, asked about everyone in `parents`) outweighs any year: these people and their ancestors
    up to the first one with a year get no estimate. People with a year, or with no dated descendant, are not in the
    result.
    """
    parents_of: dict[PersonId, list[PersonId]] = {}
    for parent, child in parents:
        parents_of.setdefault(child, []).append(parent)
    unknown = set(open_born)
    pending = list(unknown)
    while pending:
        for parent in parents_of.get(pending.pop(), ()):
            if parent not in born and parent not in unknown:
                unknown.add(parent)
                pending.append(parent)
    estimates: dict[PersonId, int] = {}
    latest_first = [(-year, person) for person, year in born.items() if person not in unknown]
    heapify(latest_first)
    while latest_first:  # the first year to reach a parent is the highest; settled once, so a cycle ends
        negated_year, child = heappop(latest_first)
        for parent in parents_of.get(child, ()):
            if parent not in born and parent not in unknown and parent not in estimates:
                estimates[parent] = -negated_year - GENERATION_YEARS
                heappush(latest_first, (-estimates[parent], parent))
    return estimates
