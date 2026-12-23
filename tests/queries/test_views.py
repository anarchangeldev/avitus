"""The lines and references listings are built from."""

from datetime import date
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeValue, EventValue, NameValue
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    FactKind,
    IdentificationState,
    LeadState,
    NameKind,
    NoteKind,
    PersonaRole,
    ReasoningKind,
    ReasoningState,
    SearchResult,
)
from rodokmen.model.ids import (
    FactId,
    LeadId,
    NoteId,
    PersonaId,
    PersonId,
    PlaceId,
    ReasoningId,
    RecordId,
    SearchId,
)
from rodokmen.model.research import Reasoning
from rodokmen.model.values import Age, PersonName, PlaceRef
from rodokmen.queries.views import (
    DEFAULT_LIMIT,
    Clipped,
    FactLine,
    LeadRef,
    NoteRef,
    PersonaLine,
    PersonRef,
    ReasoningRef,
    SearchLine,
    clip,
    fact_line,
    lead_ref,
    note_ref,
    person_ref,
    persona_line,
    reasoning_ref,
    search_line,
)
from tests.factories import (
    attr,
    evidence_chain,
    evidence_ref,
    fact,
    identification,
    lead,
    note,
    person,
    persona,
    place,
    record,
    search,
    source,
    surname,
)
from tests.project import make_project, open_store


def year(text: str) -> GenDate:
    return parse_cs(text)


def lines(tmp_path: Path, *facts: str) -> dict[str, FactLine]:
    village = PlaceRef(place=PlaceId("mi-0001"), original="Testow", house_number="12")
    everything = (
        fact(FactKind.NAME, "tv-000001", "os-0001", value=NameValue(name=PersonName(given="Jan", surname="Novák"))),
        fact(
            FactKind.BIRTH,
            "tv-000002",
            "os-0001",
            value=EventValue(date=year("1801"), place=village),
            certainty=Certainty.DOCUMENTED,
            preferred=True,
        ),
        fact(
            FactKind.OCCUPATION,
            "tv-000003",
            "os-0001",
            value=AttributeValue(text="sedlák", period=Period(start=year("1850"), end=year("1870"))),
        ),
        fact(
            FactKind.DEATH,
            "tv-000004",
            "os-0001",
            value=EventValue(
                date=year("asi 1870"),
                place=PlaceRef(original="Testov", house_number="č. 3", uncertain=True),
                age=Age(original="69 let", years=69),
                cause="tyfus",
            ),
        ),
        fact(
            FactKind.BURIAL,
            "tv-000005",
            "os-0001",
            value=EventValue(),
            negated=True,
            evidence=(SearchId("hl-0001"),),
        ),
    )
    project = make_project(
        tmp_path,
        person("os-0001"),
        place("mi-0001", "Testov"),
        search("hl-0001", SearchResult.NOT_FOUND, with_evidence=True),
        *evidence_chain("os-0001"),
        *everything,
    )
    with open_store(project) as store:
        kept = [f for f in everything if f.id in facts]
        return {str(f.id): fact_line(store, f) for f in kept}


def test_name_line(tmp_path: Path) -> None:
    line = lines(tmp_path, "tv-000001")["tv-000001"]
    assert line.text == "Jan Novák"
    assert (line.id, line.kind, line.name_kind) == (FactId("tv-000001"), FactKind.NAME, NameKind.BIRTH)
    assert line.evidence == (str(evidence_ref("os-0001").persona),)


def test_event_line_with_place(tmp_path: Path) -> None:
    line = lines(tmp_path, "tv-000002")["tv-000002"]
    assert line.text == "1801, Testov („Testow“) č. 12"
    assert line.name_kind is None
    assert (line.certainty, line.preferred) == (Certainty.DOCUMENTED, True)


def test_attribute_line_with_period(tmp_path: Path) -> None:
    assert lines(tmp_path, "tv-000003")["tv-000003"].text == "sedlák 1850–1870"


def test_event_line_with_age_and_cause(tmp_path: Path) -> None:
    line = lines(tmp_path, "tv-000004")["tv-000004"]
    assert line.text == "asi 1870, Testov č. 3 (?), věk 69 let, příčina: tyfus"


def test_negated_line_says_so_and_cites_the_search(tmp_path: Path) -> None:
    line = lines(tmp_path, "tv-000005")["tv-000005"]
    assert line.text == "nenastalo"
    assert line.evidence == ("hl-0001",)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (AttributeValue(text="sedlák", period=Period(start=year("1850"))), "sedlák od 1850"),
        (AttributeValue(text="sedlák", period=Period(end=year("1870"))), "sedlák do 1870"),
        (AttributeValue(text="sedlák", date=year("1871")), "sedlák 1871"),
        (AttributeValue(place=PlaceRef(original="Testov"), date=year("1871")), "1871, Testov"),
    ],
)
def test_attribute_forms(tmp_path: Path, value: AttributeValue, text: str) -> None:
    occupation = fact(FactKind.OCCUPATION, "tv-000001", "os-0001", value=value)
    project = make_project(tmp_path, person("os-0001"), *evidence_chain("os-0001"), occupation)
    with open_store(project) as store:
        assert fact_line(store, occupation).text == text


@pytest.mark.parametrize(
    ("value", "description", "negated", "text"),
    [
        (EventValue(), None, False, "(bez údajů)"),
        (EventValue(), "podle vyprávění", False, "podle vyprávění"),
        (EventValue(), "b" * 121, False, "b" * 119 + "…"),
        (EventValue(date=year("1801")), "podle vyprávění", False, "1801"),
        (EventValue(), "podle vyprávění", True, "nenastalo: podle vyprávění"),
        (EventValue(date=parse_cs("vypočteno 1855")), None, False, "vypočteno 1855 (z věku, hledej ±2 roky)"),
    ],
)
def test_event_without_data(
    tmp_path: Path, value: EventValue, description: str | None, negated: bool, text: str
) -> None:
    born = evolve(
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=value),
        description=description,
        negated=negated,
    )
    project = make_project(tmp_path, person("os-0001"), *evidence_chain("os-0001"))
    with open_store(project) as store:
        assert fact_line(store, born).text == text


