"""Privacy classes of the GEDCOM export (plan 7, decision 12). All people and dates are invented."""

from collections.abc import Mapping
from datetime import date

import pytest

from rodokmen.exchange.export.privacy import (
    ExportPrivacy,
    classify,
    estimate_births,
    is_open_born,
)
from rodokmen.model.conclusions import EventFact, EventValue, Person
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Certainty, DateModifier, DateQuality, FactKind, LifeStatus, PrivacyOverride, Sex
from rodokmen.model.ids import FactId, PersonId, RecordId
from rodokmen.model.refs import EvidenceRef
from rodokmen.rules.privacy import is_recent, known_birth
from tests.factories import attr

TODAY = date(2026, 12, 20)
BIRTH, BAPTISM, DEATH, BURIAL = FactKind.BIRTH, FactKind.BAPTISM, FactKind.DEATH, FactKind.BURIAL
PUBLIC, LIVING, PROTECTED = ExportPrivacy.PUBLIC, ExportPrivacy.LIVING, ExportPrivacy.PROTECTED


def someone(life: LifeStatus = LifeStatus.UNKNOWN, privacy: PrivacyOverride | None = None) -> Person:
    return Person(id=PersonId("os-0001"), sex=Sex.F, life=life, privacy=privacy, attribution=attr())


def on(
    year: int, month: int | None = None, day: int | None = None, modifier: DateModifier = DateModifier.EXACT
) -> GenDate:
    return GenDate(original="d", modifier=modifier, start=PartialDate(year=year, month=month, day=day))


def span(first: int, last: int) -> GenDate:
    return GenDate(
        original="d", modifier=DateModifier.BETWEEN, start=PartialDate(year=first), end=PartialDate(year=last)
    )


def fact(
    kind: FactKind,
    when: GenDate | None = None,
    *,
    certainty: Certainty = Certainty.DOCUMENTED,
    negated: bool = False,
    preferred: bool = False,
) -> EventFact:
    return EventFact.model_validate(
        {
            "id": FactId("tv-000001"),
            "kind": kind,
            "person": PersonId("os-0001"),
            "certainty": certainty,
            "negated": negated,
            "preferred": preferred,
            "evidence": (EvidenceRef(record=RecordId("ci-000001")),),
            "value": EventValue(date=when),
            "attribution": attr(),
        }
    )


def cls(*facts: EventFact, life: LifeStatus = LifeStatus.UNKNOWN, born_from: int = 1930) -> ExportPrivacy:
    """`born_from=1930` is above the 100-year limit of TODAY, so only the age rule decides unless a test says else."""
    return classify(someone(life), facts, today=TODAY, born_from=born_from)


@pytest.mark.parametrize(
    ("born", "expected"),
    [
        (on(1926, 12, 19), PUBLIC),  # a day more than 100 years
        (on(1926, 12, 20), PUBLIC),  # exactly 100 years
        (on(1926, 12, 21), LIVING),
        (on(1926), LIVING),  # year only: may be 31 December
        (on(1925), PUBLIC),
        (on(1900, modifier=DateModifier.BEFORE), PUBLIC),
        (on(1900, modifier=DateModifier.AFTER), LIVING),
        (span(1890, 1900), PUBLIC),
        (span(1920, 1930), LIVING),
        (GenDate(original="kolem jara"), LIVING),
        (None, LIVING),
    ],
)
def test_without_death_the_age_decides(born: GenDate | None, expected: ExportPrivacy):
    assert classify(someone(), [fact(BIRTH, born)], today=TODAY, born_from=1927) is expected


@pytest.mark.parametrize(
    ("died", "expected"),
    [
        (on(1996, 12, 19), PUBLIC),
        (on(1996, 12, 20), PUBLIC),  # exactly 30 years
        (on(1996, 12, 21), PROTECTED),
        (on(1996), PROTECTED),
        (on(1995), PUBLIC),
        (on(1900, modifier=DateModifier.BEFORE), PUBLIC),
        (on(1900, modifier=DateModifier.AFTER), PROTECTED),
        (GenDate(original="za války"), PROTECTED),
    ],
)
@pytest.mark.parametrize("kind", [DEATH, BURIAL])
def test_dated_death_or_burial(kind: FactKind, died: GenDate, expected: ExportPrivacy):
    assert cls(fact(BIRTH, on(1900)), fact(kind, died)) is expected


