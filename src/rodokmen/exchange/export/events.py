"""The parts every event shares: date, place, age and cause, in the words of one GEDCOM version."""

from collections.abc import Iterable
from typing import Final

from rodokmen.exchange.export.nodes import line, notes, text
from rodokmen.exchange.export.places import PlaceWriter, bounds_of
from rodokmen.gedcom.dates import format_age, format_date, format_time
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import DateModifier, DateQuality
from rodokmen.model.values import Age, PlaceRef

_UNCERTAIN_DATE: Final = "datum čteno nejistě"
_UNCERTAIN_PLACE: Final = "místo čteno nejistě"
_SUB_LOCATION: Final = "upřesnění místa"


class EventWriter:
    def __init__(self, places: PlaceWriter, version: GedcomVersion) -> None:
        self._places = places
        self._version = version

    def details(
        self,
        *,
        date: GenDate | None = None,
        period: Period | None = None,
        place: PlaceRef | None = None,
        age: Age | None = None,
        cause: str | None = None,
    ) -> tuple[GedNode, ...]:
        """`DATE`, `PLAC`, `ADDR`, `AGE`, `CAUS` and the notes on what GEDCOM has no line for."""
        out: list[GedNode] = []
        remarks: list[str] = []
        if date is not None:
            out += self._date(date, remarks)
        elif period is not None:
            out += self._period(period, remarks)
        if place is not None:
            out += self._places.nodes(place, bounds_of(date, period))
            remarks += [_UNCERTAIN_PLACE] if place.uncertain else []
            remarks += [f"{_SUB_LOCATION}: {place.sub_location}"] if place.sub_location else []
        if age is not None:
            out += self._age(age, remarks)
        if cause:
            out.append(text("CAUS", cause))
        return (*out, *notes(remarks))

    def excluded_period(self, date: GenDate) -> tuple[GedNode, ...]:
        """`DATE` of a `NO` in 7: the time in which the event did not happen."""
        if date.start is None:
            return self._date(date, [])
        first = None if date.modifier is DateModifier.BEFORE else date.start
        last = None if date.modifier is DateModifier.AFTER else date.end or date.start
        phrase = [line("PHRASE", date.original)] if date.quality is not DateQuality.STATED else []
        return (line("DATE", _from_to(first, last, date, date, self._version), *phrase),)

    def _date(self, date: GenDate, remarks: list[str]) -> tuple[GedNode, ...]:
        if date.uncertain_reading:
            remarks.append(_UNCERTAIN_DATE)
        inside: list[GedNode] = []
        if (time := format_time(date)) is not None:
            if self._version is GedcomVersion.V7:
                inside.append(line("TIME", time))
            else:
                remarks.append(f"čas: {time}")
        return date_line(date, self._version, *inside)

    def _period(self, period: Period, remarks: list[str]) -> tuple[GedNode, ...]:
        start, end = period.start, period.end
        known = [d for d in (start, end) if d is not None]
        if not known:
            return ()
        original = " – ".join("" if d is None else d.original for d in (start, end)).strip()
        if any(d.start is None for d in known):
            return self._date(GenDate(original=original), [])
        first = start.start if start is not None else None
        last = (end.end or end.start) if end is not None else None
        value = _from_to(first, last, start, end, self._version)
        exact = all(d.modifier is DateModifier.EXACT and d.quality is DateQuality.STATED for d in known)
        if exact:
            return (line("DATE", value),)
        if self._version is GedcomVersion.V7:
            return (line("DATE", value, line("PHRASE", original)),)
        remarks.append(f"období: {original}")
        return (line("DATE", value),)

    def _age(self, age: Age, remarks: list[str]) -> tuple[GedNode, ...]:
        if self._version is GedcomVersion.V551 and age.weeks is not None:  # 5.5.1 has no weeks
            age = evolve(age, weeks=None, days=(age.days or 0) + 7 * age.weeks)
        if (value := format_age(age)) is not None:
            return (line("AGE", value),)
        if age.original.strip():
            remarks.append(f"věk: {age.original}")
        return ()


def says_when_or_where(details: Iterable[GedNode]) -> bool:
    """Whether `EventWriter.details` wrote a `DATE` or a `PLAC`; an event without them needs a „Y“: it happened. A date
    in the model is not enough, one without any words gives no line."""
    return any(node.tag in ("DATE", "PLAC") for node in details)


def date_line(date: GenDate, version: GedcomVersion, *inside: GedNode) -> tuple[GedNode, ...]:
    """`DATE` with its `PHRASE`; also a date nobody could interpret keeps its words."""
    if date.start is None and not date.original.strip():
        return ()
    value, phrase = format_date(date, version)
    return (line("DATE", value, *inside, *([line("PHRASE", phrase)] if phrase else [])),)


def _from_to(
    first: PartialDate | None,
    last: PartialDate | None,
    of_first: GenDate | None,
    of_last: GenDate | None,
    version: GedcomVersion,
) -> str:
    """`FROM x TO y`, or one half of it; each date in its own calendar."""
    parts: list[str] = []
    for word, point, date in (("FROM", first, of_first), ("TO", last, of_last)):
        if point is not None and date is not None:
            single = GenDate(original=date.original, start=point, calendar=date.calendar)
            parts.append(f"{word} {format_date(single, version)[0]}")
    return " ".join(parts)
