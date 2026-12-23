"""Genealogical date (typy.md chapter 3): partial dates, bounds and ordering."""

from datetime import date
from datetime import time as time_of_day  # `GenDate.time` shadows the plain name in the class body
from typing import Annotated, Final, Self

from pydantic import Field, model_validator

from rodokmen.model.base import Frozen
from rodokmen.model.calendars import is_valid, month_length, to_gregorian
from rodokmen.model.enums import Calendar, DateModifier, DateQuality
from rodokmen.model.ids import FactId, ReasoningId
from rodokmen.model.refs import EvidenceRef

FIRST_YEAR: Final = 1000  # an earlier one is a misread short year (`1 JAN 0035`), it says nothing: `known_bounds`


class PartialDate(Frozen):
    year: Annotated[int, Field(ge=1, le=9999)]  # the range of `date`
    month: int | None = None
    day: int | None = None

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.day is not None and self.month is None:
            raise ValueError("den bez měsíce")
        # ranges only: the Julian calendar has every Gregorian day, `GenDate` checks its own calendar
        if not self.is_valid_in(Calendar.JULIAN):
            raise ValueError("takové datum neexistuje")
        return self

    def is_valid_in(self, cal: Calendar) -> bool:
        month = 1 if self.month is None else self.month
        day = 1 if self.day is None else self.day
        return is_valid(cal, self.year, month, day)

    def first_day(self, cal: Calendar = Calendar.GREGORIAN) -> date:
        """First day the date can mean, as a Gregorian day."""
        month = 1 if self.month is None else self.month
        day = 1 if self.day is None else self.day
        return to_gregorian(cal, self.year, month, day)

    def last_day(self, cal: Calendar = Calendar.GREGORIAN) -> date:
        """Last day the date can mean, as a Gregorian day."""
        month = 12 if self.month is None else self.month
        day = month_length(cal, self.year, month) if self.day is None else self.day
        return to_gregorian(cal, self.year, month, day)


class DateBounds(Frozen):
    earliest: date | None
    latest: date | None


class GenDate(Frozen):
    original: str
    modifier: DateModifier = DateModifier.EXACT
    quality: DateQuality = DateQuality.STATED
    start: PartialDate | None = None  # None = text cannot be interpreted (only `original` stays)
    end: PartialDate | None = None
    calendar: Calendar = Calendar.GREGORIAN
    uncertain_reading: bool = False
    derived_from: EvidenceRef | FactId | ReasoningId | None = None
    derivation_note: str | None = None
    time: time_of_day | None = None  # local time as the source states it

    @model_validator(mode="after")
    def _ok(self) -> Self:
        two = self.modifier in (DateModifier.BETWEEN, DateModifier.FROM_TO)
        if self.start is None and (
            self.end or self.modifier is not DateModifier.EXACT or self.quality is not DateQuality.STATED
        ):
            raise ValueError("nerozluštěné datum (start=None) nemá end, modifier ani quality")
        if two != (self.end is not None):
            raise ValueError("end právě u between / from_to")
        if not all(p.is_valid_in(self.calendar) for p in (self.start, self.end) if p is not None):
            raise ValueError("takové datum v kalendáři neexistuje")
        cal = self.calendar
        if self.start is not None and self.end is not None and self.start.first_day(cal) > self.end.last_day(cal):
            raise ValueError("začátek rozsahu dat je po jeho konci")
        return self

    @model_validator(mode="after")
    def _time_ok(self) -> Self:
        if self.time is None:
            return self
        if self.time.tzinfo is not None:
            raise ValueError("čas se zapisuje bez časového pásma")
        if self.modifier is not DateModifier.EXACT or self.start is None or self.start.day is None:
            raise ValueError("čas jen u přesného data se dnem")
        return self

    def bounds(self) -> DateBounds | None:
        """Earliest and latest possible Gregorian day (a Julian date is converted); quality does not change it."""
        if self.start is None:
            return None
        start, end, cal = self.start, self.end, self.calendar
        match self.modifier:
            case DateModifier.EXACT:
                return DateBounds(earliest=start.first_day(cal), latest=start.last_day(cal))
            case DateModifier.BEFORE:
                return DateBounds(earliest=None, latest=start.last_day(cal))
            case DateModifier.AFTER:
                return DateBounds(earliest=start.first_day(cal), latest=None)
            case DateModifier.BETWEEN | DateModifier.FROM_TO:
                assert end is not None  # guaranteed by the validator
                return DateBounds(earliest=start.first_day(cal), latest=end.last_day(cal))

    def sort_key(self) -> tuple[int, int, int, int]:
        """Chronological order by `start` (a full Julian day as Gregorian), "before X" just ahead of X;
        uninterpreted dates go last."""
        if self.start is None:
            return (1, 0, 0, 0)
        year, month, day = self.start.year, self.start.month or 0, self.start.day or 0
        if self.calendar is Calendar.JULIAN and self.start.day is not None:
            converted = self.start.first_day(self.calendar)
            year, month, day = converted.year, converted.month, converted.day
        return (0, year, month, 2 * day - (self.modifier is DateModifier.BEFORE))  # odd = just ahead of that day


def has_misread_year(value: GenDate) -> bool:
    return any(point is not None and point.year < FIRST_YEAR for point in (value.start, value.end))


def known_bounds(value: GenDate) -> DateBounds | None:
    """`GenDate.bounds`, open on both sides when the date names a year before FIRST_YEAR."""
    return DateBounds(earliest=None, latest=None) if has_misread_year(value) else value.bounds()


class YearRange(Frozen):
    start: int
    end: int

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.start > self.end:
            raise ValueError("začátek rozsahu je po konci")
        return self


class Period(Frozen):
    start: GenDate | None = None
    end: GenDate | None = None
