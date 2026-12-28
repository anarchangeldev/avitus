"""Candidates for the identification of a persona (K3), over invented people."""

import json
from pathlib import Path

import pytest

from rodokmen.cli import main
from rodokmen.matching import (
    PROPOSE_MIN,
    Candidate,
    CandidateScore,
    ScoringCache,
    persona_candidates,
    score_candidates,
)
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import AttributeValue, EventValue, NameValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    AgeQualifier,
    Certainty,
    DetailKind,
    FactKind,
    IdentificationState,
    NameKind,
    PersonaRole,
    RecordKind,
    Sex,
)
from rodokmen.model.ids import EntityId, FactId, PersonaId, PersonId, PlaceId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import (
    Age,
    AgeDetail,
    DateDetail,
    PersonaDetail,
    PersonaName,
    PersonName,
    PlaceDetail,
    PlaceRef,
)
from tests.factories import (
    attr,
    evidence_chain,
    fact,
    identification,
    person,
    place,
    record,
    source,
    surname,
)
from tests.project import make_project, open_store

PERSONA = PersonaId("vy-009001")
HERE = PlaceRef(place=PlaceId("mi-0001"))
REGISTER = surname("pj-0001", "Vondráček", ("vondrack",))


def asked(
    *,
    given: str | None = "Jan",
    name: str = "Vondráček",
    role: PersonaRole = PersonaRole.GROOM,
    age: int | None = 25,
    date: str | None = "1850",
    kind: RecordKind = RecordKind.MARRIAGE,
    at: PlaceRef | None = None,
    register: str = "pj-0001",
    details: tuple[PersonaDetail, ...] = (),
    ages: tuple[Age, ...] = (),
) -> tuple[Entity, ...]:
    """The persona without identification, with its record."""
    base = record("ci-009001", "zd-0001", kind)
    stated = () if age is None else (AgeDetail(kind=DetailKind.AGE, value=Age(original=f"{age} let", years=age)),)
    original = f"{given or ''} {name}".strip()
    written = PersonaName(original=original, given=given, surname=name, surname_id=SurnameId(register))
    return (
        source("zd-0001"),
        Record.model_validate({**dict(base), "date": None if date is None else parse_cs(date), "place": at}),
        Persona(
            id=PERSONA,
            record=base.id,
            role=role,
            names=(written,),
            details=(*(AgeDetail(kind=DetailKind.AGE, value=a) for a in ages), *stated, *details),
            attribution=attr(),
        ),
    )


def known(
    id: str,
    *,
    given: str | None = "Jan",
    name: str = "Vondráček",
    born: str | None = None,
    birth_place: PlaceRef | None = None,
    sex: Sex = Sex.M,
    name_kind: NameKind = NameKind.BIRTH,
    certainty: Certainty = Certainty.PROBABLE,
    negated: bool = False,
    surname_id: str | None = None,
) -> tuple[Entity, ...]:
    """A person with a name and possibly a birth."""
    number = 10 * int(id.removeprefix("os-"))
    value = NameValue(
        name=PersonName.model_validate({"kind": name_kind, "given": given, "surname": name, "surname_id": surname_id})
    )
    out: list[Entity] = [
        *evidence_chain(id),
        person(id, sex),
        fact(FactKind.NAME, f"tv-{number + 1:06d}", id, value=value, certainty=certainty, negated=negated),
    ]
    if born is not None or birth_place is not None:
        date = parse_cs(born) if born is not None else None
        out.append(fact(FactKind.BIRTH, f"tv-{number + 2:06d}", id, value=EventValue(date=date, place=birth_place)))
    return tuple(out)


def candidates(tmp_path: Path, *entities: Entity, register: Surname = REGISTER) -> dict[str, Candidate]:
    project = make_project(tmp_path, register, place("mi-0001"), *entities)
    with open_store(project) as store:
        return {str(c.person.id): c for c in persona_candidates(store, PERSONA)}


def test_given_name_and_birth_year_from_age(tmp_path: Path) -> None:
    found = candidates(tmp_path, *asked(), *known("os-0001", born="1825"))
    candidate = found["os-0001"]
    assert candidate.score == 6 == PROPOSE_MIN
    assert candidate.reasons == ("křestní jméno", "rok narození")
    assert (candidate.person.name, candidate.person.years) == ("Jan Vondráček", "* 1825")


@pytest.mark.parametrize(
    ("born", "score"), [("1822", 6), ("1828", 6), ("1832", 4), ("1836", 4), ("1837", None), ("1840", None)]
)
def test_birth_year_tolerance(tmp_path: Path, born: str, score: int | None) -> None:
    """25 years in 1850 = born 1824–1826."""
    found = candidates(tmp_path, *asked(), *known("os-0001", born=born))
    assert (found["os-0001"].score if found else None) == score


