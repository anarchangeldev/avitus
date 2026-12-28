"""`apply_finding` and `rodokmen write`: every kind of finding (návrh 4.9) in one transaction, on invented data."""

import json
import multiprocessing
import shutil
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier
from pathlib import Path
from typing import cast

import pytest
from pydantic import JsonValue
from typer.testing import CliRunner, Result

from rodokmen import clock
from rodokmen.cli import app
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import EventFact, Identification, ParentChild, Person
from rodokmen.model.enums import (
    Certainty,
    IdentificationState,
    LeadState,
    PathState,
    SearchResult,
    SourceKind,
    Thoroughness,
)
from rodokmen.model.family import Note
from rodokmen.model.ids import Agent, AnyId, EntityId, LeadId, NoteId, PersonId, SearchId, parse_id
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect
from rodokmen.model.log import CoverageLog, SearchEndLog
from rodokmen.model.research import Lead, Search
from rodokmen.model.sources import Source
from rodokmen.project import Project, load_project
from rodokmen.research.current import CURRENT_PATH, SEARCH_ENV, current_search, set_current_search
from rodokmen.rules.integrity import check_integrity
from rodokmen.storage import store as store_module
from rodokmen.storage.layout import ID_REDIRECTS
from rodokmen.storage.lists import encode_redirects
from rodokmen.storage.log import read_log
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.apply import FindingResult, apply_finding, parse_finding
from tests.factories import evidence_chain, lead, name_fact, person, search, source
from tests.project import make_project, open_store

NOW = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)
USER = Agent("user")
Invoke = Callable[..., Result]


@pytest.fixture(autouse=True)
def no_search_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SEARCH_ENV, raising=False)


def write(project: Project, finding: JsonValue) -> FindingResult:
    """Write the finding and check that the database passes every integrity rule afterwards."""
    with open_store(project) as store:
        result = apply_finding(store, parse_finding(json.dumps(finding).encode()), USER, NOW)
        assert check_integrity(store.conn) == ()
    return result


def refused(project: Project, finding: JsonValue) -> RodokmenError:
    """The error of a finding that must leave the data, the log and the current search as they were."""
    before = files(project)
    with pytest.raises(RodokmenError) as e:
        write(project, finding)
    assert files(project) == before
    return e.value


def files(project: Project) -> dict[Path, bytes]:
    paths = [*(project.root / "data").rglob("*"), *(project.root / "log").rglob("*"), project.root / CURRENT_PATH]
    return {p: p.read_bytes() for p in paths if p.is_file()}


def with_search(tmp_path: Path, *ids: str) -> Project:
    """A project with a running current search hl-0001 over zd-0001."""
    ended = search("hl-0002", SearchResult.FOUND)
    project = make_project(tmp_path, source("zd-0001"), search("hl-0001"), ended, *(person(i) for i in ids))
    set_current_search(project.root, SearchId("hl-0001"))
    return project


def note_draft(text: str, about: list[JsonValue] | None = None) -> dict[str, JsonValue]:
    return {"kind": "note", "data": {"kind": "context", "text": text, "about": about or []}}


def cover(frames: str = "15-19") -> dict[str, JsonValue]:
    return {"source": "zd-0001", "frames": frames, "thoroughness": "with_evidence"}


def christening() -> dict[str, JsonValue]:
    """The record with the child, the father and the mother; the father is os-0001 of the database."""
    evidence: JsonValue = [{"record": "@zapis", "persona": "@dite_v_zapisu"}]
    fact: dict[str, JsonValue] = {"person": "@dite", "certainty": "documented", "evidence": evidence}
    date: JsonValue = {"original": "3. 5. 1811", "start": {"year": 1811, "month": 5, "day": 3}}

    def persona(key: str, role: str, given: str) -> JsonValue:
        data: JsonValue = {"record": "@zapis", "role": role, "names": [{"original": given, "given": given}]}
        return {"kind": "persona", "key": key, "data": data}

    return {
        "drafts": [
            {"kind": "record", "key": "@zapis", "data": {"source": "zd-0001", "kind": "birth", "date": date}},
            persona("@dite_v_zapisu", "child", "Josef"),
            persona("@otec_v_zapisu", "father", "Jan"),
            persona("@matka_v_zapisu", "mother", "Anna"),
            {"kind": "person", "key": "@dite", "data": {"sex": "M", "life": "deceased"}},
            {
                "kind": "identification",
                "key": "@ztotozneni",
                "data": {
                    "persona": "@dite_v_zapisu",
                    "person": "@dite",
                    "state": "accepted",
                    "certainty": "documented",
                    "reason": "Zápis o křtu {@dite}.",
                },
            },
            {"kind": "fact", "key": "@narozeni", "data": {**fact, "kind": "birth", "value": {"date": date}}},
            {"kind": "fact", "key": "@krest", "data": {**fact, "kind": "baptism", "value": {"date": date}}},
            {
                "kind": "parent_child",
                "key": "@rodic",
                "data": {
                    "parent": "os-0001",
                    "child": "@dite",
                    "kind": "biological",
                    "certainty": "documented",
                    "preferred": True,
                    "evidence": evidence,
                },
            },
        ]
    }