def test_no_facts():
    assert cls() is LIVING
    assert cls(life=LifeStatus.DECEASED) is PROTECTED


def test_death_without_date_follows_the_birth():
    assert cls(fact(BIRTH, on(1900)), fact(DEATH)) is PUBLIC
    assert cls(fact(BIRTH, on(1900)), life=LifeStatus.DECEASED) is PUBLIC
    assert cls(fact(BIRTH, on(1950)), fact(DEATH)) is PROTECTED
    assert cls(fact(DEATH)) is PROTECTED


def test_old_death_without_birth_is_public():
    assert cls(fact(DEATH, on(1890))) is PUBLIC


def test_baptism_stands_in_for_birth():
    assert cls(fact(BAPTISM, on(1900))) is PUBLIC
    assert cls(fact(BAPTISM, on(1950))) is LIVING


def test_conflicting_years_take_the_more_protected():
    assert cls(fact(BIRTH, on(1900), preferred=True), fact(BIRTH, on(1950))) is LIVING
    assert cls(fact(BIRTH, on(1900)), fact(BAPTISM, on(1950))) is LIVING
    assert cls(fact(DEATH, on(1950), preferred=True), fact(BURIAL, on(2010))) is PROTECTED
    assert cls(fact(DEATH, on(1950)), fact(DEATH, GenDate(original="?"))) is PROTECTED


def test_birth_after_death_is_a_conflict():
    # such a death proves nothing, so they may be living; who is surely dead stays protected
    assert cls(fact(BIRTH, on(1950)), fact(DEATH, on(1890))) is LIVING
    assert cls(fact(BIRTH, on(1950)), fact(DEATH, on(1890)), life=LifeStatus.DECEASED) is PROTECTED
    assert cls(fact(BIRTH, on(1850)), fact(DEATH, on(1805))) is PROTECTED
    assert cls(fact(BAPTISM, on(1950)), fact(DEATH, on(1950, 3, 1))) is PUBLIC  # same year: no conflict


@pytest.mark.parametrize(("certainty", "negated"), [(Certainty.DISPROVED, False), (Certainty.DOCUMENTED, True)])
def test_disproved_and_negated_facts_do_not_count(certainty: Certainty, negated: bool):
    young = fact(BIRTH, on(1950), certainty=certainty, negated=negated)
    death = fact(DEATH, on(1900), certainty=certainty, negated=negated)
    assert cls(fact(BIRTH, on(1900)), young) is PUBLIC
    assert cls(death) is LIVING


def test_disputed_death_proves_nothing_but_still_protects():
    late = fact(DEATH, on(2010), certainty=Certainty.DISPUTED)
    assert cls(late) is LIVING
    assert cls(fact(BIRTH, on(1900)), late) is PROTECTED
    assert cls(late, life=LifeStatus.DECEASED) is PROTECTED


def test_life_living_wins_over_facts():
    assert cls(fact(BIRTH, on(1800)), fact(DEATH, on(1850)), life=LifeStatus.LIVING) is LIVING


@pytest.mark.parametrize("life", list(LifeStatus))
def test_manual_override(life: LifeStatus):
    hidden = someone(life, PrivacyOverride.HIDE)
    published = someone(life, PrivacyOverride.PUBLISH)
    assert classify(hidden, [fact(DEATH, on(1800))], today=TODAY, born_from=1915) is LIVING
    assert classify(published, [], today=TODAY, born_from=1915) is PUBLIC


def test_born_from_is_the_stricter_of_the_two_limits():
    born_1920 = [fact(BIRTH, on(1920))]
    assert classify(someone(), born_1920, today=TODAY, born_from=1915) is LIVING
    assert classify(someone(), born_1920, today=TODAY, born_from=1921) is PUBLIC
    assert classify(someone(), [fact(BIRTH, on(1914, 12, 31))], today=TODAY, born_from=1915) is PUBLIC
    assert classify(someone(), [fact(BIRTH, on(1915, 1, 1))], today=TODAY, born_from=1915) is LIVING
    # a later `born_from` never loosens the 100-year rule
    assert classify(someone(), [fact(BIRTH, on(1927))], today=TODAY, born_from=2000) is LIVING
    # a dated death is decided by the 30-year rule alone
    assert classify(someone(), [*born_1920, fact(DEATH, on(1921))], today=TODAY, born_from=1915) is PUBLIC


