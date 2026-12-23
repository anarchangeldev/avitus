from datetime import UTC, date, time

import pytest
from pydantic import ValidationError

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue
from rodokmen.model.dates import DateBounds, GenDate, PartialDate, Period, YearRange
from rodokmen.model.enums import DateModifier, DateQuality
from rodokmen.model.kinds import EntityKind, decode_entity, encode_entity
from tests.factories import birth


def test_partial_date_rejects_impossible():
    for kw in ({"year": 1900, "day": 3}, {"year": 1900, "month": 2, "day": 30}, {"year": 1900, "month": 13}):
        with pytest.raises(ValidationError):
            PartialDate(**kw)


def test_partial_date_first_last_day():
    assert PartialDate(year=1900, month=2).last_day() == date(1900, 2, 28)
    assert PartialDate(year=1904, month=2).last_day() == date(1904, 2, 29)
    assert PartialDate(year=1900).first_day() == date(1900, 1, 1)
    assert PartialDate(year=1900).last_day() == date(1900, 12, 31)
    assert PartialDate(year=1900, month=4, day=10).last_day() == date(1900, 4, 10)


def test_gendate_shape_rules():
    with pytest.raises(ValidationError):  # end only for between/from_to
        GenDate(original="1900", start=PartialDate(year=1900), end=PartialDate(year=1901))
    with pytest.raises(ValidationError):  # unparsed date has no modifier
        GenDate(original="v zimě", modifier=DateModifier.BEFORE)


def test_bounds():
    d = GenDate(original="2/1900", start=PartialDate(year=1900, month=2))
    assert d.bounds() == DateBounds(earliest=date(1900, 2, 1), latest=date(1900, 2, 28))
    b = GenDate(original="před 1781", modifier=DateModifier.BEFORE, start=PartialDate(year=1781))
    assert b.bounds() == DateBounds(earliest=None, latest=date(1781, 12, 31))
    a = GenDate(original="po 1781", modifier=DateModifier.AFTER, start=PartialDate(year=1781))
    assert a.bounds() == DateBounds(earliest=date(1781, 1, 1), latest=None)
    r = GenDate(
        original="mezi",
        modifier=DateModifier.BETWEEN,
        start=PartialDate(year=1780),
        end=PartialDate(year=1782, month=3),
    )
    assert r.bounds() == DateBounds(earliest=date(1780, 1, 1), latest=date(1782, 3, 31))
    assert GenDate(original="v zimě").bounds() is None


def test_sort_key_orders_partial_and_unparsed():
    ds = [
        GenDate(original="x"),
        GenDate(original="1900", start=PartialDate(year=1900)),
        GenDate(original="1899-12", start=PartialDate(year=1899, month=12)),
    ]
    assert [d.original for d in sorted(ds, key=GenDate.sort_key)] == ["1899-12", "1900", "x"]


def test_year_range_and_period():
    assert YearRange(start=1800, end=1800).end == 1800
    with pytest.raises(ValidationError):
        YearRange(start=1801, end=1800)
    assert Period().start is None


@pytest.mark.parametrize("year", [0, 10000, -5])
def test_partial_date_rejects_year_out_of_range(year: int) -> None:
    with pytest.raises(ValidationError):
        PartialDate(year=year)


def test_partial_date_rejects_zero_month_and_day() -> None:
    for kw in ({"year": 1900, "month": 0}, {"year": 1900, "month": 1, "day": 0}):
        with pytest.raises(ValidationError):
            PartialDate(**kw)


def test_partial_date_year_is_bounded() -> None:
    """A huge year must be a validation error, not an OverflowError from `date()` (hand-edited files)."""
    for year in (0, 10_000, 10**20):
        with pytest.raises(ValidationError):
            PartialDate(year=year)


@pytest.mark.parametrize("modifier", [DateModifier.BETWEEN, DateModifier.FROM_TO])
def test_inverted_range_rejected(modifier: DateModifier) -> None:
    with pytest.raises(ValidationError):
        GenDate(original="x", modifier=modifier, start=PartialDate(year=1850), end=PartialDate(year=1840))


