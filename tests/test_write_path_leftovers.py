"""Small leftovers of the write path, the Czech words and the notes (plan 4, task 24)."""

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from pydantic import JsonValue

from rodokmen.cli import main
from rodokmen.commands.check import run_check_integrity
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, NameValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    FactKind,
    IdentificationState,
    InformationQuality,
    LeadState,
    PathMode,
    PathState,
    PersonaRole,
    ReasoningKind,
    ReasoningState,
    RequestState,
    SearchResult,
)
from rodokmen.model.ids import Agent, PersonId, ReasoningId, RequestId, SearchId, SurnameId
from rodokmen.model.kinds import Entity, entity_key
from rodokmen.model.log import LogEntry, SearchEndLog
from rodokmen.model.research import ArchiveRequest, Reasoning, ResearchPath, Search
from rodokmen.model.values import PersonaName, PersonName
from rodokmen.research.current import SEARCH_ENV, set_current_search
from rodokmen.rules.integrity import check_integrity
from rodokmen.storage import store as store_module
from rodokmen.storage.log import append_log, read_log
from rodokmen.storage.store import Store
from rodokmen.write import search as search_module
from rodokmen.write.finding import SearchEnd, SearchStep
from rodokmen.write.search import apply_search_step, finish_search_step
from tests.factories import (
    attr,
    evidence_chain,
    evidence_ref,
    fact,
    identification,
    index_of,
    lead,
    person,
    persona,
    record,
    search,
    source,
    surname,
)
from tests.project import make_project, open_store

P = "os-0001"
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=ZoneInfo("Europe/Prague"))


@pytest.fixture(autouse=True)
def no_search_from_outside(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SEARCH_ENV, raising=False)


type Cli = Callable[..., tuple[int, str]]


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Cli:
    def run(root: Path, *argv: str) -> tuple[int, str]:
        monkeypatch.chdir(root)
        with pytest.raises(SystemExit) as done:
            main(list(argv))
        return int(done.value.code or 0), capsys.readouterr().out

    return run


def _fail(*args: object, **kwargs: object) -> None:
    raise OSError(28, "No space left on device")


def loose_data() -> tuple[Entity, ...]:
    """A persona nobody is identified with, a proposal about it and a person it surely is (to be proposed)."""
    name = PersonaName(original="Jan Testov", given="Jan", surname="Testov", surname_id=SurnameId("pj-0001"))
    base = evolve(record("ci-009001", "zd-0001"), date=parse_cs("1800"))
    who = evolve(persona("vy-009001", "ci-009001"), role=PersonaRole.CHILD, names=(name,))
    person_name = NameValue(name=PersonName(given="Jan", surname="Testov"))
    return (
        surname("pj-0001", "Testov", ("testov",)),
        source("zd-0001"),
        base,
        who,
        person(P),
        person("os-0002"),
        *evidence_chain(P),
        fact(FactKind.NAME, "tv-000001", P, value=person_name),
        fact(FactKind.BIRTH, "tv-000002", P, value=EventValue(date=parse_cs("1800")), preferred=True),
        identification("zt-9001", "vy-009001", "os-0002", IdentificationState.PROPOSED),
    )


# --- 1: a new search that is not the current one ------------------------------------------------------------------