def test_leap_day_today():
    died = fact(DEATH, on(1998, 3, 1))
    assert classify(someone(), [died], today=date(2028, 2, 29), born_from=1915) is PROTECTED


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        ([], True),
        ([fact(DEATH)], True),
        ([fact(DEATH, on(1926, 12, 19))], False),
        ([fact(DEATH, on(1926, 12, 20))], False),
        ([fact(DEATH, on(1926, 12, 21))], True),
        ([fact(BIRTH, on(1850)), fact(DEATH, on(1930))], True),
        ([fact(BIRTH, on(1850)), fact(DEATH)], False),
        ([fact(BAPTISM, on(1930))], True),
        ([fact(BURIAL, on(1900))], False),
        ([fact(BIRTH, on(1850)), fact(DEATH, GenDate(original="?"))], True),
        ([fact(DEATH, on(1900, modifier=DateModifier.AFTER))], True),
        ([fact(DEATH, on(1900)), fact(DEATH, on(1990), certainty=Certainty.DISPROVED)], False),
    ],
)
def test_is_recent(facts: list[EventFact], expected: bool):
    assert is_recent(facts, today=TODAY) is expected


def estimated(
    year: int | None, *facts: EventFact, life: LifeStatus = LifeStatus.DECEASED, born_from: int = 1930
) -> ExportPrivacy:
    return classify(someone(life), facts, today=TODAY, born_from=born_from, estimated_birth=year)


@pytest.mark.parametrize("life", [LifeStatus.DECEASED, LifeStatus.UNKNOWN])
def test_old_estimate_makes_an_undated_person_public(life: LifeStatus):
    assert estimated(1850, life=life) is PUBLIC
    assert estimated(1850, fact(DEATH), life=life) is PUBLIC
    assert estimated(1850, fact(BIRTH, GenDate(original="?")), life=life) is PUBLIC


def test_recent_estimate_keeps_the_protection():
    assert estimated(1950) is PROTECTED
    assert estimated(1950, life=LifeStatus.UNKNOWN) is LIVING
    assert estimated(1926) is PROTECTED  # a year only: may be 31 December, less than 100 years ago
    assert estimated(1925) is PUBLIC
    assert estimated(1920, born_from=1915) is PROTECTED
    assert estimated(None) is PROTECTED


def test_estimate_never_replaces_a_dated_fact_or_a_manual_choice():
    assert estimated(1800, fact(BIRTH, on(1950))) is PROTECTED
    assert estimated(1800, fact(BAPTISM, on(1900, modifier=DateModifier.AFTER))) is PROTECTED
    assert estimated(1800, fact(DEATH, on(2010))) is PROTECTED
    assert estimated(1800, life=LifeStatus.LIVING) is LIVING


@pytest.mark.parametrize(
    ("year", "facts", "expected"),
    [
        (1850, [], False),
        (1850, [fact(DEATH)], False),
        (1850, [fact(BIRTH, GenDate(original="?"))], False),
        (1950, [], True),
        (1850, [fact(BIRTH, on(1950))], True),
        (1850, [fact(DEATH, on(2000))], True),
        (1850, [fact(DEATH, GenDate(original="?"))], True),
    ],
)
def test_is_recent_with_an_estimate(year: int, facts: list[EventFact], expected: bool):
    assert is_recent(facts, today=TODAY, estimated_birth=year) is expected


def test_known_birth():
    assert known_birth([fact(BIRTH, on(1900)), fact(BAPTISM, on(1902)), fact(DEATH, on(1990))]) == 1902
    assert known_birth([fact(BIRTH, on(1900, modifier=DateModifier.BEFORE))]) == 1900
    assert known_birth([fact(DEATH, on(1900))]) == 1900  # may have died at birth
    assert known_birth([fact(BIRTH, GenDate(original="?")), fact(DEATH)]) is None
    assert known_birth([fact(BIRTH, on(1900), certainty=Certainty.DISPROVED)]) is None


A, B, C, D, E = (PersonId(f"os-000{i}") for i in range(1, 6))


def estimates(
    born: dict[PersonId, int], parents: list[tuple[PersonId, PersonId]], open_born: tuple[PersonId, ...] = ()
) -> Mapping[PersonId, int]:
    return estimate_births(born, parents, open_born=open_born)


def test_estimate_three_generations_above_a_dated_descendant():
    assert estimates({A: 1900}, [(B, A), (C, B), (D, C)]) == {B: 1880, C: 1860, D: 1840}


