import random
from datetime import time
from time import perf_counter

import pytest

from rodokmen.gedcom.dates import format_age, format_date, format_time, parse_age, parse_date
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import AgeQualifier, Calendar, DateModifier, DateQuality
from rodokmen.model.values import Age


def P(year: int, month: int | None = None, day: int | None = None) -> PartialDate:
    return PartialDate(year=year, month=month, day=day)


def D(
    start: PartialDate,
    end: PartialDate | None = None,
    modifier: DateModifier = DateModifier.EXACT,
    quality: DateQuality = DateQuality.STATED,
    calendar: Calendar = Calendar.GREGORIAN,
) -> GenDate:
    return GenDate(original="", start=start, end=end, modifier=modifier, quality=quality, calendar=calendar)


BETWEEN, FROM_TO = DateModifier.BETWEEN, DateModifier.FROM_TO
BEFORE, AFTER = DateModifier.BEFORE, DateModifier.AFTER
ABOUT, JULIAN = DateQuality.ABOUT, Calendar.JULIAN

INTERPRETED: list[tuple[str, GenDate]] = [
    ("6 MAY 1996", D(P(1996, 5, 6))),
    ("6 may 1996", D(P(1996, 5, 6))),
    ("MAY 1996", D(P(1996, 5))),
    ("1996", D(P(1996))),
    ("ABT 1754", D(P(1754), quality=ABOUT)),
    ("CAL 1754", D(P(1754), quality=DateQuality.CALCULATED)),
    ("EST MAR 1754", D(P(1754, 3), quality=DateQuality.ESTIMATED)),
    ("BEF 12 JAN 1800", D(P(1800, 1, 12), modifier=BEFORE)),
    ("AFT 1800", D(P(1800), modifier=AFTER)),
    ("BET 1880 AND 1882", D(P(1880), P(1882), BETWEEN)),
    ("FROM 1900 TO 1910", D(P(1900), P(1910), FROM_TO)),
    ("FROM 1900", D(P(1900), modifier=AFTER)),
    ("TO 1910", D(P(1910), modifier=BEFORE)),
    ("@#DJULIAN@ 29 FEB 1700", D(P(1700, 2, 29), calendar=JULIAN)),
    ("JULIAN 29 FEB 1700", D(P(1700, 2, 29), calendar=JULIAN)),
    ("@#DGREGORIAN@ 1 MAR 1700", D(P(1700, 3, 1))),
    ("GREGORIAN 1 MAR 1700", D(P(1700, 3, 1))),
    ("BET @#DJULIAN@ 1700 AND @#DJULIAN@ 1702", D(P(1700), P(1702), BETWEEN, calendar=JULIAN)),
    ("FROM JULIAN 1700 TO JULIAN 1702", D(P(1700), P(1702), FROM_TO, calendar=JULIAN)),
    ("ABT JULIAN 1650", D(P(1650), quality=ABOUT, calendar=JULIAN)),
    ("11 FEB 1699/00", D(P(1700, 2, 11), calendar=JULIAN)),
    ("11 FEB 1699/1700", D(P(1700, 2, 11), calendar=JULIAN)),
    ("@#DJULIAN@ FEB 1701/02", D(P(1702, 2), calendar=JULIAN)),
    ("INT 1900 (asi v zimě)", D(P(1900), quality=DateQuality.ESTIMATED)),
    ("INT 3 MAY 1900 (na svátek (snad))", D(P(1900, 5, 3), quality=DateQuality.ESTIMATED)),
    ("SRPEN 1945", D(P(1945, 8))),
    ("3 únor 1945", D(P(1945, 2, 3))),
    ("1926 NEBO 1927", D(P(1926), P(1927), BETWEEN)),
    ("ASI 1930", D(P(1930), quality=ABOUT)),
    ("OKOLO 1930", D(P(1930), quality=ABOUT)),
    ("PŘED 1930", D(P(1930), modifier=BEFORE)),
    ("PO 1930", D(P(1930), modifier=AFTER)),
    ("MEZI 1930 A 1932", D(P(1930), P(1932), BETWEEN)),
    ("11.11.1934", D(P(1934, 11, 11))),
    ("1. 2. 1934", D(P(1934, 2, 1))),
    ("  12   JAN  1800 ", D(P(1800, 1, 12))),
]

UNINTERPRETED = [
    "nesmysl",
    "",
    "PODZIM 1951",
    "31 FEB 1900",
    "29 FEB 1700",
    "1.13.1900",
    "BET 1900 AND 1800",
    "BET 1900",
    "FROM 1900 TO",
    "1927 NEBO 1926",
    "ABT BET 1900 AND 1901",
    "ABT BEF 1900",
    "INT BEF 1900 (x)",
    "@#DHEBREW@ 1 TSH 5600",
    "FRENCH_R 1 VEND 8",
    "1900 B.C.",
    "44 BCE",
    "BET JULIAN 1700 AND 1702",
    "@#DGREGORIAN@ 11 FEB 1699/00",
    "11 FEB 1699/01",
    "11 APR 1699/00",  # the two years differ only until 25 March
    "DEC 1699/00",
    "1935/36",  # one year or the other, nobody can say which
    "11 FEB 1699/1701",
    "9999/00",
    "12 1900",
]


@pytest.mark.parametrize(("value", "expected"), INTERPRETED)
def test_parse_date(value: str, expected: GenDate) -> None:
    assert parse_date(value) == evolve(expected, original=value)


