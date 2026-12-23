"""The one rule on who may be living, and who is private on the website. All people and dates are invented."""

import re
from datetime import date
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, Fact, Person
from rodokmen.model.dates import GenDate
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, FactKind, LifeStatus, PrivacyOverride, Restriction
from rodokmen.model.values import Age, PlaceRef
from rodokmen.rules.privacy import LivingLimits, is_private, is_private_in
from tests.factories import evidence_chain, fact, person
from tests.project import make_project, open_store

LIMITS = LivingLimits(born_from=1915, today=date(2026, 12, 20))
BIRTH, BAPTISM, DEATH, BURIAL = FactKind.BIRTH, FactKind.BAPTISM, FactKind.DEATH, FactKind.BURIAL
OLD_LIFE = {LifeStatus.DECEASED: "zemrel", LifeStatus.LIVING: "zije", LifeStatus.UNKNOWN: "nevime"}


def old_zije(stav: str, birth_text: str | None) -> bool:
    """Port of the old `export_skill.zije`: state `zije`, or state `nevime` without a birth year or born from
    1915 (the year is the first four digits of the date text)."""
    if stav != "nevime":
        return stav == "zije"
    m = re.search(r"\d{4}", birth_text or "")
    year = int(m[0]) if m else None
    return year is None or year >= 1915


def with_life(life: LifeStatus, privacy: PrivacyOverride | None = None) -> Person:
    return evolve(person("os-0001"), life=life, privacy=privacy)


def on(kind: FactKind, when: str | None, **more: object) -> Fact:
    value = EventValue(date=parse_cs(when) if when is not None else None)
    return evolve(fact(kind, "tv-000900", "os-0001"), value=value, **more)


def hidden(*facts: Fact, limits: LivingLimits = LIMITS) -> bool:
    return is_private(with_life(LifeStatus.UNKNOWN), facts, limits)


@pytest.mark.parametrize("life", list(LifeStatus))
@pytest.mark.parametrize("birth_text", [None, "asi 1820", "12. 3. 1914", "1915", "před 1950"])
def test_privacy_matches_old_rule(life: LifeStatus, birth_text: str | None) -> None:
    facts = [on(BIRTH, birth_text)] if birth_text else []
    assert is_private(with_life(life), facts, LIMITS) == old_zije(OLD_LIFE[life], birth_text)


@pytest.mark.parametrize("life", list(LifeStatus))
@pytest.mark.parametrize("year", [None, "1800", "1990"])
def test_manual_exception_wins(life: LifeStatus, year: str | None) -> None:
    facts = [on(BIRTH, year)]
    assert is_private(with_life(life, PrivacyOverride.HIDE), facts, LIMITS) is True
    assert is_private(with_life(life, PrivacyOverride.PUBLISH), facts, LIMITS) is False


def test_threshold_comes_from_config_and_never_goes_under_a_hundred_years() -> None:
    assert hidden(on(BIRTH, "1920")) is True
    assert hidden(on(BIRTH, "1920"), limits=LIMITS._replace(born_from=1925)) is False
    assert hidden(on(BIRTH, "1940"), limits=LIMITS._replace(born_from=1950)) is True


@pytest.mark.parametrize("kind", [DEATH, BURIAL])
@pytest.mark.parametrize("when", [None, "1980"])
def test_a_stated_death_is_enough_also_without_a_date(kind: FactKind, when: str | None) -> None:
    assert hidden(on(kind, when)) is False
    assert hidden(on(BIRTH, "1950"), on(kind, when)) is False


@pytest.mark.parametrize("kind", [DEATH, BURIAL])
@pytest.mark.parametrize("words", ["?", "nezjištěno, prý žije", "za války"])
def test_a_death_that_says_only_an_unreadable_date_is_not_stated(kind: FactKind, words: str) -> None:
    unread = EventValue(date=GenDate(original=words))
    assert hidden(on(BIRTH, "1950"), evolve(on(kind, None), value=unread)) is True
    assert hidden(on(BIRTH, "1850"), evolve(on(kind, None), value=unread)) is False
    assert hidden(on(BIRTH, "1950"), evolve(on(kind, None), value=unread), on(DEATH, "1980")) is False
    for more in ({"place": PlaceRef(original="Testov")}, {"cause": "stáří"}, {"age": Age(original="30 let", years=30)}):
        assert hidden(on(BIRTH, "1950"), evolve(on(kind, None), value=evolve(unread, **more))) is False


@pytest.mark.parametrize(
    "more",
    [
        {"negated": True},
        {"certainty": Certainty.DISPROVED},
        {"certainty": Certainty.DISPUTED},
        {"restriction": Restriction.PRIVACY},
        {"restriction": Restriction.CONFIDENTIAL},
    ],
)
@pytest.mark.parametrize("when", [None, "1980"])
def test_a_death_that_proves_nothing(more: dict[str, object], when: str | None) -> None:
    assert hidden(on(BIRTH, "1950"), on(DEATH, when, **more)) is True


def test_a_locked_death_counts() -> None:
    assert hidden(on(DEATH, None, restriction=Restriction.LOCKED)) is False


def test_a_death_before_the_birth_proves_nothing() -> None:
    assert hidden(on(BIRTH, "1950"), on(DEATH, "1890")) is True
    assert hidden(on(BIRTH, "1850"), on(DEATH, "1805")) is False  # born long ago anyway


def test_the_latest_birth_decides_not_the_preferred_one() -> None:
    assert hidden(on(BIRTH, "1900", preferred=True), on(BIRTH, "1950")) is True
    assert hidden(on(BIRTH, "mezi 1910 a 1920")) is True
    assert hidden(on(BIRTH, "po 1800")) is True


def test_baptism_stands_in_for_a_birth() -> None:
    assert hidden(on(BAPTISM, "1850")) is False
    assert hidden(on(BIRTH, "1900"), on(BAPTISM, "1950")) is True
    unread = evolve(on(BIRTH, None), value=EventValue(date=GenDate(original="kdysi")))
    assert hidden(unread, on(BAPTISM, "1850")) is True


def test_facts_from_the_database(tmp_path: Path) -> None:
    unknown = with_life(LifeStatus.UNKNOWN)
    project = make_project(tmp_path, unknown, *evidence_chain("os-0001"), on(DEATH, None))
    with open_store(project) as store:
        assert is_private_in(store, unknown, LIMITS) is False
        assert is_private_in(store, with_life(LifeStatus.LIVING), LIMITS) is True