# --- kinds of findings -----------------------------------------------------------------------------------------


def test_christening(tmp_path: Path) -> None:
    project = make_project(tmp_path, source("zd-0001"), person("os-0001"))
    result = write(project, christening())
    assert len(result.created) == 9 and result.written == 9
    assert (result.updated, result.search, result.note) == ((), None, None)
    child = result.created["@dite"]
    with open_store(project) as store:
        parent = store.get_as(ParentChild, parse_id(result.created["@rodic"]))
        assert (parent.parent, parent.child) == ("os-0001", child)
        fact = store.get_as(EventFact, parse_id(result.created["@krest"]))
        assert fact.person == child and (fact.attribution.by, fact.attribution.at) == (USER, NOW)
        identified = store.get_as(Identification, parse_id(result.created["@ztotozneni"]))
        assert identified.reason == f"Zápis o křtu {{{child}}}."


def test_nothing_found(tmp_path: Path) -> None:
    project = with_search(tmp_path)
    result = write(
        project, {"search": {"cover": [cover()], "end": {"result": "not_found", "finding": "Křest tu není."}}}
    )
    assert (result.created, result.updated, result.search, result.written) == ({}, (), "hl-0001", 1)
    with open_store(project) as store:
        s = store.get_as(Search, SearchId("hl-0001"))
    assert (s.result, s.finding, s.ended) == (SearchResult.NOT_FOUND, "Křest tu není.", NOW)
    assert [c.thoroughness for c in s.coverage] == [Thoroughness.WITH_EVIDENCE]
    assert current_search(project.root) is None
    assert [type(e) for e in read_log(project.root)] == [CoverageLog, SearchEndLog]


