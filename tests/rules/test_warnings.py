"""Research warnings on invented persons: for each rule a project where it fires and ones where it stays quiet."""

from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import Misreading
from rodokmen.model.conclusions import AttributeValue, Couple, CoupleEvent, EventValue, NameValue, Person
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    DateModifier,
    DetailKind,
    FactKind,
    IdentificationState,
    InformationQuality,
    MisreadingField,
    NameKind,
    ParentKind,
    PersonaRole,
    ReasoningKind,
    ReasoningState,
    RecordKind,
    SearchResult,
    Sex,
)
from rodokmen.model.family import Article
from rodokmen.model.ids import (
    AnyId,
    ArticleId,
    MisreadingId,
    PersonaId,
    PersonId,
    PlaceId,
    ReasoningId,
    RecordId,
    SearchId,
)
from rodokmen.model.kinds import Entity, entity_key
from rodokmen.model.lists import IdRedirect
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import Reasoning
from rodokmen.model.values import Attribution, DateDetail, PersonaName, PersonName, PlaceDetail, PlaceRef, Transcript
from rodokmen.rules.warnings import RULES, ResearchWarning, check_warnings
from tests.factories import (
    attr,
    couple,
    evidence_chain,
    evidence_ref,
    fact,
    identification,
    name_fact,
    note,
    parent_child,
    person,
    persona,
    place,
    record,
    search,
    source,
    surname,
)
from tests.project import make_project, open_store

P, WIFE, CHILD, SIBLING = "os-0001", "os-0002", "os-0003", "os-0004"
RECORD, PERSONA = RecordId("ci-000001"), PersonaId("vy-000001")  # evidence_chain(P)
ON_RECORD = (EvidenceRef(record=RECORD),)


def warnings(root: Path, *entities: Entity, only: str | None = None) -> tuple[ResearchWarning, ...]:
    project = make_project(root, *entities)
    with open_store(project) as store:
        return check_warnings(store, project, only)


def fired(root: Path, rule: str, *entities: Entity) -> list[tuple[str, ...]]:
    """The IDs of the warnings of one rule; each names its IDs in the message."""
    found = warnings(root, *entities, only=rule)
    assert all(w.rule == rule and all(i in w.message for i in w.ids) for w in found)
    return [w.ids for w in found]


def known(who: str = P, sex: Sex = Sex.M) -> tuple[Entity, ...]:
    """A person with the evidence the default `evidence` of the factories points at."""
    return (person(who, sex), *evidence_chain(who))


def on(text: str) -> EventValue:
    return EventValue(date=parse_cs(text))


# --- K3 ---


def mentioned(born: str = "1. 5. 1801", state: IdentificationState | None = None) -> tuple[Entity, ...]:
    """Jan Novák born in 1801 and, in a baptism record of that day, an unidentified persona with his name."""
    when = parse_cs("1. 5. 1801")
    es = (
        *known(),
        surname("pj-0001", "Novák", ("novak",)),
        fact(FactKind.NAME, "tv-000001", P, value=NameValue(name=PersonName(given="Jan", surname="Novák"))),
        fact(FactKind.BIRTH, "tv-000002", P, value=on(born)),
        evolve(record("ci-000009", "zd-0001"), date=when),
        evolve(persona("vy-000009", "ci-000009", "Novák", "pj-0001"), role=PersonaRole.CHILD),
    )
    return es if state is None else (*es, identification("zt-0009", "vy-000009", P, state))


def test_k3_fires(tmp_path: Path) -> None:
    found = warnings(tmp_path, *mentioned(), only="K3")
    assert [w.ids for w in found] == [("vy-000009", P)]
    assert P in found[0].message
    assert found[0].hint == "rodokmen persona candidates vy-000009 --propose"


@pytest.mark.parametrize("state", list(IdentificationState))
def test_k3_quiet_once_somebody_has_looked(tmp_path: Path, state: IdentificationState) -> None:
    assert fired(tmp_path, "K3", *mentioned(state=state)) == []


def test_k3_quiet_on_a_weak_candidate(tmp_path: Path) -> None:
    assert fired(tmp_path, "K3", *mentioned(born="1806")) == []


# --- K4 ---


def dated(
    when: GenDate | None, kind: RecordKind = RecordKind.BIRTH, role: PersonaRole = PersonaRole.CHILD
) -> tuple[Entity, ...]:
    """`P` in the given role of a record with a date."""
    return (
        person(P),
        source("zd-0001"),
        evolve(record(RECORD, "zd-0001", kind), date=when),
        evolve(persona(PERSONA, RECORD), role=role),
        identification("zt-0001", PERSONA, P),
    )


BAPTISM_RECORD = dated(parse_cs("5. 3. 1801"))


@pytest.mark.parametrize("born", ["6. 3. 1801", "4. 3. 1800", "1799", "1802"])
def test_k4_fires(tmp_path: Path, born: str) -> None:
    f = fact(FactKind.BIRTH, "tv-000001", P, value=on(born))
    assert fired(tmp_path, "K4", *BAPTISM_RECORD, f) == [("tv-000001", RECORD)]


def test_k4_fires_for_a_death(tmp_path: Path) -> None:
    es = dated(parse_cs("5. 3. 1870"), RecordKind.DEATH, PersonaRole.DECEASED)
    f = fact(FactKind.BURIAL, "tv-000001", P, value=on("1. 1. 1860"))
    assert fired(tmp_path, "K4", *es, f) == [("tv-000001", RECORD)]


def test_k4_fires_once_for_a_record_cited_twice(tmp_path: Path) -> None:
    f = fact(FactKind.BIRTH, "tv-000001", P, value=on("1799"), evidence=(evidence_ref(P), *ON_RECORD))
    assert fired(tmp_path, "K4", *BAPTISM_RECORD, f) == [("tv-000001", RECORD)]


