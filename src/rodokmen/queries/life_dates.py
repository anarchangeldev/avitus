"""Days of births and deaths with the reserve their dates need, and what no reading of them allows."""

from datetime import date, timedelta

from rodokmen.errors import RodokmenError
from rodokmen.model.conclusions import EventFact
from rodokmen.model.dates import DateBounds, GenDate
from rodokmen.model.enums import DateModifier, DateQuality, FactKind
from rodokmen.model.ids import FactId, PersonId
from rodokmen.queries.facts import preferred_fact
from rodokmen.storage.store import Store

PREGNANCY_DAYS = 300
CHILDHOOD_DAYS = 12 * 365
_VAGUE_DAYS = 5 * 365
LONGEST_LIFE_DAYS = 111 * 365
LAST_CHILD_DAYS = 51 * 366
_BETWEEN_CHILDREN_DAYS = 210


def months_apart(one: DateBounds, other: DateBounds) -> bool:
    """More than two days and less than seven months, however the dates are read."""
    if one.earliest is None or one.latest is None or other.earliest is None or other.latest is None:
        return False
    nearest = max(other.earliest - one.latest, one.earliest - other.latest)
    farthest = max(other.latest - one.earliest, one.latest - other.earliest)
    return nearest > timedelta(days=2) and farthest < timedelta(days=_BETWEEN_CHILDREN_DAYS)


def event_days(store: Store, person: str, kind: FactKind) -> tuple[FactId, DateBounds] | None:
    """The preferred birth or death and its days: a day „before“ which something happened is not one of them, and
    an approximate or calculated date may be some years off."""
    try:
        fact = preferred_fact(store, PersonId(person), kind)
    except RodokmenError:  # a broken file is reported by the integrity rules
        return None
    days = days_of(fact.value.date) if isinstance(fact, EventFact) else None
    return None if fact is None or days is None else (fact.id, days)


def days_of(when: GenDate | None) -> DateBounds | None:
    bounds = None if when is None else when.bounds()
    if when is None or bounds is None:
        return None
    slack = timedelta(days=0 if when.quality is DateQuality.STATED else _VAGUE_DAYS)
    earliest = None if bounds.earliest is None else bounds.earliest - slack
    latest = None if bounds.latest is None else bounds.latest + slack
    if when.modifier is DateModifier.BEFORE and latest is not None:
        latest -= timedelta(days=1)
    return DateBounds(earliest=earliest, latest=latest)


def before(first: date | None, second: date | None, wait: timedelta) -> bool:
    """`first` came more than `wait` before `second` (a negative wait: less than that after it)."""
    return first is not None and second is not None and second - first > wait
