"""Czech text form of GenDate: `format_cs` for the web and listings, `parse_cs` for what it produces."""

import re

from pydantic import ValidationError

from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Calendar, DateModifier, DateQuality

_PART = (
    r"(?:(?P<{s}d>\d{{1,2}})\. (?P<{s}m>\d{{1,2}})\. (?P<{s}y>\d{{1,4}})"
    r"|(?P<{s}m2>\d{{1,2}})/(?P<{s}y2>\d{{1,4}})"
    r"|(?P<{s}y3>\d{{1,4}}))"
)
_TEXT = re.compile(
    r"^(?P<quality>asi |vypočteno )?"
    rf"(?:(?P<before>před )|(?P<after>po )|(?P<between>mezi )|)"
    rf"{_PART.format(s='a')}"
    rf"(?:(?P<sep> a |–){_PART.format(s='b')})?"
    r"(?P<unsure> \(\?\))?(?P<julian> \(jul\.\))?$"
)


def _fmt(p: PartialDate) -> str:
    if p.day is not None:
        return f"{p.day}. {p.month}. {p.year}"
    if p.month is not None:
        return f"{p.month}/{p.year}"
    return str(p.year)


def format_cs(d: GenDate) -> str:
    if d.start is None:
        return d.original
    prefix = {DateQuality.ABOUT: "asi ", DateQuality.ESTIMATED: "asi ", DateQuality.CALCULATED: "vypočteno "}.get(
        d.quality, ""
    )
    start = _fmt(d.start)
    match d.modifier:
        case DateModifier.EXACT:
            body = start
        case DateModifier.BEFORE:
            body = f"před {start}"
        case DateModifier.AFTER:
            body = f"po {start}"
        case DateModifier.BETWEEN | DateModifier.FROM_TO:
            assert d.end is not None  # guaranteed by the GenDate validator
            end = _fmt(d.end)
            body = f"mezi {start} a {end}" if d.modifier is DateModifier.BETWEEN else f"{start}–{end}"
    suffix = (" (?)" if d.uncertain_reading else "") + (" (jul.)" if d.calendar is Calendar.JULIAN else "")
    return prefix + body + suffix


def _part(m: re.Match[str], s: str) -> PartialDate:
    g = m.groupdict()
    if g[f"{s}d"]:
        return PartialDate(year=int(g[f"{s}y"]), month=int(g[f"{s}m"]), day=int(g[f"{s}d"]))
    if g[f"{s}m2"]:
        return PartialDate(year=int(g[f"{s}y2"]), month=int(g[f"{s}m2"]))
    return PartialDate(year=int(g[f"{s}y3"]))


def parse_cs(text: str) -> GenDate:
    """Read the forms `format_cs` produces; anything else becomes an uninterpreted date keeping `text`."""
    unparsed = GenDate(original=text)
    m = _TEXT.match(text)
    if m is None:
        return unparsed
    two = m["sep"] is not None
    if m["before"] or m["after"]:
        modifier = DateModifier.BEFORE if m["before"] else DateModifier.AFTER
        valid = not two
    elif m["between"]:
        modifier, valid = DateModifier.BETWEEN, m["sep"] == " a "
    elif two:
        modifier, valid = DateModifier.FROM_TO, m["sep"] == "–"
    else:
        modifier, valid = DateModifier.EXACT, True
    return _build(text, m, modifier) if valid else unparsed


def _build(text: str, m: re.Match[str], modifier: DateModifier) -> GenDate:
    try:
        return GenDate(
            original=text,
            modifier=modifier,
            quality={"asi ": DateQuality.ABOUT, "vypočteno ": DateQuality.CALCULATED}.get(
                m["quality"] or "", DateQuality.STATED
            ),
            start=_part(m, "a"),
            end=_part(m, "b") if m["sep"] else None,
            calendar=Calendar.JULIAN if m["julian"] else Calendar.GREGORIAN,
            uncertain_reading=bool(m["unsure"]),
        )
    except (ValidationError, ValueError):
        return GenDate(original=text)