def test_k4_fires_on_evidence_without_a_persona(tmp_path: Path) -> None:
    f = fact(FactKind.BIRTH, "tv-000001", P, value=on("1799"), evidence=ON_RECORD)
    assert fired(tmp_path, "K4", *BAPTISM_RECORD, f) == [("tv-000001", RECORD)]


@pytest.mark.parametrize("born", ["5. 3. 1801", "5. 3. 1800", "1800", "1801"])
def test_k4_quiet(tmp_path: Path, born: str) -> None:
    f = fact(FactKind.BIRTH, "tv-000001", P, value=on(born))
    assert fired(tmp_path, "K4", *BAPTISM_RECORD, f) == []


@pytest.mark.parametrize(
    ("modifier", "year", "expected"),
    [
        (DateModifier.BEFORE, 1810, []),
        (DateModifier.AFTER, 1790, []),
        (DateModifier.BEFORE, 1790, [("tv-000001", RECORD)]),
        (DateModifier.AFTER, 1810, [("tv-000001", RECORD)]),
    ],
)
def test_k4_open_dates(tmp_path: Path, modifier: DateModifier, year: int, expected: list[tuple[str, ...]]) -> None:
    when = GenDate(original=str(year), modifier=modifier, start=PartialDate(year=year))
    f = fact(FactKind.BIRTH, "tv-000001", P, value=EventValue(date=when))
    assert fired(tmp_path, "K4", *BAPTISM_RECORD, f) == expected


def test_k4_quiet_on_a_baptism_after_the_birth_the_record_is_dated_by(tmp_path: Path) -> None:
    f = fact(FactKind.BAPTISM, "tv-000001", P, value=on("7. 3. 1801"))
    assert fired(tmp_path, "K4", *BAPTISM_RECORD, f) == []


@pytest.mark.parametrize(
    ("day", "expected"), [("5. 3. 1802", []), ("6. 3. 1802", [("tv-000001", RECORD)])], ids=["a year", "a day over"]
)
@pytest.mark.parametrize(
    ("event", "kind", "role"),
    [
        (FactKind.BAPTISM, RecordKind.BIRTH, PersonaRole.CHILD),
        (FactKind.BURIAL, RecordKind.DEATH, PersonaRole.DECEASED),
    ],
)
def test_k4_a_baptism_or_burial_may_follow_by_a_year(
    tmp_path: Path, event: FactKind, kind: RecordKind, role: PersonaRole, day: str, expected: list[tuple[str, ...]]
) -> None:
    es = dated(parse_cs("5. 3. 1801"), kind, role)
    assert fired(tmp_path, "K4", *es, fact(event, "tv-000001", P, value=on(day))) == expected


def test_k4_says_who_and_both_dates(tmp_path: Path) -> None:
    f = fact(FactKind.BIRTH, "tv-000001", P, value=on("6. 4. 1799"))
    (found,) = warnings(tmp_path, *BAPTISM_RECORD, f, only="K4")
    assert all(part in found.message for part in (P, "narození", "6. 4. 1799", "5. 3. 1801"))


def test_k4_leap_day(tmp_path: Path) -> None:
    f = fact(FactKind.BIRTH, "tv-000001", P, value=on("28. 2. 1803"))
    assert fired(tmp_path, "K4", *dated(parse_cs("29. 2. 1804")), f) == []


@pytest.mark.parametrize(
    "es",
    [
        dated(parse_cs("5. 3. 1870"), RecordKind.DEATH, PersonaRole.DECEASED),  # the birth year from the age
        dated(parse_cs("5. 3. 1830"), RecordKind.BIRTH, PersonaRole.FATHER),
        dated(None),
        dated(GenDate(original="nečitelné")),
    ],
)
def test_k4_quiet_on_a_record_that_does_not_date_the_event(tmp_path: Path, es: tuple[Entity, ...]) -> None:
    assert fired(tmp_path, "K4", *es, fact(FactKind.BIRTH, "tv-000001", P, value=on("1700"))) == []


def test_k4_quiet_on_disproved_and_undated(tmp_path: Path) -> None:
    wrong = fact(FactKind.BIRTH, "tv-000001", P, value=on("1700"), certainty=Certainty.DISPROVED)
    assert fired(tmp_path, "K4", *BAPTISM_RECORD, wrong, fact(FactKind.BIRTH, "tv-000002", P)) == []


# --- K6 ---


def misreading(
    *scope: str, reading: str = "Nowal", correct: str = "Nowak", field: MisreadingField = MisreadingField.SURNAME
) -> tuple[Entity, ...]:
    """The misreading with the reasoning that proves it."""
    ids: tuple[AnyId, ...] = tuple(PersonaId(i) if i.startswith("vy") else RecordId(i) for i in scope)
    return (
        reasoning("uv-0001"),
        Misreading.model_validate(
            {
                "id": MisreadingId("zc-0001"),
                "reading": reading,
                "correct": correct,
                "field": field,
                "scope": ids,
                "proof": ReasoningId("uv-0001"),
                "attribution": attr(),
            }
        ),
    )


def reasoning(id: str, state: ReasoningState = ReasoningState.VALID) -> Reasoning:
    return Reasoning(
        id=ReasoningId(id), kind=ReasoningKind.CONCLUSION, state=state, text="Čtení ověřeno.", attribution=attr()
    )


def written(original: str, *others: str) -> tuple[Entity, ...]:
    """`known()` with the names of its persona as written."""
    names = tuple(PersonaName(original=o) for o in (original, *others))
    return tuple(evolve(e, names=names) if entity_key(e) == PERSONA else e for e in known())


@pytest.mark.parametrize("scope", [(), (RECORD,), (PERSONA,)])
def test_k6_fires(tmp_path: Path, scope: tuple[str, ...]) -> None:
    assert fired(tmp_path, "K6", *written("Jan Nowal"), *misreading(*scope)) == [(PERSONA, "zc-0001")]