def test_family_story(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"))
    result = write(
        project,
        {
            "drafts": [
                {
                    "kind": "source",
                    "key": "@vypraveni",
                    "data": {
                        "kind": "family_story",
                        "title": "Vyprávění o mlýně",
                        "quality": "authored",
                        "informant": "os-0002",
                    },
                },
                {"kind": "record", "key": "@zapis", "data": {"source": "@vypraveni", "kind": "family_story"}},
                {
                    "kind": "fact",
                    "key": "@umrti",
                    "data": {
                        "kind": "death",
                        "person": "os-0001",
                        "certainty": "family",
                        "evidence": [{"record": "@zapis"}],
                        "value": {"cause": "utonul"},
                    },
                },
            ]
        },
    )
    with open_store(project) as store:
        story = store.get_as(Source, parse_id(result.created["@vypraveni"]))
        assert (story.kind, story.informant) == (SourceKind.FAMILY_STORY, "os-0002")
        assert store.get_as(EventFact, parse_id(result.created["@umrti"])).certainty is Certainty.FAMILY


def test_note_about_two_persons_without_a_key(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"))
    result = write(project, {"drafts": [note_draft("Sousedé {os-0001} a {os-0002}.", ["os-0002", "os-0001"])]})
    assert list(result.created) == ["#1"]
    with open_store(project) as store:
        assert store.get_as(Note, NoteId(result.created["#1"])).about == ("os-0001", "os-0002")


def test_new_surname(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    draft: JsonValue = {"kind": "surname", "key": "@novak", "data": {"name": "Novák", "stems": ["novak"]}}
    result = write(project, {"drafts": [draft]})
    with open_store(project) as store:
        assert store.get_as(Surname, parse_id(result.created["@novak"])).stems == ("novak",)


def test_lead_with_a_path(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"))
    path: JsonValue = {"text": "Projít matriku", "mode": "online", "effort": "small", "state": "open"}
    data: JsonValue = {
        "kind": "hypothesis",
        "state": "new",
        "title": "Přišel odjinud",
        "description": "Kde se narodil {os-0001}?",
        "about": ["os-0001"],
        "paths": [path],
    }
    result = write(project, {"drafts": [{"kind": "lead", "key": "@stopa", "data": data}]})
    with open_store(project) as store:
        (stored,) = store.get_as(Lead, LeadId(result.created["@stopa"])).paths
    assert stored.state is PathState.OPEN


# --- updates and the search ------------------------------------------------------------------------------------


def test_updates_see_the_drafts_and_each_other(tmp_path: Path) -> None:
    project = make_project(tmp_path, lead("st-0001"), person("os-0001"))
    result = write(
        project,
        {
            "drafts": [{"kind": "person", "key": "@novy", "data": {"sex": "M", "life": "deceased"}}],
            "updates": [
                {"id": "st-0001", "set": {"state": "confirmed"}, "append": {"about": ["@novy"]}},
                {"id": "st-0001", "append": {"about": ["os-0001"]}},
            ],
        },
    )
    assert (result.updated, result.written) == (("st-0001",), 2)
    with open_store(project) as store:
        changed = store.get_as(Lead, LeadId("st-0001"))
    assert changed.state is LeadState.CONFIRMED
    assert changed.about == ("os-0001", result.created["@novy"])
    assert changed.attribution.changed == NOW


def test_search_step_comes_after_the_updates(tmp_path: Path) -> None:
    """The step keeps what an update of the same finding did to the search, and may cover a new source."""
    project = with_search(tmp_path)
    new_source: JsonValue = {"kind": "parish_register", "title": "Křtěnka 2", "quality": "original"}
    result = write(
        project,
        {
            "drafts": [{"kind": "source", "key": "@kniha", "data": new_source}],
            "updates": [{"id": "hl-0001", "set": {"scope": "Jen křty"}, "append": {"coverage": [cover("1-5")]}}],
            "search": {"cover": [{**cover("6-9"), "source": "@kniha"}]},
        },
    )
    with open_store(project) as store:
        s = store.get_as(Search, SearchId("hl-0001"))
    assert s.scope == "Jen křty"
    assert [(c.source, c.frames) for c in s.coverage] == [("zd-0001", "1-5"), (result.created["@kniha"], "6-9")]
    assert current_search(project.root) == "hl-0001"  # still running


def test_search_section_equals_the_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invoke: Invoke) -> None:
    monkeypatch.setattr(clock, "now", lambda: NOW)
    by_write, by_commands = (with_search(tmp_path / name) for name in ("write", "commands"))
    end: JsonValue = {"result": "partial", "finding": "Jen část.", "next_step": "Další kniha"}
    assert invoke(by_write, ["write"], {"search": {"cover": [cover()], "end": end}}).exit_code == 0
    for args in (
        ["search", "cover", "--source", "zd-0001", "--thoroughness", "with_evidence", "--frames", "15-19"],
        ["search", "end", "partial", "--finding", "Jen část.", "--next", "Další kniha"],
    ):
        assert invoke(by_commands, args).exit_code == 0
    a, b = ({p.relative_to(x.root): c for p, c in files(x).items()} for x in (by_write, by_commands))
    assert a == b


def _confirm(id: str) -> JsonValue:
    return {"id": id, "set": {"state": "confirmed"}}


def test_only_what_was_written_is_reported(tmp_path: Path) -> None:
    """An update that changes nothing is not written."""
    project = make_project(tmp_path, lead("st-0001"), lead("st-0002"))
    same, other = _confirm("st-0001"), _confirm("st-0002")
    write(project, {"updates": [same]})
    result = write(project, {"updates": [same, other]})
    assert (result.updated, result.written) == (("st-0002",), 1)
    result = write(project, {"updates": [same]})
    assert (result.updated, result.written) == ((), 0)


_END: JsonValue = {"result": "not_found", "finding": "Nic."}


# --- a refused finding -----------------------------------------------------------------------------------------


def test_broken_integrity_writes_nothing(tmp_path: Path) -> None:
    chain = evidence_chain("os-0001")
    project = make_project(
        tmp_path, person("os-0001"), *chain, name_fact("tv-000001", "os-0001", preferred=True), search("hl-0001")
    )
    set_current_search(project.root, SearchId("hl-0001"))
    second: JsonValue = {
        "kind": "name",
        "person": "os-0001",
        "certainty": "probable",
        "preferred": True,
        "evidence": [{"record": "ci-000001", "persona": "vy-000001"}],
        "value": {"name": {"given": "Josef"}},
    }
    err = refused(
        project,
        {
            "drafts": [{"kind": "fact", "data": second}],
            "search": {"cover": [cover()], "end": {"result": "found", "finding": "Je tu."}},
        },
    )
    assert err.code == "integrity"
    assert current_search(project.root) == "hl-0001"


@pytest.mark.parametrize(
    ("finding", "code"),
    [
        ({"drafts": [note_draft("{@nikdo}")]}, "unresolved_key"),
        ({"drafts": [note_draft("x")], "updates": [{"id": "st-0009", "set": {"state": "new"}}]}, "not_found"),
        ({"drafts": [note_draft("x")], "updates": [{"id": "hl-0001", "set": {"cil": "x"}}]}, "bad_update"),
        ({"drafts": [note_draft("x")], "search": {"search": "hl-0009", "cover": [cover()]}}, "not_found"),
        ({"drafts": [note_draft("x")], "search": {"search": "hl-0002", "end": _END}}, "search_ended"),
        ({"drafts": [note_draft("x"), {"kind": "note", "data": {"kind": "context"}}]}, "invalid_draft"),
        ({"drafts": [{**note_draft("x"), "key": "@a"}, {**note_draft("y"), "key": "@a"}]}, "duplicate_key"),
    ],
)
def test_a_wrong_part_refuses_the_whole_finding(tmp_path: Path, finding: JsonValue, code: str) -> None:
    assert refused(with_search(tmp_path), finding).code == code


@pytest.mark.parametrize("update", [{"id": "hl-0001", "set": {"cil": "x"}}, {"id": "st-0009", "set": {"state": "new"}}])
def test_refused_update_asks_for_the_whole_finding(tmp_path: Path, update: JsonValue) -> None:
    err = refused(with_search(tmp_path), {"drafts": [note_draft("x")], "updates": [update]})
    assert err.hint and "pošli celý nález znovu" in err.hint and "úpravu znovu" not in err.hint


# --- the log fails after the write -----------------------------------------------------------------------------


def test_failed_log_is_not_a_failed_write(tmp_path: Path, invoke: Invoke) -> None:
    project = with_search(tmp_path)
    shutil.rmtree(project.root / "log")
    (project.root / "log").write_text("není složka", encoding="utf-8")
    r = invoke(
        project,
        ["write"],
        {"drafts": [note_draft("x")], "search": {"end": {"result": "found", "finding": "Je tu."}}},
    )
    out = json.loads(r.stdout)
    assert r.exit_code == 0 and out["written"] == 2 and list(out["created"]) == ["#1"]
    assert "neposílej" in out["note"]
    with open_store(project) as store:
        assert store.get_as(Search, SearchId("hl-0001")).result is SearchResult.FOUND
    assert current_search(project.root) is None


def _fail(*args: object, **kwargs: object) -> None:
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("failing", ["record_file", "clear_journal"])
def test_unfinished_write_is_not_a_failed_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invoke: Invoke, failing: str
) -> None:
    project = with_search(tmp_path)
    monkeypatch.setattr(store_module, failing, _fail)
    r = invoke(
        project,
        ["write"],
        {
            "drafts": [note_draft("x")],
            "updates": [{"id": "hl-0001", "set": {"scope": "Křty"}}],
            "search": {"cover": [cover()], "end": {"result": "found", "finding": "Je tu."}},
        },
    )
    monkeypatch.undo()
    out = json.loads(r.stdout)
    assert r.exit_code == 0 and out["written"] == 2 and out["updated"] == ["hl-0001"]
    assert "neposílej" in out["note"] and "No space left" in out["note"]
    assert current_search(project.root) is None
    assert [type(e) for e in read_log(project.root)] == [CoverageLog, SearchEndLog]
    with open_store(project) as store:  # finishes the write
        assert store.integrity() == ()
        assert store.get(NoteId(out["created"]["#1"]))
        assert store.get_as(Search, SearchId("hl-0001")).result is SearchResult.FOUND


def test_failure_before_the_commit_point_is_a_failed_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = with_search(tmp_path)
    before = files(project)
    finding: JsonValue = {
        "drafts": [note_draft("x")],
        "search": {"end": {"result": "found", "finding": "Je tu."}},
    }
    monkeypatch.setattr(store_module, "commit_files", _fail)
    with pytest.raises(OSError, match="No space left"):
        write(project, finding)
    monkeypatch.undo()
    with open_store(project):
        assert files(project) == before


def test_check_runs_first_and_may_refuse_the_write(tmp_path: Path) -> None:
    project = make_project(tmp_path, *evidence_chain("os-0001"), person("os-0001"))
    finding = parse_finding(json.dumps({"drafts": [note_draft("x")]}).encode())
    before = files(project)
    seen: list[bool] = []

    def check(tx: Transaction) -> None:
        seen.append(isinstance(tx.get(PersonId("os-0001")), Person))
        if len(seen) == 1:
            raise RodokmenError("stale", "Mezitím se to změnilo.", hint="znovu")

    with open_store(project) as store:
        with pytest.raises(RodokmenError) as err:
            apply_finding(store, finding, Agent("claude"), clock.now(), check=check)
        assert err.value.code == "stale"
        assert files(project) == before
        assert apply_finding(store, finding, Agent("claude"), clock.now(), check=check).created == {"#1": "po-0001"}
    assert seen == [True, True]


# --- two processes ---------------------------------------------------------------------------------------------

_START_S = 60  # a loaded computer: how long the other process may take to start
_OVERLAP_S = 1.5  # how long a reader waits for the other one to read the same state


def _write_cover(root: Path, frames: str, ready: Barrier, both_read: Barrier, done: "Queue[str]") -> None:
    """Write a note and a coverage; after reading the search wait for the other process to read it too, which the
    write lock must not allow (were it possible, one coverage would be lost for sure)."""
    read = Transaction.get

    def get_and_wait(self: Transaction, id: EntityId) -> Entity:
        e = read(self, id)
        try:
            both_read.wait(timeout=_OVERLAP_S)
        except threading.BrokenBarrierError:
            pass
        else:
            done.put("oba nálezy četly stejný stav")
        return e

    try:
        Transaction.get = get_and_wait
        store = Store.open(load_project(root), lock_timeout_s=_START_S)
        try:
            ready.wait(timeout=_START_S)
            finding = {"drafts": [note_draft(frames)], "search": {"cover": [cover(frames)]}}
            result = apply_finding(store, parse_finding(json.dumps(finding).encode()), USER, NOW)
        finally:
            store.close()
    except BaseException as exc:
        ready.abort()  # do not leave the other one waiting
        done.put(f"chyba: {exc!r}")
        raise
    done.put(result.created["#1"])


def test_two_processes_lose_nothing(tmp_path: Path) -> None:
    project = with_search(tmp_path)
    ctx = multiprocessing.get_context("spawn")
    ready, both_read = ctx.Barrier(2), ctx.Barrier(2)
    done: Queue[str] = ctx.Queue()
    workers = [
        ctx.Process(target=_write_cover, args=(project.root, frames, ready, both_read, done))
        for frames in ("1-5", "6-9")
    ]
    try:
        for w in workers:
            w.start()
        results = [done.get(timeout=2 * _START_S) for _ in workers]
        for w in workers:
            w.join(timeout=_START_S)
    finally:
        for w in workers:
            if w.is_alive():
                w.kill()
    assert sorted(results) == ["po-0001", "po-0002"]
    with open_store(project) as store:
        assert {store.get_as(Note, NoteId(id)).text for id in results} == {"1-5", "6-9"}
        assert {c.frames for c in store.get_as(Search, SearchId("hl-0001")).coverage} == {"1-5", "6-9"}


# --- the command -----------------------------------------------------------------------------------------------


@pytest.fixture
def invoke(monkeypatch: pytest.MonkeyPatch) -> Invoke:
    def call(project: Project, args: list[str], finding: JsonValue = None) -> Result:
        monkeypatch.chdir(project.root)
        return CliRunner().invoke(app, args, input=json.dumps(finding))

    return call


def test_command_output_is_short(tmp_path: Path, invoke: Invoke) -> None:
    project = make_project(tmp_path, source("zd-0001"), person("os-0001"), search("hl-0001"))
    set_current_search(project.root, SearchId("hl-0001"))
    end: JsonValue = {"result": "found", "finding": "Křest nalezen."}
    r = invoke(project, ["write", "-"], {**christening(), "search": {"cover": [cover()], "end": end}})
    assert r.exit_code == 0 and len(r.stdout) <= 1000
    out = json.loads(r.stdout)
    assert len(out["created"]) == 9 and out["search"] == "hl-0001" and out["written"] == 10


def test_command_reads_a_file_and_the_author(tmp_path: Path, invoke: Invoke) -> None:
    project = make_project(tmp_path / "project", person("os-0001"))
    path = tmp_path / "nalez.json"
    path.write_text(json.dumps({"drafts": [note_draft("Poznámka")]}), encoding="utf-8")
    for by, args in (("claude", []), ("user", ["--by", "user"])):
        r = invoke(project, ["write", str(path), *args])
        assert r.exit_code == 0
        with open_store(project) as store:
            assert store.get(NoteId(json.loads(r.stdout)["created"]["#1"])).attribution.by == by


def test_command_text(tmp_path: Path, invoke: Invoke) -> None:
    project = with_search(tmp_path)
    target: JsonValue = {"surnames": ["Novák"]}
    finding: JsonValue = {
        "drafts": [note_draft("x")],
        "updates": [{"id": "hl-0001", "set": {"scope": "Křty"}}],
        "search": {"cover": [{**cover(), "target": target}]},
    }
    r = invoke(project, ["--text", "write"], finding)
    assert r.stdout.splitlines() == [
        "Zapsáno souborů: 2",
        "Nové: #1 = po-0001",
        "Upravené: hl-0001",
        "Hledání: hl-0001",
    ]


@pytest.mark.parametrize("data", ["", " \n", "{}", '{"drafts": [], "search": {}}', '{"search": null}'])
def test_empty_finding_is_usage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: str) -> None:
    out = refused_input(with_search(tmp_path), monkeypatch, data)
    assert out["error"] == "usage"


@pytest.mark.parametrize(
    ("data", "where"),
    [
        ('{"drafts": [', "line 1 column 13"),
        ("[]", "(celek)"),
        ('{"draft": []}', "draft: "),
        ('{"drafts": [{"kind": "note", "data": {}, "id": "po-0001"}]}', "drafts.0.id: "),
        ('{"drafts": [{"kind": "poznamka", "data": {}}]}', "drafts.0.kind: "),
        ('{"updates": [{"id": "@novy", "set": {}}]}', "updates.0.id: "),
        ('{"search": {"end": {"result": "nic", "finding": "x"}}}', "search.end.result: "),
        (b'{"drafts": "\xff"}', "position 12"),
        ('{"drafts": [], "drafts": []}', "'drafts'"),
        ('{"updates": [{"id": "hl-0001", "set": {"goal": "a", "goal": "b"}}]}', "'goal'"),
        ('{"updates": [{"id": "hl-0001", "append": {"coverage": [{"note": "a\\ud800"}]}}]}', "updates.0.append.cov"),
        ('{"updates": [{"id": "hl-0001", "set": {"\\udfff": 1}}]}', "updates.0.set"),
    ],
)
def test_bad_input_names_the_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: str | bytes, where: str
) -> None:
    out = refused_input(with_search(tmp_path), monkeypatch, data)
    assert out["error"] == "bad_finding" and where in out["message"] and out["hint"]