def test_unknown_birth_year_scores_nothing(tmp_path: Path) -> None:
    found = candidates(tmp_path / "a", *asked(), *known("os-0001"), *known("os-0002", born="1825"))
    assert found["os-0001"].score == 3
    without = candidates(tmp_path / "b", *asked(age=None), *known("os-0001", born="1700"))
    assert without["os-0001"].score == 3


def test_child_at_baptism_takes_the_year_of_the_record(tmp_path: Path) -> None:
    child = asked(role=PersonaRole.CHILD, age=None, kind=RecordKind.BIRTH)
    found = candidates(tmp_path, *child, *known("os-0001", born="1851"), *known("os-0002", born="1825"))
    assert {k: v.score for k, v in found.items()} == {"os-0001": 6}


@pytest.mark.parametrize(
    ("given", "score", "reason"),
    [("JAN", 3, "křestní jméno"), ("Janek", 1, "podobné křestní jméno"), ("Josef", 0, None)],
)
def test_given_name(tmp_path: Path, given: str, score: int, reason: str | None) -> None:
    found = candidates(tmp_path, *asked(age=None), *known("os-0001", given=given))
    assert found["os-0001"].score == score
    assert found["os-0001"].reasons == ((reason,) if reason else ())


def test_place_of_birth_or_residence(tmp_path: Path) -> None:
    residence = fact(FactKind.RESIDENCE, "tv-000023", "os-0002", value=AttributeValue(place=HERE))
    found = candidates(
        tmp_path,
        *asked(age=None, at=HERE),
        *known("os-0001", birth_place=HERE),
        *known("os-0002"),
        residence,
        *known("os-0003"),
    )
    assert {k: v.score for k, v in found.items()} == {"os-0001": 5, "os-0002": 5, "os-0003": 3}
    assert "místo" in found["os-0001"].reasons


def dated(kind: DetailKind, text: str) -> DateDetail:
    return DateDetail.model_validate({"kind": kind, "value": parse_cs(text)})


def placed(kind: DetailKind, at: str = "mi-0001") -> PlaceDetail:
    return PlaceDetail.model_validate({"kind": kind, "value": PlaceRef(place=PlaceId(at))})


def test_event_date_stands_for_a_missing_record_date(tmp_path: Path) -> None:
    detail = (dated(DetailKind.EVENT_DATE, "1850"),)
    found = candidates(tmp_path / "a", *asked(date=None, details=detail), *known("os-0001", born="1825"))
    assert found["os-0001"].score == 6
    child = asked(role=PersonaRole.CHILD, age=None, kind=RecordKind.BIRTH, date=None, details=detail)
    found = candidates(tmp_path / "b", *child, *known("os-0001", born="1850"))
    assert found["os-0001"].score == 6


def test_record_date_wins_over_event_date(tmp_path: Path) -> None:
    detail = (dated(DetailKind.EVENT_DATE, "1900"),)
    found = candidates(tmp_path, *asked(details=detail), *known("os-0001", born="1825"))
    assert found["os-0001"].score == 6


def test_birth_date_detail_wins_over_age(tmp_path: Path) -> None:
    """The age says born about 1825, the stated birth date 1801."""
    detail = (dated(DetailKind.BIRTH_DATE, "1801"),)
    found = candidates(tmp_path, *asked(details=detail), *known("os-0001", born="1801"), *known("os-0002", born="1825"))
    assert {k: v.score for k, v in found.items()} == {"os-0001": 6}


@pytest.mark.parametrize(
    ("kind", "score"),
    [
        (DetailKind.EVENT_PLACE, 5),
        (DetailKind.RESIDENCE, 5),
        (DetailKind.BIRTH_PLACE, 5),
        (DetailKind.DEATH_PLACE, 5),
        (DetailKind.ORIGIN, 3),
    ],
)
def test_place_of_a_persona_detail(tmp_path: Path, kind: DetailKind, score: int) -> None:
    found = candidates(tmp_path, *asked(age=None, details=(placed(kind),)), *known("os-0001", birth_place=HERE))
    assert found["os-0001"].score == score