def test_k6_fires_on_any_name_and_an_inflected_form(tmp_path: Path) -> None:
    assert fired(tmp_path, "K6", *written("Jan", "nowalová"), *misreading()) == [(PERSONA, "zc-0001")]


@pytest.mark.parametrize("original", ["Jan Nowak", "Jan Zanowal", "Jan"])
def test_k6_quiet(tmp_path: Path, original: str) -> None:
    assert fired(tmp_path, "K6", *written(original), *misreading()) == []


def test_k6_quiet_outside_the_scope(tmp_path: Path) -> None:
    other = record("ci-000009", "zd-0001")
    assert fired(tmp_path, "K6", *written("Jan Nowal"), other, *misreading("ci-000009")) == []


def test_k6_quiet_when_the_correct_name_starts_with_the_reading(tmp_path: Path) -> None:
    assert fired(tmp_path, "K6", *written("Jan Nowak"), *misreading(reading="Nowa", correct="Nowak")) == []


def test_k6_fires_beside_the_correct_form(tmp_path: Path) -> None:
    es = (*written("Jan Nowa, syn Jana Nowaka"), *misreading(reading="Nowa", correct="Nowak"))
    assert fired(tmp_path, "K6", *es) == [(PERSONA, "zc-0001")]


def test_k6_quiet_when_the_reading_is_a_later_word_of_the_correct_name(tmp_path: Path) -> None:
    es = (*written("Jan Starý Nowak"), *misreading(reading="Nowak", correct="Starý Nowak"))
    assert fired(tmp_path, "K6", *es) == []


@pytest.mark.parametrize(("original", "expected"), [("Jan Nowak", [(PERSONA, "zc-0001")]), ("Josef Janda", [])])
def test_k6_a_given_name_is_a_whole_word(tmp_path: Path, original: str, expected: list[tuple[str, ...]]) -> None:
    es = misreading(reading="Jan", correct="Josef", field=MisreadingField.GIVEN)
    assert fired(tmp_path, "K6", *written(original), *es) == expected


@pytest.mark.parametrize("field", [MisreadingField.PLACE, MisreadingField.DATE])
def test_k6_quiet_on_a_misread_place_or_date(tmp_path: Path, field: MisreadingField) -> None:
    assert fired(tmp_path, "K6", *written("Jan Nowal"), *misreading(field=field)) == []


def read_as(original: str, kind: str) -> tuple[Entity, ...]:
    """A persona and its record with a date or place written as `original`."""
    detail: DateDetail | PlaceDetail = (
        DateDetail(kind=DetailKind.EVENT_DATE, value=GenDate(original=original))
        if kind == "date"
        else PlaceDetail(kind=DetailKind.EVENT_PLACE, value=PlaceRef(original=original))
    )
    p = evolve(persona("vy-000001", "ci-000001"), details=(detail,))
    r = record("ci-000001", "zd-0001")
    return (source("zd-0001"), r, p)


def place_or_date(field: MisreadingField, reading: str, correct: str, *scope: str) -> tuple[Entity, ...]:
    return misreading(*scope, reading=reading, correct=correct, field=field)


@pytest.mark.parametrize(
    ("field", "original", "reading", "correct"),
    [
        (MisreadingField.PLACE, "Nowice 12", "Nowic", "Nowák"),
        (MisreadingField.PLACE, "v Nowicích", "Nowic", "Novic"),
        (MisreadingField.DATE, "1. 5. 1801", "1. 5. 1801", "7. 5. 1801"),
    ],
)
def test_k6_fires_on_a_misread_place_or_date_of_a_persona(
    tmp_path: Path, field: MisreadingField, original: str, reading: str, correct: str
) -> None:
    kind = "date" if field is MisreadingField.DATE else "place"
    es = (*read_as(original, kind), *place_or_date(field, reading, correct))
    assert fired(tmp_path, "K6", *es) == [(PERSONA, "zc-0001")]


@pytest.mark.parametrize(
    ("field", "original", "reading", "correct"),
    [
        (MisreadingField.DATE, "11. 5. 1801", "1. 5. 1801", "7. 5. 1801"),
        (MisreadingField.DATE, "1. 5. 18011", "1. 5. 1801", "7. 5. 1801"),
        (MisreadingField.PLACE, "Novice", "Nowic", "Novic"),
        (MisreadingField.PLACE, "č. 120", "č. 12", "č. 72"),
    ],
)
def test_k6_quiet_on_another_place_or_date(
    tmp_path: Path, field: MisreadingField, original: str, reading: str, correct: str
) -> None:
    kind = "date" if field is MisreadingField.DATE else "place"
    es = (*read_as(original, kind), *place_or_date(field, reading, correct))
    assert fired(tmp_path, "K6", *es) == []


def test_k6_fires_on_the_date_and_place_of_a_record(tmp_path: Path) -> None:
    r = evolve(record("ci-000001", "zd-0001"), place=PlaceRef(original="Nowice"), date=GenDate(original="Nowice"))
    es = (source("zd-0001"), r, *place_or_date(MisreadingField.PLACE, "Nowic", "Novic", "ci-000001"))
    assert fired(tmp_path, "K6", *es) == [("ci-000001", "zc-0001")]


def test_k6_a_record_is_not_in_the_scope_of_its_persona(tmp_path: Path) -> None:
    source_, r, p = read_as("1. 5. 1801", "date")
    r = evolve(r, date=GenDate(original="1. 5. 1801"))
    es = (source_, r, p, *place_or_date(MisreadingField.DATE, "1. 5. 1801", "7. 5. 1801", "vy-000001"))
    assert fired(tmp_path, "K6", *es) == [(PERSONA, "zc-0001")]


# --- event_order ---


def at(kind: FactKind, id: str, text: str, **more: object) -> Entity:
    return evolve(fact(kind, id, P, value=on(text)), **more)