@pytest.mark.parametrize(
    ("name", "description", "text"),
    [
        (PersonName(), None, "(bez jména)"),
        (PersonName(), "jen přezdívka", "jen přezdívka"),
        (PersonName(period=Period(start=year("1850"))), None, "(bez jména) od 1850"),
        (PersonName(given="Jan", period=Period(start=year("1850"), end=year("1870"))), None, "Jan 1850–1870"),
    ],
)
def test_name_forms(tmp_path: Path, name: PersonName, description: str | None, text: str) -> None:
    named = evolve(fact(FactKind.NAME, "tv-000001", "os-0001", value=NameValue(name=name)), description=description)
    project = make_project(tmp_path, person("os-0001"), *evidence_chain("os-0001"))
    with open_store(project) as store:
        assert fact_line(store, named).text == text


def test_person_ref(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        person("os-0001"),
        *evidence_chain("os-0001"),
        fact(FactKind.NAME, "tv-000001", "os-0001", value=NameValue(name=PersonName(given="Jan", surname="Novák"))),
        fact(FactKind.BIRTH, "tv-000002", "os-0001", value=EventValue(date=year("1801"))),
    )
    with open_store(project) as store:
        ref = person_ref(store, PersonId("os-0001"))
    assert ref == PersonRef(id=PersonId("os-0001"), name="Jan Novák", years="* 1801")


def test_clip() -> None:
    items = tuple(range(12))
    assert DEFAULT_LIMIT == 10
    assert clip(items, DEFAULT_LIMIT) == Clipped[int](items=items[:10], more=2)
    assert clip(items, None) == Clipped[int](items=items, more=0)
    assert clip(list(items[:10]), DEFAULT_LIMIT) == Clipped[int](items=items[:10])


def test_long_texts_of_refs_are_cut() -> None:
    long = "a" * 121
    note = NoteRef(id=NoteId("po-0001"), kind=NoteKind.CONTEXT, text=long)
    reasoning = ReasoningRef(id=ReasoningId("uv-0001"), kind=ReasoningKind.DECISION, text=long)
    assert note.text == reasoning.text == "a" * 119 + "…"
    assert NoteRef(id=note.id, kind=note.kind, text="a" * 120).text == "a" * 120


def test_refs_of_research_entities(tmp_path: Path) -> None:
    long = "a" * 121
    reasoning = Reasoning(
        id=ReasoningId("uv-0001"),
        kind=ReasoningKind.DECISION,
        state=ReasoningState.VALID,
        text=long,
        attribution=attr(),
    )
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001"),
        person("os-0001"),
        lead("st-0001", "Stopa na mlýn"),
        note("po-0001", long),
        reasoning,
        search("hl-0001", SearchResult.NOT_FOUND, with_evidence=True),
    )
    with open_store(project) as store:
        assert lead_ref(store, LeadId("st-0001")) == LeadRef(
            id=LeadId("st-0001"), title="Stopa na mlýn", state=LeadState.NEW
        )
        assert note_ref(store, NoteId("po-0001")).text == "a" * 119 + "…"
        assert reasoning_ref(store, reasoning.id) == ReasoningRef(id=reasoning.id, kind=reasoning.kind, text=long)
        assert search_line(store, SearchId("hl-0001")) == SearchLine(
            id=SearchId("hl-0001"),
            goal="Najít křest Jana Testovského",
            started=date(2026, 1, 2),
            result=SearchResult.NOT_FOUND,
            coverage=1,
        )


ACCEPTED, PROPOSED, REJECTED = IdentificationState.ACCEPTED, IdentificationState.PROPOSED, IdentificationState.REJECTED


@pytest.mark.parametrize(
    ("states", "asked", "expected"),
    [
        ((("os-0001", PROPOSED), ("os-0002", ACCEPTED)), None, ACCEPTED),
        ((("os-0001", REJECTED), ("os-0002", PROPOSED)), None, PROPOSED),
        ((("os-0001", REJECTED),), None, None),
        ((), None, None),
        ((("os-0001", REJECTED), ("os-0002", ACCEPTED)), "os-0001", REJECTED),
        ((("os-0001", PROPOSED), ("os-0002", ACCEPTED)), "os-0001", PROPOSED),
        ((("os-0002", ACCEPTED),), "os-0001", None),
    ],
)
def test_persona_line(
    tmp_path: Path,
    states: tuple[tuple[str, IdentificationState], ...],
    asked: str | None,
    expected: IdentificationState | None,
) -> None:
    project = make_project(
        tmp_path,
        person("os-0001"),
        person("os-0002"),
        source("zd-0001"),
        record("ci-000001", "zd-0001"),
        persona("vy-000001", "ci-000001", surname="Novák", surname_id="pj-0001"),
        surname("pj-0001", "Novák", ("novak",)),
        *(identification(f"zt-{i:04d}", "vy-000001", who, state) for i, (who, state) in enumerate(states, 1)),
    )
    with open_store(project) as store:
        line = persona_line(store, PersonaId("vy-000001"), PersonId(asked) if asked else None)
    assert line == PersonaLine(
        id=PersonaId("vy-000001"),
        record=RecordId("ci-000001"),
        role=PersonaRole.PRINCIPAL,
        name="Jan Novák",
        state=expected,
    )
