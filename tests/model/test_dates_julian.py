from datetime import date

import pytest
from pydantic import ValidationError

from rodokmen.model.calendars import is_valid, month_length, to_gregorian
from rodokmen.model.dates import DateBounds, GenDate, PartialDate
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Calendar, DateModifier


def julian(start: PartialDate, end: PartialDate | None = None) -> GenDate:
    modifier = DateModifier.EXACT if end is None else DateModifier.BETWEEN
    return GenDate(original="x", start=start, end=end, modifier=modifier, calendar=Calendar.JULIAN)


def test_julian_leap_day_1700_is_valid():
    d = julian(PartialDate(year=1700, month=2, day=29))
    assert d.bounds() == DateBounds(earliest=date(1700, 3, 11), latest=date(1700, 3, 11))


def test_gregorian_leap_day_1700_fails():
    with pytest.raises(ValidationError):
        GenDate(original="29. 2. 1700", start=PartialDate(year=1700, month=2, day=29))


def test_partial_date_still_rejects_30_february():
    with pytest.raises(ValidationError):
        PartialDate(year=1704, month=2, day=30)


def test_julian_year_bounds_are_converted():
    assert julian(PartialDate(year=1582)).bounds() == DateBounds(earliest=date(1582, 1, 11), latest=date(1583, 1, 10))


def test_julian_month_ends_on_its_julian_last_day():
    assert julian(PartialDate(year=1700, month=2)).bounds() == DateBounds(
        earliest=date(1700, 2, 11), latest=date(1700, 3, 11)
    )


def test_both_ends_of_a_range_are_validated_in_its_calendar():
    ok, leap = PartialDate(year=1699), PartialDate(year=1700, month=2, day=29)
    assert julian(ok, leap).bounds() == DateBounds(earliest=date(1699, 1, 11), latest=date(1700, 3, 11))
    for start, end in ((leap, PartialDate(year=1701)), (ok, leap)):
        with pytest.raises(ValidationError):
            GenDate(original="x", modifier=DateModifier.FROM_TO, start=start, end=end)


def test_inverted_julian_range_is_rejected():
    with pytest.raises(ValidationError):
        julian(PartialDate(year=1700, month=3, day=1), PartialDate(year=1700, month=2, day=29))


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (PartialDate(year=1, month=1, day=1), date.min),
        (PartialDate(year=9999, month=12, day=31), date.max),
    ],
)
def test_julian_bounds_clamp_at_the_edges_of_date(day: PartialDate, expected: date):
    assert julian(day).bounds() == DateBounds(earliest=expected, latest=expected)


def test_julian_full_day_sorts_as_gregorian():
    j = julian(PartialDate(year=1700, month=2, day=29))  # 11 March
    g = GenDate(original="x", start=PartialDate(year=1700, month=3, day=5))
    same_day = GenDate(original="x", start=PartialDate(year=1700, month=3, day=11))
    assert g.sort_key() < j.sort_key() == same_day.sort_key()


def test_julian_partial_date_sorts_by_its_components():
    assert julian(PartialDate(year=1700)).sort_key() == (0, 1700, 0, 0)
    assert julian(PartialDate(year=1700, month=2)).sort_key() == (0, 1700, 2, 0)


def test_calendar_functions():
    assert month_length(Calendar.JULIAN, 1900, 2) == 29
    assert month_length(Calendar.GREGORIAN, 1900, 2) == 28
    assert to_gregorian(Calendar.GREGORIAN, 1700, 3, 1) == date(1700, 3, 1)
    assert to_gregorian(Calendar.JULIAN, 1582, 10, 5) == date(1582, 10, 15)
    assert not any(is_valid(Calendar.JULIAN, *ymd) for ymd in ((0, 1, 1), (10000, 1, 1), (1700, 13, 1), (1700, 1, 0)))


def test_czech_text_form_follows_the_calendar():
    assert parse_cs("29. 2. 1700 (jul.)").bounds() is not None
    assert parse_cs("29. 2. 1700") == GenDate(original="29. 2. 1700")