def wed(text: str, certainty: Certainty = Certainty.PROBABLE, pair: Certainty = Certainty.PROBABLE) -> Entity:
    event = CoupleEvent(kind=CoupleEventKind.MARRIAGE, date=parse_cs(text), certainty=certainty)
    return couple("vz-000009", P, events=(event,), certainty=pair, evidence=(evidence_ref(P),))


@pytest.mark.parametrize(
    ("first", "second", "pair"),
    [
        (FactKind.BIRTH, FactKind.DEATH, ("tv-000002", "tv-000001")),
        (FactKind.BIRTH, FactKind.BAPTISM, ("tv-000002", "tv-000001")),
        (FactKind.BIRTH, FactKind.BURIAL, ("tv-000002", "tv-000001")),
        (FactKind.BAPTISM, FactKind.DEATH, ("tv-000002", "tv-000001")),
        (FactKind.DEATH, FactKind.BURIAL, ("tv-000002", "tv-000001")),
    ],
)
def test_event_order_fires_on_facts(tmp_path: Path, first: FactKind, second: FactKind, pair: tuple[str, str]) -> None:
    """The fact that should come later is a year before the one that should come first."""
    es = (*known(), at(first, pair[1], "1. 5. 1850"), at(second, pair[0], "1. 5. 1849"))
    assert fired(tmp_path, "event_order", *es) == [(P, pair[1], pair[0])]


@pytest.mark.parametrize("kind", [FactKind.BIRTH, FactKind.DEATH, FactKind.BURIAL])
def test_event_order_fires_on_a_marriage(tmp_path: Path, kind: FactKind) -> None:
    year = "1860" if kind is FactKind.BIRTH else "1840"
    ids = (P, "vz-000009", "tv-000001") if kind is not FactKind.BIRTH else (P, "tv-000001", "vz-000009")
    assert fired(tmp_path, "event_order", *known(), at(kind, "tv-000001", year), wed("1850")) == [ids]


@pytest.mark.parametrize(
    "es",
    [
        (at(FactKind.BIRTH, "tv-000001", "1850"), at(FactKind.DEATH, "tv-000002", "3. 1850")),
        (at(FactKind.DEATH, "tv-000001", "1. 5. 1850"), at(FactKind.BURIAL, "tv-000002", "1. 5. 1850")),
        (at(FactKind.BIRTH, "tv-000001", "po 1850"), at(FactKind.DEATH, "tv-000002", "1860")),
        (at(FactKind.BIRTH, "tv-000001", "1850"), at(FactKind.DEATH, "tv-000002", "1849", negated=True)),
        (
            at(FactKind.BIRTH, "tv-000001", "1850"),
            at(FactKind.DEATH, "tv-000002", "1849", certainty=Certainty.DISPROVED),
        ),
        (at(FactKind.BIRTH, "tv-000001", "1860"), wed("1850", certainty=Certainty.DISPROVED)),
        (at(FactKind.BIRTH, "tv-000001", "1860"), wed("1850", pair=Certainty.DISPROVED)),
    ],
)
def test_event_order_quiet(tmp_path: Path, es: tuple[Entity, ...]) -> None:
    assert fired(tmp_path, "event_order", *known(), *es) == []


# --- K7 ---


def test_k7_fires(tmp_path: Path) -> None:
    births = [fact(FactKind.BIRTH, f"tv-{n:06d}", P, value=on(str(1800 + n))) for n in (1, 2)]
    found = warnings(tmp_path, *known(), *births, only="K7")
    assert [w.ids for w in found] == [(P, "tv-000001", "tv-000002")]
    assert found[0].hint is not None and "rodokmen prefer" in found[0].hint


def test_k7_quiet(tmp_path: Path) -> None:
    decided = fact(FactKind.BIRTH, "tv-000001", P, value=on("1801"), preferred=True)
    other = fact(FactKind.BIRTH, "tv-000002", P, value=on("1802"))
    same = [fact(FactKind.DEATH, f"tv-{n:06d}", P, value=on("1870")) for n in (3, 4)]
    many = [fact(FactKind.OCCUPATION, f"tv-{n:06d}", P, value=AttributeValue(text=t)) for n, t in ((5, "a"), (6, "b"))]
    assert fired(tmp_path, "K7", *known(), decided, other, *same, *many) == []


def test_k7_survives_a_file_broken_since_the_index(tmp_path: Path) -> None:
    births = [fact(FactKind.BIRTH, f"tv-{n:06d}", P, value=on(str(1800 + n))) for n in (1, 2)]
    project = make_project(tmp_path, *known(), *births)
    with open_store(project) as store:
        (tmp_path / "data/fact/tv-000001.json").write_text("{", encoding="utf-8")
        assert check_warnings(store, project, "K7") == ()


# --- K14 ---


def informed(who: str, n: int, information: InformationQuality) -> tuple[Entity, ...]:
    return tuple(
        evolve(e, information=information) if entity_key(e) == evidence_ref(who, n).persona else e
        for e in evidence_chain(who, n)
    )


def test_k14_fires(tmp_path: Path) -> None:
    es = (*informed(P, 1, InformationQuality.SECONDARY), *informed(P, 2, InformationQuality.SECONDARY))
    f = fact(
        FactKind.BIRTH,
        "tv-000001",
        P,
        certainty=Certainty.DOCUMENTED,
        evidence=(evidence_ref(P, 1), evidence_ref(P, 2)),
    )
    assert fired(tmp_path, "K14", person(P), *es, f) == [("tv-000001",)]


@pytest.mark.parametrize("negated", [False, True])
def test_k14_says_who_and_what_also_for_a_negated_fact(tmp_path: Path, negated: bool) -> None:
    """„It did not happen“ from second hand is no better documented than „it happened“: the same rule."""
    f = fact(FactKind.BIRTH, "tv-000001", P, certainty=Certainty.DOCUMENTED, negated=negated)
    (found,) = warnings(tmp_path, person(P), *informed(P, 1, InformationQuality.SECONDARY), f, only="K14")
    assert found.ids == ("tv-000001",)
    assert all(part in found.message for part in ("tv-000001", P, "narození"))