def test_place_counts_once_and_only_from_a_fact_that_holds(tmp_path: Path) -> None:
    everywhere = (placed(DetailKind.EVENT_PLACE), placed(DetailKind.RESIDENCE), placed(DetailKind.BIRTH_PLACE))
    gone = fact(
        FactKind.RESIDENCE,
        "tv-000023",
        "os-0002",
        value=AttributeValue(place=HERE),
        certainty=Certainty.DISPROVED,
    )
    found = candidates(
        tmp_path,
        *asked(age=None, at=HERE, details=everywhere),
        *known("os-0001", birth_place=HERE),
        *known("os-0002"),
        gone,
    )
    assert {k: v.score for k, v in found.items()} == {"os-0001": 5, "os-0002": 3}


def test_scores_without_the_lines_of_persons(tmp_path: Path) -> None:
    project = make_project(tmp_path, REGISTER, *asked(), *known("os-0001", born="1825"))
    with open_store(project) as store:
        assert score_candidates(store, PERSONA) == (
            CandidateScore(person=PersonId("os-0001"), score=6, reasons=("křestní jméno", "rok narození")),
        )


def test_shared_cache_reads_the_facts_of_a_person_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, REGISTER, *asked(), *known("os-0001", born="1825"))
    with open_store(project) as store, store.read():
        read: list[EntityId] = []
        get = store.get

        def counted(id: EntityId) -> Entity:
            read.append(id)
            return get(id)

        monkeypatch.setattr(store, "get", counted)
        cache = ScoringCache()
        first = score_candidates(store, PERSONA, cache)
        assert score_candidates(store, PERSONA, cache) == first == score_candidates(store, PERSONA)
        facts = [i for i in read if isinstance(i, FactId)]
        assert len(facts) == 2 * len(set(facts))  # once for the shared cache, once without it


@pytest.mark.parametrize(
    ("qualifier", "born", "score"),
    [
        (AgeQualifier.MORE_THAN, "1790", 6),  # older than 25: nothing limits how early
        (AgeQualifier.MORE_THAN, "1840", None),
        (AgeQualifier.LESS_THAN, "1845", 6),  # younger than 25: nothing limits how late
        (AgeQualifier.LESS_THAN, "1800", None),
        (AgeQualifier.ABOUT, "1790", None),
    ],
)
def test_age_qualifier_opens_one_end(tmp_path: Path, qualifier: AgeQualifier, born: str, score: int | None) -> None:
    age = Age(original="25 let", years=25, qualifier=qualifier)
    found = candidates(tmp_path, *asked(age=None, ages=(age,)), *known("os-0001", born=born))
    assert (found["os-0001"].score if found else None) == score


def test_first_readable_age_counts(tmp_path: Path) -> None:
    ages = (Age(original="dospělý"), Age(original="25 let", years=25))
    found = candidates(tmp_path, *asked(age=None, ages=ages), *known("os-0001", born="1825"))
    assert found["os-0001"].score == 6


@pytest.mark.parametrize(
    ("born", "score"),
    [
        ("před 1800", None),
        ("před 1820", 4),
        ("před 1900", 6),
        ("po 1826", 6),
        ("po 1832", 4),
        ("po 1840", None),
        ("mezi 1800 a 1823", 6),
        ("mezi 1810 a 1818", 4),
        ("mezi 1700 a 1800", None),
        ("asi 1825", 6),
        ("asi 1840", None),
    ],
)
def test_open_range_and_approximate_birth_of_a_person(tmp_path: Path, born: str, score: int | None) -> None:
    """25 years in 1850 = born 1824–1826."""
    found = candidates(tmp_path, *asked(), *known("os-0001", born=born))
    assert (found["os-0001"].score if found else None) == score


def statements(tmp_path: Path, persons: int, at: PlaceRef | None) -> int:
    """SQL statements of one scoring with a warm cache; every person lived in the village of the record."""
    people: list[Entity] = []
    for n in range(1, persons + 1):
        people += known(f"os-{n:04d}", born="1825")
        people.append(fact(FactKind.RESIDENCE, f"tv-{10 * n + 3:06d}", f"os-{n:04d}", value=AttributeValue(place=HERE)))
    project = make_project(tmp_path, REGISTER, place("mi-0001"), *asked(at=at), *people)
    with open_store(project) as store, store.read():
        cache = ScoringCache()
        first = score_candidates(store, PERSONA, cache)
        run: list[str] = []
        store.conn.set_trace_callback(run.append)
        assert score_candidates(store, PERSONA, cache) == first
        assert len(first) == persons and first[0].score == (6 if at is None else 8)
    return len(run)


@pytest.mark.parametrize("at", [None, HERE])
def test_queries_do_not_grow_with_the_number_of_persons(tmp_path: Path, at: PlaceRef | None) -> None:
    assert statements(tmp_path / "a", 2, at) == statements(tmp_path / "b", 20, at)


