import pytest

from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.dates_cs import format_cs, parse_cs
from rodokmen.model.enums import Calendar, DateModifier, DateQuality


@pytest.mark.parametrize(
    "text",
    [
        "10. 4. 1900",
        "4/1900",
        "1900",
        "asi 1754",
        "vypočteno 1754",
        "před 16. 10. 1781",
        "po 1781",
        "mezi 1780 a 1782",
        "1780–1782",
        "asi před 1781 (?)",
        "1600 (jul.)",
    ],
)
def test_cs_round_trip(text: str) -> None:
    d = parse_cs(text)
    assert d.start is not None and d.original == text
    assert format_cs(d) == text


def test_parse_shapes():
    d = parse_cs("asi před 1781 (?)")
    assert d.quality is DateQuality.ABOUT and d.modifier is DateModifier.BEFORE and d.uncertain_reading
    assert parse_cs("1600 (jul.)").calendar is Calendar.JULIAN
    assert parse_cs("vypočteno 1754").quality is DateQuality.CALCULATED


def test_format_estimated_like_about():
    d = GenDate(original="x", quality=DateQuality.ESTIMATED, start=PartialDate(year=1754))
    assert format_cs(d) == "asi 1754"


def test_format_unparsed_is_original():
    assert format_cs(GenDate(original="v zimě")) == "v zimě"


def test_parse_unknown_keeps_text():
    d = parse_cs("v neděli po sv. Havlu 1781")
    assert d.start is None and d.original == "v neděli po sv. Havlu 1781"


def test_parse_impossible_date_is_unparsed():
    assert parse_cs("30. 2. 1900").start is None


@pytest.mark.parametrize("text", ["0", "0/1900", "1. 1. 0", "mezi 0 a 5"])
def test_parse_out_of_range_year_is_unparsed(text: str) -> None:
    d = parse_cs(text)
    assert d.start is None and d.original == text
    assert d.bounds() is None