def test_k14_quiet_on_a_negated_fact_from_a_search(tmp_path: Path) -> None:
    f = fact(
        FactKind.BIRTH,
        "tv-000001",
        P,
        certainty=Certainty.DOCUMENTED,
        negated=True,
        evidence=(evidence_ref(P), SearchId("hl-0001")),
    )
    es = (*informed(P, 1, InformationQuality.SECONDARY), search("hl-0001", SearchResult.NOT_FOUND, with_evidence=True))
    assert fired(tmp_path, "K14", person(P), *es, f) == []


@pytest.mark.parametrize("second", [InformationQuality.PRIMARY, InformationQuality.UNDETERMINED])
def test_k14_quiet_with_one_better_evidence(tmp_path: Path, second: InformationQuality) -> None:
    es = (*informed(P, 1, InformationQuality.SECONDARY), *informed(P, 2, second))
    f = fact(
        FactKind.BIRTH,
        "tv-000001",
        P,
        certainty=Certainty.DOCUMENTED,
        evidence=(evidence_ref(P, 1), evidence_ref(P, 2)),
    )
    assert fired(tmp_path, "K14", person(P), *es, f) == []


def test_k14_quiet_for_a_lower_certainty_or_a_whole_record(tmp_path: Path) -> None:
    es = informed(P, 1, InformationQuality.SECONDARY)
    probable = fact(FactKind.BIRTH, "tv-000001", P)
    by_record = fact(FactKind.DEATH, "tv-000002", P, certainty=Certainty.DOCUMENTED, evidence=ON_RECORD)
    assert fired(tmp_path, "K14", person(P), *es, probable, by_record) == []


# --- K15 ---


def shown_as(name: str | None) -> tuple[Entity, ...]:
    return (evolve(person(P), display_name=name), *evidence_chain(P))


def test_k15_fires(tmp_path: Path) -> None:
    assert fired(tmp_path, "K15", *shown_as("Jan z mlýna"), name_fact("tv-000001", P)) == [(P,)]


def test_k15_fires_when_the_preferred_name_is_disproved(tmp_path: Path) -> None:
    wrong = fact(FactKind.NAME, "tv-000001", P, preferred=True, certainty=Certainty.DISPROVED)
    assert fired(tmp_path, "K15", *shown_as("Jan z mlýna"), wrong) == [(P,)]


@pytest.mark.parametrize(("shown", "preferred"), [("Jan z mlýna", True), (None, False)])
def test_k15_quiet(tmp_path: Path, shown: str | None, preferred: bool) -> None:
    assert fired(tmp_path, "K15", *shown_as(shown), name_fact("tv-000001", P, preferred=preferred)) == []


@pytest.mark.parametrize(
    ("names", "command"),
    [
        ((), "rodokmen write"),
        ((fact(FactKind.NAME, "tv-000001", P, certainty=Certainty.DISPROVED),), "rodokmen write"),
        ((name_fact("tv-000001", P),), "rodokmen prefer"),
    ],
)
def test_k15_hint_fits_the_names_there_are(tmp_path: Path, names: tuple[Entity, ...], command: str) -> None:
    (found,) = warnings(tmp_path, *shown_as("Jan z mlýna"), *names, only="K15")
    assert found.hint is not None and command in found.hint


# --- K17 ---


def lived(id: str, where: PlaceRef) -> Entity:
    return fact(FactKind.RESIDENCE, id, P, value=AttributeValue(place=where, date=parse_cs("1830")))


TESTOV = PlaceId("mi-0001")


def test_k17_fires(tmp_path: Path) -> None:
    spelled = GenDate(original="A. D. 1801", start=PartialDate(year=1801))
    births = (
        fact(FactKind.BIRTH, "tv-000001", P, value=EventValue(date=parse_cs("1801"), place=PlaceRef(place=TESTOV))),
        fact(FactKind.BIRTH, "tv-000002", P, value=EventValue(date=spelled, place=PlaceRef(place=TESTOV))),
    )
    homes = [lived(f"tv-{n:06d}", PlaceRef(original="v Testově")) for n in (3, 4, 5)]
    found = fired(tmp_path, "K17", *known(), place(TESTOV), *births, *homes)
    assert found == [("tv-000001", "tv-000002"), ("tv-000003", "tv-000004", "tv-000005")]


def test_k17_quiet(tmp_path: Path) -> None:
    es = (
        fact(FactKind.BIRTH, "tv-000001", P, value=on("1801")),
        fact(FactKind.BIRTH, "tv-000002", P, value=on("1802")),
        fact(FactKind.BAPTISM, "tv-000003", P, value=on("1801")),
        fact(FactKind.BIRTH, "tv-000004", P, value=on("1801"), certainty=Certainty.DISPROVED),
        fact(FactKind.BIRTH, "tv-000005", P, value=on("1801"), negated=True),
        fact(FactKind.NAME, "tv-000006", P),
        fact(FactKind.NAME, "tv-000007", P, value=NameValue(name=PersonName(kind=NameKind.ALIAS, given="Jan"))),
        fact(FactKind.OCCUPATION, "tv-000008", P, value=AttributeValue(text="mlynář")),
        fact(FactKind.OCCUPATION, "tv-000009", P, value=AttributeValue(text="sedlák")),
        fact(FactKind.BIRTH, "tv-000010", WIFE, value=on("1801")),
    )
    assert fired(tmp_path, "K17", *known(), *known(WIFE, Sex.F), *es) == []


def test_k17_quiet_on_two_houses_in_one_place(tmp_path: Path) -> None:
    homes = [lived(f"tv-{n:06d}", PlaceRef(original="Testov", house_number=str(n))) for n in (5, 12)]
    assert fired(tmp_path, "K17", *known(), *homes, lived("tv-000013", PlaceRef(original="Testov"))) == []