def test_estimate_takes_the_latest_over_all_branches():
    # C has a dated child D and, through the undated B, a later born grandchild A
    assert estimates({A: 1990, D: 1800}, [(B, A), (C, B), (C, D)]) == {B: 1970, C: 1950}
    assert estimates({A: 1900, B: 1910}, [(C, A), (C, B)]) == {C: 1890}
    assert estimates({A: 1900, B: 1910}, [(C, B), (C, A)]) == {C: 1890}


def test_later_line_beats_a_nearer_child_known_only_by_death():
    born = known_birth([fact(DEATH, on(1940))])
    assert born == 1940
    assert estimates({D: born, A: 1970}, [(C, D), (C, B), (B, A)]) == {B: 1950, C: 1930}


def test_a_branch_stops_at_its_first_dated_person():
    assert estimates({A: 1990, B: 1800}, [(B, A), (C, B)]) == {C: 1780}


def test_estimate_leaves_dated_and_unconnected_people_alone():
    assert estimates({A: 1900, B: 1700}, [(B, A), (C, B), (D, E)]) == {C: 1680}


def test_estimate_ends_on_a_cycle():
    assert estimates({A: 1900}, [(B, A), (C, B), (B, C), (A, C)]) == {C: 1860, B: 1880}
    assert estimates({}, [(B, C), (C, B)]) == {}
    assert estimates({}, [(B, C), (C, B)], open_born=(C,)) == {}


def test_open_born_descendant_leaves_the_whole_undated_line_without_an_estimate():
    # A is born "after" something; D is an older sibling line of B
    parents = [(B, A), (C, B), (C, D)]
    assert estimates({D: 1800}, parents, open_born=(A,)) == {}
    # a year given to the same person does not overrule the doubt
    assert estimates({A: 1700, D: 1800}, parents, open_born=(A,)) == {}


def test_open_born_line_stops_at_a_dated_ancestor():
    assert estimates({B: 1800}, [(B, A), (C, B)], open_born=(A,)) == {C: 1780}


def test_open_ended_birth_gives_no_year():
    after = fact(BIRTH, on(1900, modifier=DateModifier.AFTER))
    assert known_birth([after]) is None
    assert known_birth([after, fact(BAPTISM, on(1902)), fact(DEATH, on(1950))]) is None
    assert known_birth([fact(DEATH, on(1950, modifier=DateModifier.AFTER))]) is None
    assert known_birth([fact(BIRTH, on(1900)), fact(DEATH, on(1950, modifier=DateModifier.AFTER))]) == 1900


@pytest.mark.parametrize(
    ("facts", "life", "expected"),
    [
        ([fact(BIRTH, on(1900, modifier=DateModifier.AFTER))], LifeStatus.DECEASED, True),
        ([fact(DEATH, on(1900, modifier=DateModifier.AFTER))], LifeStatus.UNKNOWN, True),
        ([fact(BIRTH, on(1900, modifier=DateModifier.AFTER), negated=True)], LifeStatus.UNKNOWN, False),
        ([], LifeStatus.LIVING, True),
        ([fact(BIRTH, on(1990))], LifeStatus.LIVING, False),
        ([], LifeStatus.UNKNOWN, False),
        ([fact(BIRTH, on(1900, modifier=DateModifier.BEFORE))], LifeStatus.UNKNOWN, False),
    ],
)
def test_is_open_born(facts: list[EventFact], life: LifeStatus, expected: bool):
    assert is_open_born(someone(life), facts) is expected


def text(original: str) -> GenDate:
    return GenDate(original=original)


@pytest.mark.parametrize("original", ["1935/36", "asi 1935/1936", "31. 2. 1935"])
def test_year_in_an_uninterpreted_birth_is_not_replaced_by_the_estimate(original: str):
    born = [fact(BIRTH, text(original))]
    assert estimated(1890, *born) is PROTECTED
    assert estimated(1890, *born, life=LifeStatus.UNKNOWN) is LIVING
    assert is_recent(born, today=TODAY, estimated_birth=1890) is True


def test_known_birth_reads_the_latest_year_of_an_uninterpreted_date():
    assert known_birth([fact(BIRTH, text("1949/1950")), fact(DEATH, on(1980))]) == 1950
    assert known_birth([fact(DEATH, text("1950/1951"))]) == 1951
    assert known_birth([fact(BIRTH, text("č. 123456"))]) is None