def test_start_says_the_new_search_is_not_current(tmp_path: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    make_project(tmp_path, search("hl-0005"))
    monkeypatch.setenv(SEARCH_ENV, "hl-0005")
    code, out = cli(tmp_path, "search", "start", "Najít křest", "--replace")
    note = json.loads(out)["note"]
    created = json.loads(out)["search"]
    assert code == 0 and "není aktuální" in note and "hl-0005" in note
    assert f"{SEARCH_ENV}={created}" in note


def test_start_without_the_variable_has_no_note(tmp_path: Path, cli: Cli) -> None:
    make_project(tmp_path, search("hl-0005"))
    set_current_search(tmp_path, SearchId("hl-0005"))
    code, out = cli(tmp_path, "search", "start", "Najít křest", "--replace")
    assert code == 0 and json.loads(out)["note"] is None


# --- 3: every line of the log is its own attempt ------------------------------------------------------------------


def test_one_failed_log_line_does_not_drop_the_next(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, source("zd-0001"), search("hl-0001", SearchResult.FOUND, with_evidence=True))
    calls: list[object] = []

    def flaky(root: Path, entry: LogEntry) -> None:
        calls.append(entry)
        if len(calls) == 1:
            _fail()
        append_log(root, entry)

    monkeypatch.setattr(search_module, "append_log", flaky)
    set_current_search(project.root, SearchId("hl-0001"))
    with open_store(project) as store:
        found = store.get_as(Search, SearchId("hl-0001"))
    step = SearchStep(cover=found.coverage, end=SearchEnd(result=SearchResult.FOUND, finding="Je tu."))
    with pytest.raises(OSError, match="No space left"):
        finish_search_step(project.root, step, SearchId("hl-0001"), NOW)
    assert [type(e) for e in read_log(project.root)] == [SearchEndLog]


# --- 4: a stored write is not an error -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "stored"),
    [
        (("identify", "vy-009001", "os-0002", "--reason", "shoda"), "data/identification"),
        (("identify", "zt-9001", "--reject", "--reason", "omyl"), "data/identification"),
        (("prefer", "tv-000001"), "data/fact"),
        (("persona", "candidates", "vy-009001", "--propose"), "data/identification"),
        (("edit", "tv-000001", "change.json"), "data/fact"),
    ],
    ids=["identify pair", "identify existing", "prefer", "propose", "edit"],
)
def test_an_unfinished_write_is_a_note_not_an_error(
    tmp_path: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...], stored: str
) -> None:
    make_project(tmp_path, *loose_data())
    (tmp_path / "change.json").write_text('{"set": {"certainty": "disputed"}}', encoding="utf-8")
    before = {p: p.read_bytes() for p in (tmp_path / stored).glob("*.json")}
    with monkeypatch.context() as m:
        m.setattr(store_module, "clear_journal", _fail)
        code, out = cli(tmp_path, *argv)
    payload: dict[str, JsonValue] = json.loads(out)
    assert code == 0, out
    note = str(payload["note"])
    assert "neposílej" in note and "No space left" in note
    assert {p: p.read_bytes() for p in (tmp_path / stored).glob("*.json")} != before


@pytest.mark.parametrize(
    "argv",
    [
        ("identify", "vy-009001", "os-0002", "--reason", "shoda"),
        ("prefer", "tv-000001"),
        ("persona", "candidates", "vy-009001", "--propose"),
        ("edit", "tv-000001", "change.json"),
    ],
    ids=["identify", "prefer", "propose", "edit"],
)
def test_the_note_of_an_unfinished_write_is_in_the_text_output(
    tmp_path: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...]
) -> None:
    make_project(tmp_path, *loose_data())
    (tmp_path / "change.json").write_text('{"set": {"certainty": "disputed"}}', encoding="utf-8")
    monkeypatch.setattr(store_module, "clear_journal", _fail)
    code, out = cli(tmp_path, "--text", *argv)
    assert code == 0 and "neposílej" in out


# --- 5: Czech words ------------------------------------------------------------------------------------------------


def _wordy() -> tuple[Entity, ...]:
    secondary = tuple(
        evolve(e, information=InformationQuality.SECONDARY) if entity_key(e) == evidence_ref(P).persona else e
        for e in evidence_chain(P)
    )
    births = [
        fact(FactKind.BIRTH, f"tv-{n:06d}", P, certainty=Certainty.DOCUMENTED, evidence=(evidence_ref(P),))
        for n in (1, 2)
    ]
    path = ResearchPath(text="Projít matriku", mode=PathMode.ONLINE, state=PathState.OPEN)
    return (
        person(P),
        *secondary,
        *births,
        lead("st-0001", state=LeadState.REJECTED),
        evolve(lead("st-0002", state=LeadState.IN_PROGRESS), paths=(path,)),
        ArchiveRequest(id=RequestId("zr-0001"), label="a", title="Žádost", state=RequestState.SENT, attribution=attr()),
    )


def test_check_and_status_text_use_czech_words(tmp_path: Path, cli: Cli) -> None:
    make_project(tmp_path, *_wordy())
    _, check = cli(tmp_path, "--text", "check")
    assert "(narození)" in check and "je uzavřená (zamítnutá)" in check
    assert not {"birth", "(rejected)", "secondary"} & set(check.replace("(", " (").split())
    assert "birth" not in check
    _, status = cli(tmp_path, "--text", "status")
    assert "(rozpracovaná)" in status and "odesláno 1" in status
    assert "in_progress" not in status and "sent" not in status
    _, as_json = cli(tmp_path, "status")
    assert json.loads(as_json)["requests"] == {"sent": 1}