def test_k17_fires_when_one_fact_leaves_the_house_out(tmp_path: Path) -> None:
    homes = [lived(f"tv-{n:06d}", PlaceRef(original="Testov", house_number=h)) for n, h in ((1, "5"), (2, None))]
    assert fired(tmp_path, "K17", *known(), *homes) == [("tv-000001", "tv-000002")]


# --- impossible_dates ---


@pytest.mark.parametrize(
    ("sex", "born", "died", "child_born", "fires"),
    [
        (Sex.F, "1870", "1. 5. 1900", "2. 5. 1900", True),
        (Sex.F, "1870", "2. 5. 1900", "2. 5. 1900", False),  # died in childbirth
        (Sex.F, "1870", "před 2. 5. 1900", "2. 5. 1900", True),
        (Sex.F, "1870", "1900", "2. 5. 1900", False),
        (Sex.M, "1870", "1. 5. 1900", "2. 1. 1901", False),  # a posthumous child
        (Sex.M, "1809", "15. 8. 1809", "3. 8. 1834", True),
        (Sex.M, "1870", None, "1880", True),
        (Sex.M, "1870", None, "1883", False),
        (Sex.F, "asi 1870", "po 1890", "1880", False),
        (Sex.F, "asi 1870", None, "1860", True),
    ],
)
def test_impossible_dates(tmp_path: Path, sex: Sex, born: str, died: str | None, child_born: str, fires: bool) -> None:
    es = (
        *known(P, sex),
        *known(CHILD),
        fact(FactKind.BIRTH, "tv-000001", P, value=on(born)),
        *(() if died is None else (fact(FactKind.DEATH, "tv-000002", P, value=on(died)),)),
        fact(FactKind.BIRTH, "tv-000003", CHILD, value=on(child_born)),
        parent_child("vz-000001", P, CHILD, preferred=True),
    )
    assert bool(fired(tmp_path, "impossible_dates", *es)) is fires


# --- impossible_life ---


@pytest.mark.parametrize(
    ("kind", "born", "other", "fires"),
    [
        (FactKind.BAPTISM, "2. 5. 1900", "1. 5. 1900", True),
        (FactKind.BAPTISM, "2. 5. 1900", "2. 5. 1900", False),
        (FactKind.BAPTISM, "asi 1902", "1. 5. 1900", False),
        (FactKind.DEATH, "1900", "1899", True),
        (FactKind.DEATH, "1800", "1912", True),
        (FactKind.DEATH, "1800", "1909", False),
        (FactKind.DEATH, "asi 1800", "1912", False),
    ],
)
def test_impossible_life(tmp_path: Path, kind: FactKind, born: str, other: str, fires: bool) -> None:
    birth = fact(FactKind.BIRTH, "tv-000001", P, value=on(born))
    es = (*known(P), birth, fact(kind, "tv-000002", P, value=on(other)))
    assert bool(fired(tmp_path, "impossible_life", *es)) is fires


@pytest.mark.parametrize(
    ("born", "died", "wedding", "fires"),
    [
        ("1880", None, "1890", True),
        ("1880", None, "1898", False),
        ("1880", "1. 5. 1900", "2. 5. 1900", True),
        ("1880", "1900", "2. 5. 1900", False),
    ],
)
def test_impossible_wedding(tmp_path: Path, born: str, died: str | None, wedding: str, fires: bool) -> None:
    event = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE, date=on(wedding).date, certainty=Certainty.PROBABLE, evidence=(evidence_ref(P),)
    )
    es = (
        *known(P),
        fact(FactKind.BIRTH, "tv-000001", P, value=on(born)),
        *(() if died is None else (fact(FactKind.DEATH, "tv-000002", P, value=on(died)),)),
        couple("vz-000002", P, events=(event,), evidence=()),
    )
    assert bool(fired(tmp_path, "impossible_life", *es)) is fires


# --- impossible_births ---


@pytest.mark.parametrize(
    ("mother", "sex", "one", "other", "fires"),
    [
        ("1800", Sex.F, "1853", "1830", True),
        ("1800", Sex.F, "1850", "1830", False),
        ("1800", Sex.M, "1870", "1830", False),
        ("1800", Sex.F, "1. 1. 1830", "1. 5. 1830", True),
        ("1800", Sex.F, "1. 5. 1830", "1. 1. 1830", True),
        ("1800", Sex.F, "1. 1. 1830", "2. 1. 1830", False),  # twins
        ("1800", Sex.F, "1. 1. 1830", "1. 11. 1830", False),
        ("1800", Sex.F, "1830", "1. 5. 1830", False),
    ],
)
def test_impossible_births(tmp_path: Path, mother: str, sex: Sex, one: str, other: str, fires: bool) -> None:
    es = (
        *known(P, sex),
        *known(CHILD),
        *known(SIBLING),
        fact(FactKind.BIRTH, "tv-000001", P, value=on(mother)),
        fact(FactKind.BIRTH, "tv-000002", CHILD, value=on(one)),
        fact(FactKind.BIRTH, "tv-000003", SIBLING, value=on(other)),
        parent_child("vz-000001", P, CHILD, preferred=True),
        parent_child("vz-000003", P, SIBLING, preferred=True),
    )
    assert bool(fired(tmp_path, "impossible_births", *es)) is fires


# --- misread_text ---


def story(text: str, *sources: str) -> Article:
    return Article(
        id=ArticleId("za-0001"),
        title="Rod",
        text=text,
        order=1,
        sources=tuple(RecordId(s) for s in sources),
        attribution=attr(),
    )


def told(czech: str) -> tuple[Entity, ...]:
    """`known()` whose record is translated as `czech`."""
    return tuple(
        evolve(e, transcript=Transcript(czech=czech)) if entity_key(e) == RECORD else e for e in written("Jan Nowak")
    )