def test_about_does_not_widen_the_limits():
    about = GenDate(original="d", quality=DateQuality.ABOUT, start=PartialDate(year=1925))
    assert cls(fact(BIRTH, about)) is PUBLIC


@pytest.mark.parametrize(
    ("original", "year"),
    [
        ("1900", 1900),
        ("asi 1900", 1900),
        ("Kolem 1900", 1900),
        ("okolo 1900", 1900),
        (" před 1900 ", 1900),
        ("do 1900", 1900),
        ("1935/36", 1936),
        ("1935/1936", 1936),
        ("1935-1936", 1936),
        ("1935–1936", 1936),
        ("1945/55", 1955),
        ("1999/01", 2001),
        ("asi 1935/1936", 1936),
        ("31. 2. 1935", 1935),
        ("31.2.1935", 1935),
    ],
)
def test_closed_shapes_of_an_uninterpreted_date(original: str, year: int):
    for kind in (BIRTH, DEATH):
        assert known_birth([fact(kind, text(original))]) == year
        assert is_open_born(someone(), [fact(kind, text(original))]) is False


@pytest.mark.parametrize(
    "original",
    [
        "po roce 1940",
        "po r. 1900",
        "někdy po 1900",
        "nejdříve 1900",
        "1900 nebo později",
        "1900–",
        "1900-",
        "od 1900",
        "asi po 1900",
        "1949 nebo 1950",
        "193?",
        "30. léta 20. století",
        "1.1.35",
        "kolem jara",
        "?",
    ],
)
def test_any_other_uninterpreted_date_is_open(original: str):
    for kind in (BIRTH, DEATH):
        assert known_birth([fact(kind, text(original))]) is None
        assert is_open_born(someone(), [fact(kind, text(original))]) is True
    assert is_open_born(someone(), [fact(BIRTH, text(original)), fact(DEATH, on(1900))]) is True
    # a death nobody can read says nothing once a birth names the year
    assert known_birth([fact(BIRTH, on(1850)), fact(DEATH, text(original))]) == 1850


@pytest.mark.parametrize("original", ["193?", "30. léta 20. století", "1.1.35", "po roce 1940"])
def test_estimate_does_not_replace_a_birth_text_with_a_digit(original: str):
    born = [fact(BIRTH, text(original))]
    assert estimated(1850, *born) is PROTECTED
    assert estimated(1850, *born, life=LifeStatus.UNKNOWN) is LIVING
    assert is_recent(born, today=TODAY, estimated_birth=1850) is True


@pytest.mark.parametrize(
    ("facts", "expected"), [([], True), ([fact(BIRTH, on(1990))], False), ([fact(DEATH, on(1990))], False)]
)
def test_hidden_person_without_a_year_is_open_born(facts: list[EventFact], expected: bool):
    assert is_open_born(someone(privacy=PrivacyOverride.HIDE), facts) is expected


@pytest.mark.parametrize("kind", [BIRTH, BAPTISM, DEATH, BURIAL])
@pytest.mark.parametrize(
    "when",
    [
        on(35, 1, 1),  # `1 JAN 35` of a foreign tree means 1935
        on(999),
        on(35, modifier=DateModifier.BEFORE),
        span(35, 1850),
        GenDate(original="d", modifier=DateModifier.FROM_TO, start=PartialDate(year=30), end=PartialDate(year=35)),
        GenDate(original="0035"),
    ],
)
def test_year_below_1000_is_no_year(kind: FactKind, when: GenDate):
    odd = fact(kind, when)
    assert cls(odd, life=LifeStatus.DECEASED) is PROTECTED
    assert cls(odd) is not PUBLIC
    assert estimated(1850, odd) is PROTECTED
    assert known_birth([odd]) is None
    assert is_open_born(someone(), [odd]) is True
    assert is_recent([odd], today=TODAY, estimated_birth=1850) is True


def test_year_below_1000_beside_a_usable_one():
    assert cls(fact(BIRTH, on(1850)), fact(DEATH, on(35))) is PROTECTED  # nobody knows when they died
    assert cls(fact(BIRTH, on(1850)), fact(BAPTISM, on(35))) is LIVING
    assert known_birth([fact(BIRTH, on(1850)), fact(DEATH, on(35))]) == 1850
    assert cls(fact(BIRTH, on(1000))) is PUBLIC
