"""GEDCOM date and age texts to `GenDate` / `Age` and back; parsing never fails, unknown text is only kept."""

import re
from datetime import time
from typing import Final

from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import AgeQualifier, Calendar, DateModifier, DateQuality
from rodokmen.model.values import Age

_MONTHS: Final = tuple(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])
# months and words of Brother's Keeper in Czech (from `ged_import.py`); seasons stay uninterpreted
_CZ_MONTHS: Final = tuple(
    [
        "LEDEN",
        "ÚNOR",
        "BŘEZEN",
        "DUBEN",
        "KVĚTEN",
        "ČERVEN",
        "ČERVENEC",
        "SRPEN",
        "ZÁŘÍ",
        "ŘÍJEN",
        "LISTOPAD",
        "PROSINEC",
    ]
)
_CZ_WORDS: Final = {"ASI": "ABT", "OKOLO": "ABT", "PŘED": "BEF", "PO": "AFT", "MEZI": "BET", "A": "AND"}
_MONTH_NUMBERS: Final = {name: i for names in (_MONTHS, _CZ_MONTHS) for i, name in enumerate(names, 1)}

_QUALITY_WORDS: Final = {
    DateQuality.ABOUT: "ABT",
    DateQuality.CALCULATED: "CAL",
    DateQuality.ESTIMATED: "EST",
}
_QUALITIES: Final = {word: quality for quality, word in _QUALITY_WORDS.items()}
_CALENDARS: Final = {
    "@#DGREGORIAN@": Calendar.GREGORIAN,
    "GREGORIAN": Calendar.GREGORIAN,
    "@#DJULIAN@": Calendar.JULIAN,
    "JULIAN": Calendar.JULIAN,
}
_JULIAN_WORD: Final = {GedcomVersion.V551: "@#DJULIAN@", GedcomVersion.V7: "JULIAN"}

# the first form that matches decides; each of its groups must be a single date
_FORMS: Final = tuple(
    (re.compile(pattern), modifier)
    for pattern, modifier in (
        (r"BET (.+) AND (.+)", DateModifier.BETWEEN),
        (r"(.+) NEBO (.+)", DateModifier.BETWEEN),
        (r"FROM (.+) TO (.+)", DateModifier.FROM_TO),
        (r"(?:BEF|TO) (.+)", DateModifier.BEFORE),
        (r"(?:AFT|FROM) (.+)", DateModifier.AFTER),
        (r"(.+)", DateModifier.EXACT),
    )
)
_INT: Final = re.compile(r"INT\s+(.*)", re.IGNORECASE | re.DOTALL)
_POINT: Final = re.compile(
    rf"(?:(?P<calendar>{'|'.join(_CALENDARS)}) ?)?"
    r"(?:(?:(?P<day>[0-9]{1,2}) )?(?P<month>[^\W\d_]+) )?"
    r"(?P<year>[0-9]{3,4})(?:/(?P<dual>[0-9]{4}|[0-9]{2}))?"
)
_NUMERIC: Final = re.compile(r"(?P<day>[0-9]{1,2})\. ?(?P<month>[0-9]{1,2})\. ?(?P<year>[0-9]{3,4})")
_TIME: Final = re.compile(r"\s*([0-9]{1,2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]+))?)?Z?\s*")

_LAST_DUAL_MONTH: Final = 3  # where a year began on 25 March, only the dates before it have two

_AGE: Final = re.compile(r"\s*(?P<bound>[<>])?(?P<parts>(?:\s*[0-9]{1,4}\s*[ymwd])+)\s*", re.IGNORECASE)
_AGE_PART: Final = re.compile(r"([0-9]+)\s*([ymwd])", re.IGNORECASE)
_AGE_BOUNDS: Final = {"<": AgeQualifier.LESS_THAN, ">": AgeQualifier.MORE_THAN}


def parse_date(value: str, time: str | None = None) -> GenDate:
    """`DATE` value (and `TIME`) as a date; `original` is the value, of a `(text)` value the text inside."""
    text = value.strip()
    if text.startswith("(") and text.endswith(")"):
        return GenDate(original=text[1:-1])
    try:
        date = _interpret(value)
    except ValueError:  # an impossible day, a range that ends before it starts, …
        date = None
    if date is None:
        return GenDate(original=value)
    clock = None if time is None else _parse_time(time)
    exact_day = date.modifier is DateModifier.EXACT and date.start is not None and date.start.day is not None
    return evolve(date, time=clock) if clock is not None and exact_day else date


def _interpret(value: str) -> GenDate | None:
    quality = DateQuality.STATED
    interpreted = _interpreted(value)
    text = " ".join((value if interpreted is None else interpreted).upper().split())
    text = " ".join(_CZ_WORDS.get(word, word) for word in text.split(" "))
    first, _, rest = text.partition(" ")
    if interpreted is not None:
        quality, forms = DateQuality.ESTIMATED, _FORMS[-1:]
    elif first in _QUALITIES:
        quality, forms, text = _QUALITIES[first], _FORMS[-1:], rest
    else:
        forms = _FORMS
    for pattern, modifier in forms:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        points = [_parse_point(group) for group in match.groups()]
        found = [point for point in points if point is not None]
        if len(found) != len(points) or len({calendar for calendar, _ in found}) != 1:
            return None
        return GenDate(
            original=value,
            modifier=modifier,
            quality=quality,
            start=found[0][1],
            end=found[1][1] if len(found) > 1 else None,
            calendar=found[0][0],
        )
    return None