@pytest.mark.parametrize("value", UNINTERPRETED)
def test_uninterpreted_date_keeps_only_text(value: str) -> None:
    assert parse_date(value) == GenDate(original=value)


@pytest.mark.parametrize("version", GedcomVersion)
@pytest.mark.parametrize("value", [v for v, _ in INTERPRETED] + ["5 MAR 812", "BEF JULIAN 4 OCT 1582"])
def test_round_trip(value: str, version: GedcomVersion) -> None:
    d = parse_date(value)
    assert d.start is not None
    text, phrase = format_date(d, version)
    assert phrase is None
    assert evolve(parse_date(text), original=d.original) == d


def test_format_uses_calendar_of_version() -> None:
    d = parse_date("BET JULIAN 3 JAN 1700 AND JULIAN 1702")
    assert format_date(d, GedcomVersion.V7)[0] == "BET JULIAN 3 JAN 1700 AND JULIAN 1702"
    assert format_date(d, GedcomVersion.V551)[0] == "BET @#DJULIAN@ 3 JAN 1700 AND @#DJULIAN@ 1702"


@pytest.mark.parametrize("text", ["PODZIM 1951", "kdysi (snad)", "(x) nebo (y)", "a) (b", " mezery ", ""])
def test_uninterpreted_text_survives(text: str) -> None:
    d = GenDate(original=text)
    assert format_date(d, GedcomVersion.V7) == ("", text)
    value, phrase = format_date(d, GedcomVersion.V551)
    assert (value, phrase) == (f"({text})", None)
    assert parse_date(value) == d


def test_quality_with_modifier_goes_to_phrase() -> None:
    d = GenDate(original="věk 25", start=P(1776), modifier=BEFORE, quality=DateQuality.CALCULATED)
    assert format_date(d, GedcomVersion.V7) == ("BEF 1776", "věk 25")
    assert format_date(d, GedcomVersion.V551) == ("BEF 1776", None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10:30", time(10, 30)),
        ("7:05:09", time(7, 5, 9)),
        ("23:59:59.5Z", time(23, 59, 59, 500000)),
        ("25:00", None),
        ("ráno", None),
    ],
)
def test_time(text: str, expected: time | None) -> None:
    d = parse_date("6 MAY 1996", text)
    assert d.start == P(1996, 5, 6) and d.time == expected


def test_time_round_trip_and_only_on_exact_day() -> None:
    d = parse_date("6 MAY 1996", "04:07:00.25")
    written = format_time(d)
    assert written == "04:07:00.250000" and parse_date("6 MAY 1996", written) == d
    assert format_date(d, GedcomVersion.V7)[0] == "6 MAY 1996"
    for value in ("MAY 1996", "BEF 6 MAY 1996", "nesmysl"):
        assert format_time(parse_date(value, "04:07")) is None


def test_parse_date_never_raises() -> None:
    fragments = [
        "ABT",
        "CAL",
        "EST",
        "BEF",
        "AFT",
        "BET",
        "AND",
        "FROM",
        "TO",
        "INT",
        "NEBO",
        "ASI",
        "MEZI",
        "A",
        "JULIAN",
        "@#DJULIAN@",
        "@#DGREGORIAN@",
        "@#D",
        "JAN",
        "FEB",
        "SRPEN",
        "PODZIM",
        "0",
        "00",
        "1",
        "29",
        "31",
        "99",
        "1700",
        "9999",
        "0000",
        "10000",
        "1699/00",
        "9999/00",
        "/",
        ".",
        "(",
        ")",
        "-",
        ":",
        "Z",
        "ß",
        "\ud800",
        "²",
        "١",
        "\n",
        "B.C.",
        "9" * 5000,
    ]
    rng = random.Random(7)
    for _ in range(4000):
        value = "".join(rng.choice(fragments) + rng.choice(["", " "]) for _ in range(rng.randint(0, 7)))
        time_text = rng.choice([None, value, "10:00", "99:99"])
        assert parse_date(value, time_text).original in (value, value.strip()[1:-1])
        assert parse_age(value).original == value


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("25y 3m", Age(original="", years=25, months=3)),
        ("25y3m4d", Age(original="", years=25, months=3, days=4)),
        ("2w", Age(original="", weeks=2)),
        ("< 1y", Age(original="", years=1, qualifier=AgeQualifier.LESS_THAN)),
        ("> 70Y", Age(original="", years=70, qualifier=AgeQualifier.MORE_THAN)),
        ("INFANT", Age(original="")),
        ("STILLBORN", Age(original="")),
        ("CHILD", Age(original="")),
        ("25", Age(original="")),
        ("1y 2y", Age(original="")),
        ("<", Age(original="")),
        ("starý", Age(original="")),
    ],
)
def test_parse_age(value: str, expected: Age) -> None:
    assert parse_age(value) == evolve(expected, original=value)


@pytest.mark.parametrize("value", ["25y 3m", "25y 3m 2w 4d", "0d", "< 1y", "> 70y"])
def test_age_round_trip(value: str) -> None:
    assert format_age(parse_age(value)) == value


def test_format_age_without_numbers_or_about() -> None:
    assert format_age(parse_age("INFANT")) is None
    assert format_age(Age(original="asi 40", years=40, qualifier=AgeQualifier.ABOUT)) == "40y"


@pytest.mark.parametrize("value", ["INT 1" + " " * 4000 + "x", "INT " + "(" * 4000 + "x"], ids=["spaces", "brackets"])
def test_long_interpreted_date_is_read_quickly(value: str) -> None:
    started = perf_counter()
    assert parse_date(value).original == value
    assert perf_counter() - started < 1