@pytest.mark.parametrize("scope", [(), (RECORD,), (PERSONA,)])
def test_misread_text_fires_in_every_layer_after_the_persona_is_corrected(
    tmp_path: Path, scope: tuple[str, ...]
) -> None:
    name = name_fact("tv-000001", P)
    name = evolve(name, value=NameValue(name=PersonName(kind=NameKind.BIRTH, given="Jan", surname="Nowal")))
    texts = (name, note("po-0001", "Potomci Nowalů z {os-0001}."), story("Jan Nowal byl rybář.", RECORD))
    es = (*told("Jan, syn Nowalův"), *texts, *misreading(*scope))

    assert fired(tmp_path / "k6", "K6", *es) == []
    assert {ids[0] for ids in fired(tmp_path / "text", "misread_text", *es)} == {
        RECORD,
        "tv-000001",
        "po-0001",
        "za-0001",
    }


def test_misread_text_quiet_where_the_scope_does_not_reach(tmp_path: Path) -> None:
    es = (*told("Jan Nowak"), note("po-0001", "Jiný rod Nowalů."), story("Jan Nowal, soused."), *misreading(RECORD))
    assert fired(tmp_path, "misread_text", *es) == []


def test_misread_text_quiet_on_correct_texts_and_dates(tmp_path: Path) -> None:
    assert fired(tmp_path / "name", "misread_text", *told("Jan Nowak"), *misreading(reading="Nowa")) == []
    date = misreading(reading="1. 5. 1801", correct="7. 5. 1801", field=MisreadingField.DATE)
    assert fired(tmp_path / "date", "misread_text", *told("narozen 1. 5. 1801"), *date) == []


# --- superseded_basis ---


def because(id: str) -> Attribution:
    return evolve(attr(), reasoning=ReasoningId(id))


@pytest.mark.parametrize("state", [ReasoningState.SUPERSEDED, ReasoningState.WITHDRAWN])
def test_superseded_basis_fires_on_a_reasoning(tmp_path: Path, state: ReasoningState) -> None:
    es = (
        *known(),
        *known(CHILD),
        reasoning("uv-0001", state),
        evolve(fact(FactKind.BIRTH, "tv-000001", P), attribution=because("uv-0001")),
        evolve(identification("zt-0009", PERSONA, CHILD), state="proposed", reasoning=ReasoningId("uv-0001")),
        evolve(parent_child("vz-000001", P, CHILD, preferred=True), attribution=because("uv-0001")),
        evolve(couple("vz-000002", P), attribution=because("uv-0001")),
    )
    expected = [(id, "uv-0001") for id in ("tv-000001", "vz-000001", "vz-000002", "zt-0009")]
    assert fired(tmp_path, "superseded_basis", *es) == expected


def married() -> Couple:
    """Its only evidence is at the wedding."""
    wedding = CoupleEvent(kind=CoupleEventKind.MARRIAGE, certainty=Certainty.PROBABLE, evidence=(evidence_ref(P),))
    return couple("vz-000002", P, events=(wedding,), evidence=())


@pytest.mark.parametrize("scope", [(), (RECORD,), (PERSONA,)])
def test_superseded_basis_fires_on_a_misread_record(tmp_path: Path, scope: tuple[str, ...]) -> None:
    es = (
        *written("Jan Nowal"),
        person(CHILD),
        *misreading(*scope),
        fact(FactKind.BIRTH, "tv-000001", P),
        fact(FactKind.DEATH, "tv-000002", P, evidence=ON_RECORD),
        parent_child("vz-000001", P, CHILD, preferred=True, evidence=(evidence_ref(P),)),
        married(),
    )
    expected = [(id, "zc-0001") for id in ("tv-000001", "tv-000002", "vz-000001", "vz-000002", "zt-0001")]
    assert fired(tmp_path, "superseded_basis", *es) == expected


def test_superseded_basis_counts_only_who_carries_the_reading(tmp_path: Path) -> None:
    """Another person of the misread record is not affected."""
    es = (
        *written("Jan Nowal"),
        person(WIFE, Sex.F),
        persona("vy-000009", RECORD),
        identification("zt-0009", "vy-000009", WIFE),
        *misreading(RECORD),
        fact(FactKind.BIRTH, "tv-000001", WIFE, evidence=(EvidenceRef(record=RECORD, persona=PersonaId("vy-000009")),)),
    )
    assert fired(tmp_path, "superseded_basis", *es) == [("zt-0001", "zc-0001")]


@pytest.mark.parametrize("scope", [(), (RECORD,), (PERSONA,)])
def test_superseded_basis_quiet_once_the_persona_is_corrected(tmp_path: Path, scope: tuple[str, ...]) -> None:
    es = (
        *written("Jan Nowak"),
        *misreading(*scope),
        fact(FactKind.BIRTH, "tv-000001", P),
        fact(FactKind.DEATH, "tv-000002", P, evidence=ON_RECORD),
    )
    assert fired(tmp_path, "superseded_basis", *es) == []


def test_superseded_basis_quiet(tmp_path: Path) -> None:
    es = (
        *written("Jan Nowak"),
        *known(WIFE, Sex.F),
        persona("vy-000009", RECORD),
        *misreading("vy-000009"),  # somebody else in the same record
        reasoning("uv-0002", ReasoningState.WITHDRAWN),
        evolve(fact(FactKind.BIRTH, "tv-000001", P), attribution=because("uv-0001")),
        fact(FactKind.DEATH, "tv-000002", P),
        evolve(note("po-0001", "Poznámka"), attribution=because("uv-0002")),  # not a conclusion
    )
    assert fired(tmp_path, "superseded_basis", *es) == []


def test_superseded_basis_quiet_on_what_was_already_rejected(tmp_path: Path) -> None:
    es = (
        *written("Jan Nowal"),
        *misreading(RECORD),
        fact(FactKind.BIRTH, "tv-000001", P, certainty=Certainty.DISPROVED),
    )
    assert fired(tmp_path, "superseded_basis", *es) == [("zt-0001", "zc-0001")]


# --- redirected_mark ---


