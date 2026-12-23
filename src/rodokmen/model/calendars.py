"""Julian and Gregorian calendar arithmetic; a Julian day is converted to proleptic Gregorian."""

import calendar
from datetime import date
from typing import Final

from rodokmen.model.enums import Calendar

_JDN_OF_ORDINAL_ZERO: Final = 1721425  # Julian day number of the day before `date.min`


def month_length(cal: Calendar, y: int, m: int) -> int:
    if cal is Calendar.JULIAN:
        y = 2000 if y % 4 == 0 else 2001  # a leap and a common year with the same month lengths
    return calendar.monthrange(y, m)[1]


def is_valid(cal: Calendar, y: int, m: int, d: int) -> bool:
    return 1 <= y <= date.max.year and 1 <= m <= 12 and 1 <= d <= month_length(cal, y, m)


def to_gregorian(cal: Calendar, y: int, m: int, d: int) -> date:
    """Gregorian day of a valid date; a Julian day outside the range of `date` is clamped to its edge."""
    if cal is Calendar.GREGORIAN:
        return date(y, m, d)
    a = (14 - m) // 12  # January and February count as months of the previous year
    years, months = y + 4800 - a, m + 12 * a - 3
    jdn = d + (153 * months + 2) // 5 + 365 * years + years // 4 - 32083
    return date.fromordinal(min(max(jdn - _JDN_OF_ORDINAL_ZERO, 1), date.max.toordinal()))
