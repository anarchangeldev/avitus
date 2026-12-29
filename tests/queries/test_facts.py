"""Preferred fact, conflicts, display name and life years, on invented persons."""

import contextlib
from collections.abc import Callable, Iterator
from datetime import datetime
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from rodokmen import clock
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeValue, EventValue, NameValue, Person
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, DateModifier, DateQuality, FactKind, NameKind, SourceQuality
from rodokmen.model.ids import FactId, PersonId, PlaceId, RecordId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import PersonName, PlaceRef
from rodokmen.queries.facts import (
    Conflict,
    candidate_facts,
    conflicts,
    display_name,
    life_years,
    preferred_fact,
    value_key,
)
from rodokmen.storage.store import Store
from tests.factories import (
    evidence_chain,
    evidence_ref,
    fact,
    identification,
    person,
    persona,
    record,
    source,
)
from tests.project import make_project, open_store

P = PersonId("os-0001")

type Opener = Callable[..., Store]


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[Opener]:
    """A store over a new project with the entities; closed after the test."""
    stores: list[contextlib.AbstractContextManager[Store]] = []

    def build(*entities: Entity) -> Store:
        cm = open_store(make_project(tmp_path, *entities))
        stores.append(cm)
        return cm.__enter__()

    yield build
    for cm in stores:
        cm.__exit__(None, None, None)


def known(who: str = "os-0001") -> tuple[Entity, ...]:
    """A person with the evidence chain the default evidence of the factories points at."""
    return (person(who), *evidence_chain(who))


def chain_from(quality: SourceQuality, n: int) -> tuple[tuple[Entity, ...], EvidenceRef]:
    """The `n`-th evidence chain of `P`, from its own source of the given quality."""
    ref = evidence_ref("os-0001", n)
    assert ref.persona is not None
    src = evolve(source(f"zd-{n:04d}"), quality=quality)
    entities = (
        src,
        record(ref.record, src.id),
        persona(ref.persona, ref.record),
        identification(f"zt-{n:04d}", ref.persona, "os-0001"),
    )
    return entities, ref


def dated(
    kind: FactKind,
    id: str,
    year: int | None,
    who: str = "os-0001",
    *,
    quality: DateQuality = DateQuality.STATED,
    modifier: DateModifier = DateModifier.EXACT,
    certainty: Certainty = Certainty.PROBABLE,
    preferred: bool = False,
    negated: bool = False,
    evidence: tuple[EvidenceRef, ...] | None = None,
) -> Entity:
    value = EventValue()
    if year is not None:
        date = GenDate(original=str(year), start=PartialDate(year=year), quality=quality, modifier=modifier)
        value = EventValue(date=date)
    return fact(
        kind,
        id,
        who,
        value=value,
        certainty=certainty,
        preferred=preferred,
        negated=negated,
        evidence=evidence,
    )


born = partial(dated, FactKind.BIRTH)


def named(
    id: str,
    given: str | None,
    surname: str | None,
    who: str = "os-0001",
    *,
    kind: NameKind = NameKind.BIRTH,
    prefix: str | None = None,
    preferred: bool = False,
    certainty: Certainty = Certainty.PROBABLE,
) -> Entity:
    value = NameValue(name=PersonName(kind=kind, given=given, surname=surname, prefix=prefix))
    return fact(FactKind.NAME, id, who, value=value, preferred=preferred, certainty=certainty)


def preferred_id(store: Store, kind: FactKind = FactKind.BIRTH, name_kind: NameKind | None = None) -> FactId | None:
    found = preferred_fact(store, P, kind, name_kind)
    return None if found is None else found.id


def test_preferred_wins_over_certainty(opened: Opener) -> None:
    store = opened(
        *known(),
        born("tv-000001", 1801, certainty=Certainty.DOCUMENTED),
        born("tv-000002", 1802, preferred=True),
    )
    assert preferred_id(store) == FactId("tv-000002")


@pytest.mark.parametrize(
    ("lower", "higher"),
    [
        (Certainty.PROBABLE, Certainty.DOCUMENTED),
        (Certainty.FAMILY, Certainty.PROBABLE),
        (Certainty.DISPUTED, Certainty.FOREIGN_TREE),
    ],
)
def test_certainty_order(opened: Opener, lower: Certainty, higher: Certainty) -> None:
    store = opened(*known(), born("tv-000001", 1801, certainty=lower), born("tv-000002", 1802, certainty=higher))
    assert preferred_id(store) == FactId("tv-000002")