def redirected(root: Path, text: str, *new: str) -> list[ResearchWarning]:
    project = make_project(root, person(P))
    with open_store(project) as store:
        with store.transaction() as tx:
            tx.add_redirect(IdRedirect(old=PersonId("os-0009"), new=tuple(PersonId(n) for n in new)))
            tx.put(note("po-0001", text))
        return list(check_warnings(store, project, "redirected_mark"))


def test_redirected_mark_fires(tmp_path: Path) -> None:
    (found,) = redirected(tmp_path, "O {os-0009|Janovi} a zase {os-0009}.", P)
    assert found.ids == ("po-0001", "os-0009")
    assert P in found.message


def test_redirected_mark_fires_on_a_deleted_target(tmp_path: Path) -> None:
    (found,) = redirected(tmp_path, "O {os-0009}.")
    assert found.ids == ("po-0001", "os-0009")


def test_redirected_mark_quiet(tmp_path: Path) -> None:
    assert redirected(tmp_path, "O {os-0001}, dříve os-0009.", P) == []


# --- parent_sex_unknown ---


def test_parent_sex_unknown_fires(tmp_path: Path) -> None:
    es = (*known(CHILD), person(P, Sex.U), parent_child("vz-000001", P, CHILD))
    assert fired(tmp_path, "parent_sex_unknown", *es) == [(P, "vz-000001")]


def test_parent_sex_unknown_quiet(tmp_path: Path) -> None:
    es = (
        *known(CHILD),
        person(P),
        person(WIFE, Sex.U),
        person("os-0004", Sex.U),
        parent_child("vz-000001", P, CHILD, preferred=True),
        parent_child("vz-000002", WIFE, CHILD, kind=ParentKind.STEP),
        parent_child("vz-000003", "os-0004", CHILD, certainty=Certainty.DISPROVED),
    )
    assert fired(tmp_path, "parent_sex_unknown", *es) == []


# --- child_order ---


def family(*links: Entity, partners: tuple[str, str | None] = (P, WIFE)) -> tuple[Entity, ...]:
    pair = evolve(couple("vz-000009", *partners), child_order=(PersonId(CHILD),))
    return (*known(), person(WIFE, Sex.F), *known(CHILD), *links, pair)


FATHER_LINK = parent_child("vz-000001", P, CHILD, preferred=True)
MOTHER_LINK = parent_child("vz-000002", WIFE, CHILD, preferred=True)


def test_child_order_fires(tmp_path: Path) -> None:
    assert fired(tmp_path, "child_order", *family(FATHER_LINK)) == [("vz-000009", CHILD)]


def test_child_order_names_only_the_missing_link(tmp_path: Path) -> None:
    (found,) = warnings(tmp_path, *family(FATHER_LINK), only="child_order")
    assert WIFE in found.message and P not in found.message


def test_child_order_fires_when_the_link_is_disproved(tmp_path: Path) -> None:
    wrong = parent_child("vz-000002", WIFE, CHILD, certainty=Certainty.DISPROVED)
    assert fired(tmp_path, "child_order", *family(FATHER_LINK, wrong)) == [("vz-000009", CHILD)]


def test_child_order_quiet(tmp_path: Path) -> None:
    assert fired(tmp_path, "child_order", *family(FATHER_LINK, MOTHER_LINK)) == []


def test_child_order_quiet_with_one_known_partner(tmp_path: Path) -> None:
    assert fired(tmp_path, "child_order", *family(FATHER_LINK, partners=(P, None))) == []


# --- the whole check ---


def test_rules_are_named_once() -> None:
    names = [name for name, _ in RULES]
    assert len(set(names)) == len(names)


def test_warnings_come_in_the_order_of_rules_and_ids(tmp_path: Path) -> None:
    """Every rule reports under its own name; IDs are ordered by number."""
    es: list[Entity] = [*known(CHILD), person("os-10000", Sex.U), person("os-9999", Sex.U)]
    es += [parent_child(f"vz-{n:06d}", who, CHILD) for n, who in ((1, "os-10000"), (2, "os-9999"))]
    es += [evolve(person("os-0005"), display_name="Jan z mlýna")]
    found = warnings(tmp_path, *es)
    assert [(w.rule, w.ids[0]) for w in found] == [
        ("K15", "os-0005"),
        ("parent_sex_unknown", "os-9999"),
        ("parent_sex_unknown", "os-10000"),
        ("source_incomplete", "zd-0001"),
    ]


def test_a_broken_file_does_not_stop_the_check(tmp_path: Path) -> None:
    """The integrity rules report it; the warnings on the rest still come."""
    project = make_project(
        tmp_path,
        *informed(P, 1, InformationQuality.SECONDARY),
        shown_as("Jan z mlýna")[0],
        surname("pj-0001", "Novák", ("novak",)),
        record("ci-000009", "zd-0001"),
        persona("vy-000009", "ci-000009", "Novák", "pj-0001"),
        fact(FactKind.BIRTH, "tv-000001", P, value=on("1801"), certainty=Certainty.DOCUMENTED),
        search("hl-0001"),
    )
    for path in ("source/zd-0001", "record/ci-000001", "record/ci-000009", "persona/vy-000001"):
        (tmp_path / "data" / f"{path}.json").write_text("{", encoding="utf-8")
    with open_store(project) as store:
        assert store.integrity()
        assert [w.rule for w in check_warnings(store, project)] == ["K15", "debt_open_search"]


def test_the_check_sees_a_change(tmp_path: Path) -> None:
    """Entities are kept for one check only."""
    project = make_project(tmp_path, *shown_as("Jan z mlýna"))
    with open_store(project) as store:
        assert [w.rule for w in check_warnings(store, project)] == ["K15", "source_incomplete"]
        with store.transaction() as tx:
            tx.put(person(P))
        assert store.get_as(Person, PersonId(P)).display_name is None
        assert [w.rule for w in check_warnings(store, project)] == ["source_incomplete"]