def refused_input(project: Project, monkeypatch: pytest.MonkeyPatch, data: str | bytes) -> dict[str, str]:
    monkeypatch.chdir(project.root)
    before = files(project)
    r = CliRunner().invoke(app, ["write"], input=data)
    assert r.exit_code == 2 and files(project) == before
    return json.loads(r.stdout)


def test_check_runs_under_the_lock_and_stops_everything(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"))
    finding = parse_finding(json.dumps({"drafts": [note_draft("Poznámka")]}).encode())
    before = files(project)
    seen: list[Entity] = []

    def check(tx: Transaction) -> None:
        seen.append(tx.get(parse_id("os-0001")))
        raise RodokmenError("changed_meanwhile", "Mezitím se to změnilo.")

    with open_store(project) as store:
        with pytest.raises(RodokmenError, match="Mezitím"):
            apply_finding(store, finding, Agent("claude"), datetime(2026, 5, 6, tzinfo=UTC), check=check)
        assert len(seen) == 1 and files(project) == before
        result = apply_finding(store, finding, Agent("claude"), datetime(2026, 5, 6, tzinfo=UTC), check=lambda _: None)
    assert result.written == 1


# --- a finding keeps the rules of `identify` ---------------------------------------------------------------------


def identified(tmp_path: Path, state: IdentificationState) -> tuple[Project, str, str]:
    """A project where the pair vy-…, os-0001 has an identification; its ID and the persona."""
    chain = [evolve(e, state=state) if isinstance(e, Identification) else e for e in evidence_chain("os-0001")]
    (zt,) = [e for e in chain if isinstance(e, Identification)]
    return make_project(tmp_path, person("os-0001"), person("os-0002"), *chain), str(zt.id), str(zt.persona)


def identification_draft(persona: str, who: str, state: str = "accepted", **fields: JsonValue) -> JsonValue:
    data: JsonValue = {"persona": persona, "person": who, "state": state, "certainty": "probable", **fields}
    return {"kind": "identification", "data": data}


@pytest.mark.parametrize("state", list(IdentificationState))
@pytest.mark.parametrize("new", ["accepted", "proposed", "rejected"])
def test_a_pair_is_identified_once(tmp_path: Path, state: IdentificationState, new: str) -> None:
    project, zt, persona = identified(tmp_path, state)
    err = refused(project, {"drafts": [note_draft("x"), identification_draft(persona, "os-0001", new, reason="nový")]})
    assert err.code == "already_identified" and zt in err.message
    assert err.hint and f"rodokmen identify {zt} --accept|--reject" in err.hint


def test_a_finding_does_not_identify_a_pair_twice(tmp_path: Path) -> None:
    project, _, persona = identified(tmp_path, IdentificationState.REJECTED)
    drafts = [identification_draft(persona, "os-0002", state, reason="shoda") for state in ("proposed", "rejected")]
    assert refused(project, {"drafts": drafts}).code == "already_identified"
    write(project, {"drafts": drafts[:1]})  # another person of the persona is fine


@pytest.mark.parametrize("state", ["accepted", "rejected"])
def test_a_decision_in_a_finding_needs_a_reason(tmp_path: Path, state: str) -> None:
    project, _, persona = identified(tmp_path, IdentificationState.REJECTED)
    reasoning: JsonValue = {
        "kind": "reasoning",
        "key": "@uvaha",
        "data": {"kind": "identification", "state": "valid", "text": "Je to on."},
    }
    drafts = [reasoning, identification_draft(persona, "os-0002", state, reason="  ", reasoning="@uvaha")]
    assert refused(project, {"drafts": drafts}).code == "missing_reason"


def test_an_update_does_not_decide_an_identification(tmp_path: Path) -> None:
    project, zt, _ = identified(tmp_path, IdentificationState.REJECTED)
    err = refused(project, {"drafts": [note_draft("x")], "updates": [{"id": zt, "set": {"state": "accepted"}}]})
    assert err.code == "already_identified"
    assert err.hint and f"rodokmen identify {zt}" in err.hint and "pošli celý nález znovu" in err.hint


# --- redirected IDs ----------------------------------------------------------------------------------------------


def redirect(project: Project, *pairs: tuple[str, str]) -> None:
    """Written past the gate: it refuses a chain, which a merge of branches can make."""
    lines = (IdRedirect(old=cast(AnyId, parse_id(old)), new=(cast(AnyId, parse_id(new)),)) for old, new in pairs)
    (project.root / ID_REDIRECTS).write_bytes(encode_redirects(tuple(lines)))


@pytest.mark.parametrize(
    "finding",
    [
        {"drafts": [note_draft("x", ["os-0098"])]},
        {"drafts": [note_draft("x")], "search": {"cover": [{**cover(), "source": "zd-0098"}]}},
        {"drafts": [note_draft("x")], "search": {"search": "hl-0098", "cover": [cover()]}},
    ],
)
def test_a_redirected_id_in_a_finding_is_refused_with_the_new_one(tmp_path: Path, finding: JsonValue) -> None:
    project = with_search(tmp_path, "os-0001")
    chains = (("os-0098", "os-0099"), ("os-0099", "os-0001"), ("zd-0098", "zd-0001"), ("hl-0098", "hl-0001"))
    redirect(project, *chains)
    err = refused(project, finding)
    assert err.code == "redirected_id"
    assert any(new in err.message for new in ("os-0001", "zd-0001", "hl-0001")) and "os-0099" not in err.message


def test_a_mark_with_a_redirected_id_is_still_only_a_warning(tmp_path: Path) -> None:
    project = with_search(tmp_path, "os-0001")
    redirect(project, ("os-0099", "os-0001"))
    write(project, {"drafts": [note_draft("Soused {os-0099}.")]})


def test_the_current_search_is_followed_to_its_new_id(tmp_path: Path) -> None:
    project = with_search(tmp_path)
    redirect(project, ("hl-0099", "hl-0001"))
    set_current_search(project.root, SearchId("hl-0099"))
    assert write(project, {"search": {"cover": [cover()], "end": _END}}).search == "hl-0001"
    assert current_search(project.root) is None


# --- texts and files ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("end", "code"), [({"finding": " "}, "missing_finding"), ({"next_step": ""}, "missing_next")])
def test_blank_texts_of_the_end_are_missing(tmp_path: Path, end: dict[str, JsonValue], code: str) -> None:
    whole: JsonValue = {"result": "found", "finding": "Je tu.", **end}
    assert refused(with_search(tmp_path), {"drafts": [note_draft("x")], "search": {"end": whole}}).code == code


@pytest.mark.parametrize("bad", [{"certainty": "disproved"}, {"negated": True}])
def test_a_new_preferred_fact_that_does_not_hold_is_refused(tmp_path: Path, bad: dict[str, JsonValue]) -> None:
    project = make_project(tmp_path, person("os-0001"), *evidence_chain("os-0001"))
    data: dict[str, JsonValue] = {
        "kind": "birth",
        "person": "os-0001",
        "certainty": "probable",
        "preferred": True,
        "value": {},
        "evidence": [{"record": "ci-000001", "persona": "vy-000001"}],
    }
    err = refused(project, {"drafts": [{"kind": "fact", "data": data | bad}]})
    assert err.code == "not_preferable"


def test_a_new_proposal_with_a_blank_reason_is_refused(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"), *evidence_chain("os-0001"))
    data: dict[str, JsonValue] = {
        "persona": "vy-000001",
        "person": "os-0002",
        "state": "proposed",
        "certainty": "probable",
        "reason": " ",
    }
    assert refused(project, {"drafts": [{"kind": "identification", "data": data}]}).code == "missing_reason"


def test_a_draft_may_name_the_reasoning_it_was_written_with(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    why: dict[str, JsonValue] = {"kind": "decision", "state": "valid", "text": "Úvaha"}
    note: dict[str, JsonValue] = {"kind": "context", "text": "Text", "attribution": {"reasoning": "@why"}}
    result = write(
        project,
        {"drafts": [{"kind": "reasoning", "key": "@why", "data": why}, {"kind": "note", "data": note}]},
    )
    with open_store(project) as store:
        stored = store.get(parse_id(result.created["#2"]))
    assert stored.attribution.reasoning == result.created["@why"] and stored.attribution.by == USER


@pytest.mark.parametrize("given", [{"by": "claude"}, {"reasoning": "uv-0001", "at": "2026-01-01"}])
def test_a_draft_cannot_say_who_wrote_it(tmp_path: Path, given: dict[str, JsonValue]) -> None:
    note: dict[str, JsonValue] = {"kind": "context", "text": "Text", "attribution": given}
    err = refused(make_project(tmp_path), {"drafts": [{"kind": "note", "data": note}]})
    assert err.code == "invalid_draft" and "attribution" in err.message


def test_an_item_change_may_refer_to_a_new_entity(tmp_path: Path) -> None:
    old = evolve(lead("st-0001"), paths=({"text": "Cesta", "mode": "online", "state": "open"},))
    project = make_project(tmp_path, old)
    item: dict[str, JsonValue] = {
        "field": "paths",
        "index": 0,
        "expect": {"text": "Cesta"},
        "set": {"searches": ["@hl"]},
    }
    drafts: list[JsonValue] = [{"kind": "search", "key": "@hl", "data": {"goal": "Cíl", "started": "2026-03-04"}}]
    result = write(project, {"drafts": drafts, "updates": [{"id": "st-0001", "change_items": [item]}]})
    with open_store(project) as store:
        assert store.get_as(Lead, LeadId("st-0001")).paths[0].searches == (result.created["@hl"],)