def test_family_equals_foreign_tree(opened: Opener) -> None:
    store = opened(
        *known(),
        born("tv-000001", 1801, certainty=Certainty.FOREIGN_TREE),
        born("tv-000002", 1802, certainty=Certainty.FAMILY),
    )
    assert preferred_id(store) == FactId("tv-000001")


def test_certainty_then_source_quality_then_id(opened: Opener) -> None:
    derived, from_derived = chain_from(SourceQuality.DERIVATIVE, 2)
    original, from_original = chain_from(SourceQuality.ORIGINAL, 3)
    authored, from_authored = chain_from(SourceQuality.AUTHORED, 4)
    sure = Certainty.DOCUMENTED
    store = opened(
        person("os-0001"),
        *derived,
        *original,
        *authored,
        born("tv-000001", 1801, certainty=sure, evidence=(from_derived,)),
        # the best evidence counts, not the first one
        born("tv-000002", 1802, certainty=sure, evidence=(from_authored, from_original)),
        born("tv-000003", 1803, certainty=sure, evidence=(from_original,)),
        born("tv-000004", 1804, evidence=(from_original,)),
    )
    assert preferred_id(store) == FactId("tv-000002")


def test_derivative_beats_authored(opened: Opener) -> None:
    authored, from_authored = chain_from(SourceQuality.AUTHORED, 2)
    derived, from_derived = chain_from(SourceQuality.DERIVATIVE, 3)
    store = opened(
        person("os-0001"),
        *authored,
        *derived,
        born("tv-000001", 1801, evidence=(from_authored,)),
        born("tv-000002", 1802, evidence=(from_derived,)),
    )
    assert preferred_id(store) == FactId("tv-000002")


def test_record_without_persona_counts_for_quality(opened: Opener) -> None:
    derived, from_derived = chain_from(SourceQuality.DERIVATIVE, 2)
    only_record = (evolve(source("zd-0003"), quality=SourceQuality.ORIGINAL), record("ci-000009", "zd-0003"))
    store = opened(
        person("os-0001"),
        *derived,
        *only_record,
        born("tv-000001", 1801, evidence=(from_derived,)),
        born("tv-000002", 1802, evidence=(EvidenceRef(record=RecordId("ci-000009")),)),
    )
    assert preferred_id(store) == FactId("tv-000002")


def test_disproved_and_negated_never_preferred(opened: Opener) -> None:
    store = opened(
        *known(),
        born("tv-000001", 1801, certainty=Certainty.DISPROVED, preferred=True),
        born("tv-000002", 1802, negated=True),
    )
    assert preferred_fact(store, P, FactKind.BIRTH) is None
    assert candidate_facts(store, P, FactKind.BIRTH) == ()


def test_preferred_name_by_name_kind(opened: Opener) -> None:
    store = opened(
        *known(),
        named("tv-000001", "Jan", "Dvořák", kind=NameKind.ALIAS, preferred=True),
        named("tv-000002", "Jan", "Novák"),
    )
    assert preferred_id(store, FactKind.NAME) == FactId("tv-000001")
    assert preferred_id(store, FactKind.NAME, NameKind.BIRTH) == FactId("tv-000002")
    assert preferred_id(store, FactKind.NAME, NameKind.MARRIED) is None


def test_conflict_only_for_single_kinds(opened: Opener) -> None:
    store = opened(
        *known(),
        fact(FactKind.OCCUPATION, "tv-000001", "os-0001"),
        fact(FactKind.OCCUPATION, "tv-000002", "os-0001"),
        born("tv-000003", 1801),
        born("tv-000004", 1802),
        dated(FactKind.DEATH, "tv-000005", 1870, preferred=True),
        dated(FactKind.DEATH, "tv-000006", 1871),
        dated(FactKind.DEATH, "tv-000007", 1872, certainty=Certainty.DISPROVED),
        dated(FactKind.BURIAL, "tv-000008", 1870),
        named("tv-000009", "Jan", "Novák"),
        named("tv-000010", "Jan", "Nowak"),
        named("tv-000011", "Jan", "Dvořák", kind=NameKind.ALIAS),
        named("tv-000012", "Jan", "Kovář", kind=NameKind.ALIAS),
    )
    assert conflicts(store, P) == (
        Conflict(
            kind=FactKind.NAME,
            name_kind=NameKind.BIRTH,
            facts=(FactId("tv-000009"), FactId("tv-000010")),
            preferred=None,
        ),
        Conflict(
            kind=FactKind.BIRTH,
            name_kind=None,
            facts=(FactId("tv-000003"), FactId("tv-000004")),
            preferred=None,
        ),
        Conflict(
            kind=FactKind.DEATH,
            name_kind=None,
            facts=(FactId("tv-000005"), FactId("tv-000006")),
            preferred=FactId("tv-000005"),
        ),
    )