def test_an_ended_search_says_its_result_in_czech(tmp_path: Path) -> None:
    project = make_project(tmp_path, search("hl-0001", SearchResult.NOT_FOUND))
    step = SearchStep(search=SearchId("hl-0001"), end=SearchEnd(result=SearchResult.FOUND, finding="Je tu."))
    with open_store(project) as store, pytest.raises(RodokmenError) as e, store.transaction() as tx:
        apply_search_step(tx, step, project.root, Agent("claude"), NOW)
    assert "(nenalezeno)" in e.value.message


def test_a_broken_rule_uses_czech_words(tmp_path: Path) -> None:
    births = [fact(FactKind.BIRTH, f"tv-{n:06d}", P, preferred=True) for n in (1, 2)]
    found = check_integrity(index_of(tmp_path, person(P), *evidence_chain(P), *births))
    assert [v.rule for v in found] == ["preferred_fact"] and "narození" in found[0].message


def test_an_old_reasoning_is_named_in_czech(tmp_path: Path, cli: Cli) -> None:
    gone = Reasoning(
        id=ReasoningId("uv-0001"),
        kind=ReasoningKind.OBSERVATION,
        text="Úvaha",
        about=(PersonId(P),),
        state=ReasoningState.WITHDRAWN,
        attribution=attr(),
    )
    because = evolve(attr(), reasoning=gone.id)
    born = evolve(fact(FactKind.BIRTH, "tv-000001", P), attribution=because)
    make_project(tmp_path, person(P), *evidence_chain(P), gone, born)
    _, out = cli(tmp_path, "--text", "check", "--rule", "superseded_basis")
    assert "už neplatí (odvolaná)" in out


# --- 6: where to find an ID ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        (("search", "covered", "--source", "os-0001"), "rodokmen show ci-"),
        (("search", "show", "os-0001"), "rodokmen search covered"),
        (("edit", "nesmysl", "x"), "odkud"),
        (("media", "add", "x", "--kind", "scan", "--derived-from", "os-0001"), "rodokmen show ci-"),
    ],
)
def test_a_bad_id_says_where_to_find_one(tmp_path: Path, cli: Cli, argv: tuple[str, ...], said: str) -> None:
    make_project(tmp_path, person(P))
    (tmp_path / "x").write_bytes(b"x")
    _, out = cli(tmp_path, *argv)
    hint = json.loads(out)["hint"]
    assert said in hint and "zkontroluj" not in hint


def test_a_wrong_kind_says_where_to_find_the_wanted_one(tmp_path: Path) -> None:
    project = make_project(tmp_path, person(P))
    with open_store(project) as store, pytest.raises(RodokmenError) as e:
        store.get_as(Search, PersonId(P))
    assert e.value.hint and "rodokmen status" in e.value.hint


# --- 7: one state for the integrity check --------------------------------------------------------------------------


def test_check_integrity_reads_one_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_project(tmp_path, person(P))
    inside: list[bool] = []
    real = Store.integrity

    def watched(store: Store) -> object:
        inside.append(store.conn.in_transaction)
        return real(store)

    monkeypatch.setattr(Store, "integrity", watched)
    assert run_check_integrity(tmp_path).ok
    assert inside == [True]


# --- 8: the note of `status` --------------------------------------------------------------------------------------


@pytest.mark.parametrize("source_of_value", ["variable", "file"])
def test_status_cuts_the_bad_value_and_keeps_the_advice(
    tmp_path: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch, source_of_value: str
) -> None:
    make_project(tmp_path, person(P))
    huge = "x" * 5000
    if source_of_value == "variable":
        monkeypatch.setenv(SEARCH_ENV, huge)
        advice = f"oprav nebo zruš {SEARCH_ENV}."
    else:
        (tmp_path / ".rodokmen").mkdir(exist_ok=True)
        (tmp_path / ".rodokmen/current_search").write_text(huge, encoding="utf-8")
        advice = "smaž .rodokmen/current_search."
    code, out = cli(tmp_path, "status")
    note = cast(str, json.loads(out)["note"])
    assert code == 0 and len(note) <= 300 and note.endswith(advice)