@pytest.mark.parametrize("same_store", [True, False])
def test_cache_forgets_what_a_write_made_stale(tmp_path: Path, same_store: bool) -> None:
    born = fact(FactKind.BIRTH, "tv-000012", "os-0001", value=EventValue(date=parse_cs("1832")))
    project = make_project(tmp_path, REGISTER, *asked(), *known("os-0001", born="1825"))
    cache = ScoringCache()
    with open_store(project) as store:
        assert [c.score for c in score_candidates(store, PERSONA, cache)] == [6]
        with open_store(project) as other, (store if same_store else other).transaction() as tx:
            tx.put(born)
        assert [c.score for c in score_candidates(store, PERSONA, cache)] == [4]


def test_cache_is_not_shared_between_projects(tmp_path: Path) -> None:
    cache = ScoringCache()
    for folder, born, score in (("a", "1825", 6), ("b", "1832", 4)):
        project = make_project(tmp_path / folder, REGISTER, *asked(), *known("os-0001", born=born))
        with open_store(project) as store:
            assert [c.score for c in score_candidates(store, PERSONA, cache)] == [score]


def test_sorted_by_score_then_id(tmp_path: Path) -> None:
    found = candidates(
        tmp_path, *asked(), *known("os-0001"), *known("os-0002", born="1825"), *known("os-0003", born="1826")
    )
    assert list(found) == ["os-0002", "os-0003", "os-0001"]


@pytest.mark.parametrize(
    ("state", "listed"),
    [
        (IdentificationState.ACCEPTED, False),
        (IdentificationState.REJECTED, False),
        (IdentificationState.PROPOSED, True),
    ],
)
def test_decided_identification_leaves_the_person_out(tmp_path: Path, state: IdentificationState, listed: bool) -> None:
    decided = identification("zt-0901", PERSONA, "os-0001", state)
    found = candidates(tmp_path, *asked(), *known("os-0001"), *known("os-0002"), decided)
    assert set(found) == ({"os-0001", "os-0002"} if listed else {"os-0002"})


@pytest.mark.parametrize(
    ("role", "name", "sexes"),
    [
        (PersonaRole.BRIDE, "Vondráček", {"os-0002", "os-0003"}),
        (PersonaRole.MENTION, "Vondráčková", {"os-0002", "os-0003"}),
        (PersonaRole.FATHER, "Vondráček", {"os-0001", "os-0003"}),
        (PersonaRole.MENTION, "Vondráček", {"os-0001", "os-0002", "os-0003"}),
    ],
)
def test_sex_must_be_compatible(tmp_path: Path, role: PersonaRole, name: str, sexes: set[str]) -> None:
    people = (*known("os-0001"), *known("os-0002", sex=Sex.F), *known("os-0003", sex=Sex.U))
    assert set(candidates(tmp_path, *asked(role=role, name=name), *people)) == sexes


def test_only_names_that_hold(tmp_path: Path) -> None:
    found = candidates(
        tmp_path,
        *asked(),
        *known("os-0001", certainty=Certainty.DISPROVED),
        *known("os-0002", negated=True),
        *known("os-0003", name_kind=NameKind.HOUSE_NAME),
        *known("os-0004", name="Lhoták"),
        *known("os-0005", name_kind=NameKind.MARRIED),
    )
    assert set(found) == {"os-0005"}


def test_other_spelling_needs_the_register(tmp_path: Path) -> None:
    """`surname_stem` keeps W and V apart; a surname with both stems or the surname_id joins them."""
    both = surname("pj-0001", "Vondráček", ("vondrack", "wondrack"))
    other = surname("pj-0003", "Vandrovec", ("vandrovc",))
    people = (
        *known("os-0001", name="Wondraczek"),
        *known("os-0002", name="Vondrouš", surname_id="pj-0001"),
        *known("os-0003", name="Vandrovec", surname_id="pj-0003"),
    )
    assert set(candidates(tmp_path / "a", *asked(), other, *people)) == {"os-0002"}
    assert set(candidates(tmp_path / "b", *asked(), other, *people, register=both)) == {"os-0001", "os-0002"}


def test_surname_without_letters_matches_nobody(tmp_path: Path) -> None:
    empty = surname("pj-0004", "??", ("",))
    persona = asked(name="??", register="pj-0004")
    assert candidates(tmp_path, *persona, *known("os-0001", name="??"), register=empty) == {}