def test_agreeing_sources_are_no_conflict(opened: Opener) -> None:
    other, from_other = chain_from(SourceQuality.DERIVATIVE, 2)
    store = opened(
        *known(),
        *other,
        born("tv-000001", 1801),
        born("tv-000002", 1801, evidence=(from_other,)),
        named("tv-000003", "Jan", "Novák"),
        named("tv-000004", "Jan", "Novák"),
    )
    assert conflicts(store, P) == ()


def test_conflict_lists_all_candidates(opened: Opener) -> None:
    store = opened(*known(), born("tv-000001", 1801), born("tv-000002", 1801), born("tv-000003", 1802))
    (conflict,) = conflicts(store, P)
    assert conflict.facts == (FactId("tv-000001"), FactId("tv-000002"), FactId("tv-000003"))


def event_key(date: GenDate | None = None, where: PlaceRef | None = None) -> object:
    made = fact(FactKind.BIRTH, "tv-000001", "os-0001", value=EventValue(date=date, place=where))
    return value_key(made)


def exact(original: str, year: int = 1801) -> GenDate:
    return GenDate(original=original, start=PartialDate(year=year))


def test_event_value_key() -> None:
    village = PlaceId("mi-0001")
    assert event_key(exact("1801")) == event_key(exact("r. 1801"))
    assert event_key(exact("1801")) != event_key(exact("1802", 1802))
    before = GenDate(original="před 1801", start=PartialDate(year=1801), modifier=DateModifier.BEFORE)
    assert event_key(exact("1801")) != event_key(before)
    assert event_key(GenDate(original="na jaře")) == event_key(GenDate(original="na jaře"))
    assert event_key(GenDate(original="na jaře")) != event_key(GenDate(original="v zimě"))
    assert event_key(GenDate(original="na jaře")) != event_key(None)
    known_place = PlaceRef(place=village, original="Testov")
    assert event_key(where=known_place) == event_key(where=PlaceRef(place=village, original="Testow"))
    assert event_key(where=known_place) != event_key(where=PlaceRef(place=PlaceId("mi-0002")))
    assert event_key(where=PlaceRef(original="Testov")) != event_key(where=PlaceRef(original="Lhota"))
    assert event_key(where=PlaceRef(original="Testov")) != event_key(where=None)


def name_key(name: PersonName) -> object:
    return value_key(fact(FactKind.NAME, "tv-000001", "os-0001", value=NameValue(name=name)))


def test_name_value_key() -> None:
    plain = PersonName(given="Jan", surname="Novák")
    assert name_key(plain) == name_key(PersonName(given="Jan", surname="Novák", surname_id=SurnameId("pj-0001")))
    assert name_key(plain) != name_key(PersonName(given="Jan", surname="Nowak"))
    assert name_key(plain) != name_key(PersonName(given="Jan", surname="Novák", prefix="z"))
    assert name_key(plain) != name_key(PersonName(given="Jan", surname="Novák", kind=NameKind.ALIAS))


def attribute_key(value: AttributeValue) -> object:
    return value_key(fact(FactKind.RESIDENCE, "tv-000001", "os-0001", value=value))


def test_attribute_value_key() -> None:
    noted = exact("r. 1801").model_dump() | {"uncertain_reading": True, "derivation_note": "z okraje"}
    one = AttributeValue(text="čp. 5", date=exact("1801"))
    assert attribute_key(one) == attribute_key(AttributeValue(text="čp. 5", date=GenDate.model_validate(noted)))
    assert attribute_key(one) != attribute_key(AttributeValue(text="čp. 6", date=exact("1801")))
    assert attribute_key(one) != attribute_key(AttributeValue(text="čp. 5", period=Period(start=exact("1801"))))
    since = AttributeValue(text="čp. 5", period=Period(start=exact("1801")))
    until = AttributeValue(text="čp. 5", period=Period(end=exact("1801")))
    assert attribute_key(since) != attribute_key(until)