def _interpreted(value: str) -> str | None:
    """The date of `INT date (phrase)`. The phrase is cut off without a regex, one needs cubic time on a long value."""
    match = _INT.fullmatch(value.strip())
    if match is None:
        return None
    date = match[1]
    if date.endswith(")") and "(" in date:
        date = date[: date.index("(")]
    return date.rstrip()


def _parse_point(text: str) -> tuple[Calendar, PartialDate] | None:
    if numeric := _NUMERIC.fullmatch(text):
        day, month, year = (int(numeric[name]) for name in ("day", "month", "year"))
        return Calendar.GREGORIAN, PartialDate(year=year, month=month, day=day)
    match = _POINT.fullmatch(text)
    if match is None or (match["month"] and match["month"] not in _MONTH_NUMBERS):
        return None
    calendar = _CALENDARS.get(match["calendar"] or "", Calendar.GREGORIAN)
    year = int(match["year"])
    if dual := match["dual"]:  # 1699/00: the Julian date of the year that the second number gives
        if match["month"] is None or _MONTH_NUMBERS[match["month"]] > _LAST_DUAL_MONTH:
            return None  # `1935/36` is one year or the other
        year += 1
        follows = int(dual) == (year if len(dual) == 4 else year % 100)
        if not follows or (match["calendar"] and calendar is not Calendar.JULIAN):
            return None
        calendar = Calendar.JULIAN
    month_number = _MONTH_NUMBERS[match["month"]] if match["month"] else None
    day_number = int(match["day"]) if match["day"] else None
    return calendar, PartialDate(year=year, month=month_number, day=day_number)


def _parse_time(text: str) -> time | None:
    match = _TIME.fullmatch(text)
    if match is None:
        return None
    hour, minute, second, fraction = match.groups()
    try:
        return time(int(hour), int(minute), int(second or 0), int((fraction or "")[:6].ljust(6, "0")))
    except ValueError:
        return None


def format_date(d: GenDate, version: GedcomVersion) -> tuple[str, str | None]:
    """The `DATE` value and the `PHRASE` (7 only). GEDCOM cannot say a quality together with a modifier: the value
    keeps the modifier and in 7 the phrase carries the original text."""
    if d.start is None:
        return ("", d.original) if version is GedcomVersion.V7 else (f"({d.original})", None)
    calendar = _JULIAN_WORD[version] if d.calendar is Calendar.JULIAN else None
    start = _format_point(d.start, calendar)
    end = "" if d.end is None else _format_point(d.end, calendar)
    match d.modifier:
        case DateModifier.EXACT:
            word = _QUALITY_WORDS.get(d.quality)
            return (f"{word} {start}" if word else start), None
        case DateModifier.BEFORE:
            value = f"BEF {start}"
        case DateModifier.AFTER:
            value = f"AFT {start}"
        case DateModifier.BETWEEN:
            value = f"BET {start} AND {end}"
        case DateModifier.FROM_TO:
            value = f"FROM {start} TO {end}"
    lost = d.quality is not DateQuality.STATED and version is GedcomVersion.V7
    return value, d.original if lost else None


def _format_point(point: PartialDate, calendar: str | None) -> str:
    day = None if point.day is None else str(point.day)
    month = None if point.month is None else _MONTHS[point.month - 1]
    return " ".join(part for part in (calendar, day, month, f"{point.year:03d}") if part)


def format_time(d: GenDate) -> str | None:
    """The `TIME` value of the date, if it has one."""
    return None if d.time is None else d.time.isoformat()


def parse_age(value: str) -> Age:
    """`25y 3m`, `< 1y`; anything else (`INFANT`, `STILLBORN`, `CHILD`, free text) has only `original`."""
    match = _AGE.fullmatch(value)
    if match is None:
        return Age(original=value)
    parts = _AGE_PART.findall(match["parts"])
    numbers = {unit.lower(): int(number) for number, unit in parts}
    if len(numbers) != len(parts):  # a unit twice
        return Age(original=value)
    return Age(
        original=value,
        years=numbers.get("y"),
        months=numbers.get("m"),
        weeks=numbers.get("w"),
        days=numbers.get("d"),
        qualifier=_AGE_BOUNDS.get(match["bound"] or "", AgeQualifier.EXACT),
    )


def format_age(a: Age) -> str | None:
    """The `AGE` value; None without numbers. GEDCOM has no word for "about", so only the numbers are written."""
    units = ((a.years, "y"), (a.months, "m"), (a.weeks, "w"), (a.days, "d"))
    parts = [f"{number}{unit}" for number, unit in units if number is not None]
    if not parts:
        return None
    bound = next((sign for sign, qualifier in _AGE_BOUNDS.items() if qualifier is a.qualifier), None)
    return " ".join([bound, *parts] if bound else parts)