def test_range_within_one_year_allowed() -> None:
    d = GenDate(
        original="x", modifier=DateModifier.BETWEEN, start=PartialDate(year=1850, month=5), end=PartialDate(year=1850)
    )
    assert d.bounds() == DateBounds(earliest=date(1850, 5, 1), latest=date(1850, 12, 31))


def _day(**kw: object) -> GenDate:
    return GenDate.model_validate({"original": "1. 2. 1900", "start": PartialDate(year=1900, month=2, day=1)} | kw)


def test_time_on_full_exact_date() -> None:
    assert _day(time=time(10, 30)).time == time(10, 30)
    assert _day().time is None


@pytest.mark.parametrize(
    "kw",
    [
        {"start": None},
        {"start": PartialDate(year=1900)},
        {"start": PartialDate(year=1900, month=2)},
        {"modifier": DateModifier.BEFORE},
        {"modifier": DateModifier.AFTER},
        {"modifier": DateModifier.BETWEEN, "end": PartialDate(year=1901)},
    ],
)
def test_time_needs_full_exact_date(kw: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="čas jen u přesného data se dnem"):
        _day(time=time(10, 0), **kw)


def test_time_has_no_timezone() -> None:
    for aware in (time(10, 0, tzinfo=UTC), "10:00:00+01:00"):
        with pytest.raises(ValidationError, match="bez časového pásma"):
            _day(time=aware)


def test_time_round_trips_through_entity_json() -> None:
    fact = evolve(birth("tv-000001", "os-0001"), value=EventValue(date=_day(time=time(10, 30))))
    data = encode_entity(fact)
    assert b'"time": "10:30:00"' in data
    assert decode_entity(EntityKind.FACT, data) == fact


def test_date_without_time_is_written_as_before() -> None:
    fact = evolve(birth("tv-000001", "os-0001"), value=EventValue(date=_day()))
    assert b'"time"' not in encode_entity(fact)


@pytest.mark.parametrize(("month", "day"), [(0, None), (1, 0)])
def test_first_day_does_not_mask_zero(month: int, day: int | None) -> None:
    p = PartialDate.model_construct(year=1850, month=month, day=day)  # bypasses the validator on purpose
    with pytest.raises(ValueError):
        p.first_day()
    with pytest.raises(ValueError):
        p.last_day()


def test_from_to_bounds_cover_whole_years() -> None:
    d = GenDate(
        original="1850–1852",
        modifier=DateModifier.FROM_TO,
        start=PartialDate(year=1850),
        end=PartialDate(year=1852),
    )
    assert d.bounds() == DateBounds(earliest=date(1850, 1, 1), latest=date(1852, 12, 31))


@pytest.mark.parametrize("quality", [DateQuality.ABOUT, DateQuality.CALCULATED])
def test_quality_does_not_change_bounds(quality: DateQuality) -> None:
    stated = GenDate(original="1850", start=PartialDate(year=1850))
    other = GenDate(original="1850", quality=quality, start=PartialDate(year=1850))
    assert other.bounds() == stated.bounds()


@pytest.mark.parametrize(
    "start",
    [PartialDate(year=1850), PartialDate(year=1850, month=4), PartialDate(year=1850, month=4, day=10)],
)
def test_sort_key_before_precedes_the_same_date(start: PartialDate) -> None:
    exact = GenDate(original="x", start=start)
    before = GenDate(original="před x", modifier=DateModifier.BEFORE, start=start)
    assert before.sort_key() < exact.sort_key()


def test_sort_key_before_stays_within_its_date() -> None:
    day_before = GenDate(original="x", start=PartialDate(year=1850, month=4, day=9))
    before = GenDate(original="x", modifier=DateModifier.BEFORE, start=PartialDate(year=1850, month=4, day=10))
    year_before = GenDate(original="x", start=PartialDate(year=1849, month=12, day=31))
    before_year = GenDate(original="x", modifier=DateModifier.BEFORE, start=PartialDate(year=1850))
    assert day_before.sort_key() < before.sort_key()
    assert year_before.sort_key() < before_year.sort_key()