def test_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    people = [e for n in range(1, 13) for e in known(f"os-{n:04d}", born="1825")]
    make_project(tmp_path, REGISTER, *asked(), *people)
    monkeypatch.chdir(tmp_path)

    def output(*argv: str) -> tuple[int, str]:
        with pytest.raises(SystemExit) as exit_info:
            main(list(argv))
        return int(str(exit_info.value.code)), capsys.readouterr().out

    code, out = output("persona", "candidates", PERSONA)
    data = json.loads(out)
    assert (code, data["persona"], len(data["candidates"]["items"]), data["candidates"]["more"]) == (0, PERSONA, 10, 2)
    code, out = output("persona", "candidates", PERSONA, "--detail")
    assert len(json.loads(out)["candidates"]["items"]) == 12
    code, out = output("--text", "persona", "candidates", PERSONA)
    assert "os-0001 Jan Vondráček (* 1825): 6 b. – křestní jméno, rok narození" in out
    assert "a další: 2" in out
    code, out = output("persona", "candidates", "os-0001")
    assert (code, json.loads(out)["error"]) == (2, "wrong_kind")


@pytest.mark.parametrize(
    ("asked_for", "theirs", "sex"),
    [("Johann", "Jan", Sex.M), ("Catharina", "Kateřina", Sex.F), ("Adalbert", "Vojtěch", Sex.M)],
)
def test_variant_of_a_given_name(tmp_path: Path, asked_for: str, theirs: str, sex: Sex) -> None:
    """The same name in another language counts, but less than the same word: with the surname and the year of birth
    alone it is not enough for a proposal."""
    role = PersonaRole.BRIDE if sex is Sex.F else PersonaRole.GROOM
    found = candidates(
        tmp_path, *asked(given=asked_for, role=role), *known("os-0001", given=theirs, born="1825", sex=sex)
    )
    candidate = found["os-0001"]
    assert candidate.score == 5 < PROPOSE_MIN
    assert candidate.reasons == ("obdoba křestního jména", "rok narození")


@pytest.mark.parametrize(
    ("given", "theirs", "differs"),
    [
        ("Johann", "Jan", False),
        ("Johann Nepomuk", "Jan Nepomuk", False),
        ("Jan", "Jakub", True),
        ("Anna", "Johanna", True),
        ("Johann", "Jakob", True),
    ],
)
def test_variants_are_not_different_names(tmp_path: Path, given: str, theirs: str, differs: bool) -> None:
    project = make_project(
        tmp_path, REGISTER, place("mi-0001"), *asked(given=given), *known("os-0001", given=theirs, born="1825")
    )
    with open_store(project) as store:
        (candidate,) = score_candidates(store, PERSONA)
    assert candidate.given_differs is differs
    assert ("obdoba křestního jména" in candidate.reasons) is not differs


def test_exact_day_of_birth_finds_another_surname(tmp_path: Path) -> None:
    """A daughter of the first marriage under the name of her stepfather."""
    day = (dated(DetailKind.BIRTH_DATE, "3. 5. 1825"),)
    found = candidates(
        tmp_path,
        *asked(age=None, details=day),
        *known("os-0001", name="Hrnčíř", born="3. 5. 1825"),
        *known("os-0002", name="Hrnčíř", born="4. 5. 1825"),
        *known("os-0003", name="Hrnčíř", given="Karel", born="3. 5. 1825"),
        *known("os-0004", name="Hrnčíř", born="3. 5. 1825", sex=Sex.F),
        *known("os-0005", name="Hrnčíř", born="1825"),
        *known("os-0006", name="Hrnčíř", given="Johann", born="3. 5. 1825"),
    )
    assert {k: v.score for k, v in found.items()} == {"os-0001": 6, "os-0006": 5}
    assert found["os-0001"].reasons == ("křestní jméno", "přesný den narození")


def test_a_child_at_its_own_baptism_is_not_sought_by_the_day(tmp_path: Path) -> None:
    child = asked(
        role=PersonaRole.CHILD, age=None, kind=RecordKind.BIRTH, details=(dated(DetailKind.BIRTH_DATE, "3. 5. 1825"),)
    )
    assert not candidates(tmp_path, *child, *known("os-0001", name="Hrnčíř", born="3. 5. 1825"))


def test_a_rejected_person_of_the_same_day_is_left_out(tmp_path: Path) -> None:
    rejected = identification("zt-000001", PERSONA, "os-0001", IdentificationState.REJECTED)
    day = (dated(DetailKind.BIRTH_DATE, "3. 5. 1825"),)
    asked_for = asked(age=None, details=day)
    assert not candidates(tmp_path, *asked_for, *known("os-0001", name="Hrnčíř", born="3. 5. 1825"), rejected)