def test_display_name_override_and_fallback(opened: Opener) -> None:
    override = Person.model_validate(person("os-0001").model_dump() | {"display_name": "Jan z mlýna"})
    store = opened(
        override,
        *evidence_chain("os-0001"),
        *known("os-0002"),
        *known("os-0003"),
        *known("os-0004"),
        person("os-0005"),
        named("tv-000001", "Jan", "Novák"),
        # os-0002: the birth name wins over a preferred married name
        named("tv-000002", "Anna", "Dvořáková", "os-0002", kind=NameKind.MARRIED, preferred=True),
        named("tv-000003", "Anna", "Testova", "os-0002", prefix="z"),
        # os-0003: no birth name
        named("tv-000004", "Eva", "Malá", "os-0003", kind=NameKind.MARRIED),
        named("tv-000005", "Eva", "Velká", "os-0003", kind=NameKind.ALIAS, preferred=True),
        # os-0004: a birth name with nothing to show
        named("tv-000006", None, None, "os-0004"),
        named("tv-000007", "Josef", None, "os-0004", kind=NameKind.NICKNAME),
    )
    assert display_name(store, P) == "Jan z mlýna"
    assert display_name(store, PersonId("os-0002")) == "Anna z Testova"
    assert display_name(store, PersonId("os-0003")) == "Eva Velká"
    assert display_name(store, PersonId("os-0004")) == "Josef"
    assert display_name(store, PersonId("os-0005")) == "(bez jména)"


def test_life_years_forms(opened: Opener) -> None:
    store = opened(
        *known(),
        *known("os-0002"),
        *known("os-0003"),
        *known("os-0004"),
        person("os-0005"),
        born("tv-000001", 1801),
        dated(FactKind.DEATH, "tv-000002", 1870),
        dated(FactKind.DEATH, "tv-000003", 1870, "os-0002"),
        born("tv-000004", 1801, "os-0003", quality=DateQuality.ABOUT),
        dated(FactKind.DEATH, "tv-000005", None, "os-0003"),
        born("tv-000006", 1801, "os-0004", modifier=DateModifier.BEFORE),
    )
    assert life_years(store, P) == "1801–1870"
    assert life_years(store, PersonId("os-0002")) == "† 1870"
    assert life_years(store, PersonId("os-0003")) == "* asi 1801"
    assert life_years(store, PersonId("os-0004")) == "* před 1801"
    assert life_years(store, PersonId("os-0005")) == ""


@pytest.mark.parametrize(
    ("date", "years"),
    [
        ("vypočteno 1801", "* asi 1801"),
        ("mezi 1801 a 1805", "* asi 1801"),
        ("mezi 3. 2. 1801 a 5. 6. 1801", "* 1801"),  # the year is sure
        ("asi před 1801", "* před 1801"),
        ("po 1801", "* po 1801"),
    ],
)
def test_a_year_says_how_sure_it_is(opened: Opener, date: str, years: str) -> None:
    birth = fact(FactKind.BIRTH, "tv-000001", "os-0001", value=EventValue(date=parse_cs(date)))
    assert life_years(opened(*known(), birth), P) == years


def test_life_years_before_after_between_and_unread(opened: Opener) -> None:
    between = GenDate(
        original="1860-1862",
        start=PartialDate(year=1860),
        end=PartialDate(year=1862),
        modifier=DateModifier.BETWEEN,
    )
    store = opened(
        *known(),
        *known("os-0002"),
        *known("os-0003"),
        *known("os-0004"),
        born("tv-000001", 1801, modifier=DateModifier.BEFORE),
        dated(FactKind.DEATH, "tv-000002", 1870),
        dated(FactKind.DEATH, "tv-000003", 1870, "os-0002", modifier=DateModifier.BEFORE),
        born("tv-000004", 1801, "os-0003", modifier=DateModifier.AFTER),
        fact(FactKind.DEATH, "tv-000005", "os-0003", value=EventValue(date=between)),
        fact(FactKind.BIRTH, "tv-000006", "os-0004", value=EventValue(date=GenDate(original="na jaře"))),
    )
    assert life_years(store, P) == "před 1801–1870"
    assert life_years(store, PersonId("os-0002")) == "† před 1870"
    assert life_years(store, PersonId("os-0003")) == "po 1801–asi 1860"
    assert life_years(store, PersonId("os-0004")) == ""


def test_clock_is_in_prague() -> None:
    now = clock.now()
    assert now.tzinfo == ZoneInfo("Europe/Prague")
    assert abs((now - datetime.now(ZoneInfo("Europe/Prague"))).total_seconds()) < 5
