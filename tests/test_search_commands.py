"""`rodokmen search …` from the command line."""

import contextlib
import json
from collections.abc import Callable, Generator
from pathlib import Path

import pytest
from pydantic import JsonValue
from typer.testing import Result

from rodokmen.commands.search import BUDGET, CoveredOutput, SearchView
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import SearchResult, Thoroughness
from rodokmen.model.ids import EntityId, LeadId, PersonId, SearchId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect
from rodokmen.model.research import Coverage, Lead, SearchTarget
from rodokmen.project import load_project
from rodokmen.research.current import (
    CURRENT_PATH,
    SEARCH_ENV,
    SESSION_ENV,
    all_stored,
    current_search,
    set_current_search,
)
from rodokmen.storage.log import read_log
from rodokmen.storage.store import Store
from tests.factories import lead, person, search, source
from tests.project import make_project, open_store

type Run = Callable[..., dict[str, JsonValue]]
BOOK = SourceId("zd-0001")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv(SEARCH_ENV, raising=False)
    long = evolve(
        search("hl-0005", SearchResult.PARTIAL),
        goal="Dlouhý cíl " * 50,
        finding="Dlouhé zjištění " * 50,
        next_step="Dlouhé pokračování " * 50,
        persons=tuple(f"os-{n:04d}" for n in range(1, 21)),
        coverage=tuple(
            Coverage(
                source=BOOK,
                frames=f"{n}-{n + 9}",
                years=YearRange(start=1800 + n, end=1810 + n),
                target=SearchTarget(surnames=("Testovský", "Zkušební", "Vymyšlený")),
                thoroughness=Thoroughness.WITH_EVIDENCE,
            )
            for n in range(30)
        ),
    )
    make_project(tmp_path, source("zd-0001"), *(person(f"os-{n:04d}") for n in range(1, 21)), long)
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def ok(cli: Callable[[list[str]], Result], root: Path) -> Run:
    def call(*args: str) -> dict[str, JsonValue]:
        r = cli(["search", *args])
        assert r.exit_code == 0, r.stdout
        return json.loads(r.stdout)

    return call


def test_whole_life(ok: Run, root: Path) -> None:
    id = ok("start", "Najít křest", "--person", "os-0001", "--source", "zd-0001")["search"]
    out = ok(
        *("cover", "--source", "zd-0001", "--thoroughness", "with_evidence", "--frames", "15-19"),
        *("--years", "1850", "1860", "--surname", "Novák", "--kind", "birth", "--first", "Adam", "--last", "Zeman"),
    )
    assert out == {
        "search": id,
        "coverage": 1,
        "result": None,
        "source": "zd-0001",
        "redirected_from": None,
        "source_redirected_from": None,
        "note": None,
    }
    shown = ok("show")
    assert shown["id"] == id and shown["current"] is True and shown["result"] is None
    assert shown["coverage"] == ["zd-0001: 1850–1860, snímky 15-19, with_evidence, příjmení Novák, birth"]
    query = ("covered", "--source", "zd-0001", "--years", "1855", "1855", "--surname")
    assert ok(*query, "Nováková")["hits"] == [
        f"{id} běží: 1850–1860, snímky 15-19, with_evidence, příjmení Novák, birth"
    ]
    assert ok(*query, "Dvořák")["hits"] == []
    assert ok("end", "not_found", "--finding", "Křest tu není", "--next", "Jiná kniha")["result"] == "not_found"
    assert current_search(root) is None
    assert ok("show", str(id))["finding"] == "Křest tu není"


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["show"], "no_active_search"),
        (["show", "hl-0999"], "not_found"),
        (["show", "os-0001"], "bad_id"),
        (["start", "Cíl", "--person", "os-1"], "bad_id"),
        (["end", "found", "--finding", "x"], "no_active_search"),
        (["covered", "--source", "zd-0999"], "not_found"),
        (["covered", "--source", "zd-0001", "--years", "1860", "1850"], "bad_years"),
        (["start", "Cíl", "--by", "nikdo"], "usage"),
        (["cover", "--source", "zd-0001", "--thoroughness", "orientation", "--surname", " "], "bad_surname"),
        (["covered", "--source", "zd-0001", "--surname", ""], "bad_surname"),
        (["start", " "], "missing_goal"),
        (["cover", "--source", "zd-0999", "--thoroughness", "orientation"], "not_found"),
    ],
)
def test_errors(cli_main: Callable[[list[str]], tuple[int, str]], root: Path, args: list[str], error: str) -> None:
    code, out = cli_main(["search", *args])
    assert code == 2 and json.loads(out)["error"] == error


@pytest.fixture
def cli_main(capsys: pytest.CaptureFixture[str]) -> Callable[[list[str]], tuple[int, str]]:
    """The real entry point: usage errors are JSON too."""
    from rodokmen.cli import main

    def call(args: list[str]) -> tuple[int, str]:
        with pytest.raises(SystemExit) as e:
            main(args)
        return int(e.value.code or 0), capsys.readouterr().out

    return call


def test_show_says_that_the_current_search_is_stale(ok: Run, cli: Callable[[list[str]], Result], root: Path) -> None:
    set_current_search(root, SearchId("hl-0005"))
    assert "už skončilo" in str(ok("show")["note"])
    set_current_search(root, SearchId("hl-0999"))
    r = cli(["search", "show"])
    assert r.exit_code == 2 and "hl-0999" in json.loads(r.stdout)["message"]


def test_start_warns_that_the_environment_wins(ok: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SEARCH_ENV, "hl-0005")
    assert SEARCH_ENV in str(ok("start", "Najít křest")["note"])


@pytest.mark.parametrize(
    ("args", "model"), [(["show", "hl-0005"], SearchView), (["covered", "--source", "zd-0001"], CoveredOutput)]
)
def test_printed_json_reads_back(
    cli: Callable[[list[str]], Result], root: Path, args: list[str], model: type[SearchView | CoveredOutput]
) -> None:
    """Who calls the command (the tests over real data too) reads its JSON back with the output model."""
    printed = cli(["search", *args]).stdout
    assert model.model_validate_json(printed).model_dump_json() == printed.strip()


@pytest.mark.parametrize("args", [["show", "hl-0005"], ["covered", "--source", "zd-0001"]])
def test_output_budget_and_detail(cli: Callable[[list[str]], Result], root: Path, args: list[str]) -> None:
    short = cli(["search", *args])
    assert short.exit_code == 0 and len(short.stdout.strip()) <= BUDGET
    out, full = json.loads(short.stdout), json.loads(cli(["search", *args, "--detail"]).stdout)
    lists = ("persons", "sources", "coverage", "hits")
    assert out["more"] == sum(len(full.get(x, ())) - len(out.get(x, ())) for x in lists) > 0
    assert full["more"] == 0 and len(full.get("coverage") or full["hits"]) == 30
    assert full.get("goal", "Dlouhý cíl " * 50) == "Dlouhý cíl " * 50


def test_text(cli: Callable[[list[str]], Result], root: Path) -> None:
    def text(*args: str) -> str:
        r = cli(["--text", "search", *args])
        assert r.exit_code == 0, r.stdout
        return r.stdout.strip()

    assert text("start", "Najít křest") == "Začalo hledání hl-0006."
    assert text("covered", "--source", "zd-0001", "--years", "1900", "1900").endswith("ještě nikdo neprošel.")
    assert text("cover", "--source", "zd-0001", "--thoroughness", "orientation").endswith("běží, pokrytí: 1.")
    assert text("show").splitlines()[0] == "hl-0006 (běží, aktuální): Najít křest"
    assert "roky neuvedeny" in text("show")
    assert text("end", "found", "--finding", "Je tu") == "Hledání hl-0006 skončilo (nalezeno), pokrytí: 1."
    assert "(--detail)" in text("show", "hl-0005")


def test_start_with_an_invalid_environment_writes_nothing(
    cli: Callable[[list[str]], Result], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SEARCH_ENV, "nic")
    r = cli(["search", "start", "Najít křest", "--replace"])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == "bad_current_search"
    assert [f.stem for f in (root / "data" / "search").iterdir()] == ["hl-0005"]


def test_a_search_beside_the_one_of_another_session(cli: Callable[[list[str]], Result], ok: Run, root: Path) -> None:
    theirs = ok("start", "Najít křest")["search"]
    assert "--beside" in json.loads(cli(["search", "start", "Najít svatbu"]).stdout)["hint"]
    mine = ok("start", "Najít svatbu", "--beside")
    assert mine["search"] != theirs == current_search(root)
    assert f"{SEARCH_ENV}={mine['search']}" in str(mine["note"])
    assert cli(["search", "start", "Najít úmrtí", "--beside", "--replace"]).exit_code == 2


def test_two_sessions_do_not_share_a_search(
    cli: Callable[[list[str]], Result], ok: Run, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SESSION_ENV, "prvni")
    first = ok("start", "Najít křest")["search"]
    assert "--beside" not in json.loads(cli(["search", "start", "Najít svatbu"]).stdout)["hint"]
    monkeypatch.setenv(SESSION_ENV, "druha")
    second = ok("start", "Najít svatbu")["search"]
    assert (current_search(root), ok("show")["id"]) == (second, second)
    ok("end", "not_found", "--finding", "Nic.")
    assert current_search(root) is None
    monkeypatch.setenv(SESSION_ENV, "prvni")
    assert current_search(root) == first


def test_beside_nothing_is_an_ordinary_start(ok: Run, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ok("start", "Najít křest")
    monkeypatch.setenv(SESSION_ENV, "druha")
    mine = ok("start", "Najít svatbu", "--beside")
    assert (current_search(root), mine["note"]) == (mine["search"], None)


def test_a_search_ended_by_another_session_is_current_nowhere(
    ok: Run, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SESSION_ENV, "prvni")
    first = str(ok("start", "Najít křest")["search"])
    monkeypatch.setenv(SESSION_ENV, "druha")
    monkeypatch.setenv(SEARCH_ENV, first)
    ok("end", "not_found", "--finding", "Nic.")
    assert list(all_stored(root)) == []


def test_start_replaces_an_unreadable_file(ok: Run, root: Path) -> None:
    (root / CURRENT_PATH).write_text("nic", encoding="utf-8")
    assert ok("start", "Najít křest", "--replace")["search"] == current_search(root)


def test_budget_with_many_surnames(cli: Callable[[list[str]], Result], ok: Run) -> None:
    ok("start", "Najít křest")
    names = [x for n in range(100) for x in ("--surname", f"Vymyšlený{n}")]
    ok("cover", "--source", "zd-0001", "--thoroughness", "orientation", "--years", "1700", "1701", *names)
    for args in (["show"], ["covered", "--source", "zd-0001", "--years", "1700", "1700"]):
        r = cli(["search", *args])
        assert r.exit_code == 0 and len(r.stdout.strip()) <= BUDGET
        assert "Vymyšlený99" in cli(["search", *args, "--detail"]).stdout


# --- a failure after the data are stored -----------------------------------------------------------------------


def _fail(*args: object, **kwargs: object) -> None:
    raise OSError(28, "No space left on device")


@contextlib.contextmanager
def _locked(root: Path) -> Generator[None]:
    raise RodokmenError("write_locked", "zapisuje jiný proces")
    yield


FAILURES = {
    "unfinished": ("rodokmen.storage.store.clear_journal", _fail, "No space left"),
    "replace": ("rodokmen.storage.journal._run", _fail, "No space left"),
    "log": ("rodokmen.write.search.append_log", _fail, "No space left"),
    "lock": ("rodokmen.write.search.write_lock", _locked, "zapisuje jiný proces"),
}


@pytest.mark.parametrize("failure", FAILURES)
def test_start_and_end_are_stored_and_say_so(
    ok: Run, root: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    target, replacement, reason = FAILURES[failure]
    with monkeypatch.context() as m:
        m.setattr(target, replacement)
        started = ok("start", "Najít křest")
    id, note = SearchId(str(started["search"])), str(started["note"])
    assert "neposílej" in note and reason in note
    assert current_search(root) == (None if failure == "lock" else id)
    assert ok("show", id)["result"] is None

    set_current_search(root, id)
    with monkeypatch.context() as m:
        m.setattr(target, replacement)
        ended = ok("end", "not_found", "--finding", "Nic tu není")
    assert (ended["search"], ended["result"]) == (id, "not_found")
    assert "neposílej" in str(ended["note"]) and reason in str(ended["note"])
    assert current_search(root) == (id if failure == "lock" else None)
    assert ok("show", id)["result"] == "not_found"
    events = [] if failure == "log" else ["search_start", "search_end"]
    assert [e.event for e in read_log(root)] == events


@pytest.mark.parametrize("failure", ["unfinished", "replace", "log"])
def test_cover_is_stored_and_says_so(ok: Run, root: Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    ok("start", "Najít křest")
    target, replacement, reason = FAILURES[failure]
    with monkeypatch.context() as m:
        m.setattr(target, replacement)
        out = ok("cover", "--source", "zd-0001", "--thoroughness", "orientation")
    assert out["coverage"] == 1 and "neposílej" in str(out["note"]) and reason in str(out["note"])
    assert ok("show")["coverage"] == ["zd-0001: roky neuvedeny, orientation"]
    assert len(list(read_log(root))) == (1 if failure == "log" else 2)


def test_text_says_the_values_in_czech_and_json_keeps_them(
    cli: Callable[[list[str]], Result], ok: Run, root: Path
) -> None:
    ok("start", "Najít křest")
    ok("cover", "--source", "zd-0001", "--thoroughness", "index_only", "--years", "1700", "1701", "--kind", "birth")
    ok("end", "partial", "--finding", "Kus")
    for args in (["show", "hl-0006"], ["covered", "--source", "zd-0001", "--years", "1700", "1701", "--kind", "birth"]):
        text = cli(["--text", "search", *args]).stdout
        assert "1700–1701, jen rejstřík, narození" in text and "částečně" in text
        assert "index_only" not in text and "partial" not in text and "birth" not in text
        out = cli(["search", *args]).stdout
        assert "1700–1701, index_only, birth" in out and '"coverage_cs"' not in out and '"hits_cs"' not in out


def test_show_reads_one_state(ok: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []
    get_as = Store.get_as

    def spy[E: Entity](store: Store, cls: type[E], id: EntityId) -> E:
        seen.append(store.conn.in_transaction)
        return get_as(store, cls, id)

    monkeypatch.setattr(Store, "get_as", spy)
    ok("show", "hl-0005")
    assert seen == [True]


@pytest.mark.parametrize(("args", "error"), [(("--finding", " "), "missing_finding"), (("--next", ""), "missing_next")])
def test_end_refuses_blank_texts(
    cli: Callable[[list[str]], Result], ok: Run, root: Path, args: tuple[str, str], error: str
) -> None:
    id = ok("start", "Najít křest")["search"]
    r = cli(["search", "end", "found", *(() if args[0] == "--finding" else ("--finding", "Je tu.")), *args])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == error
    assert ok("show", str(id))["result"] is None


# --- redirected IDs ----------------------------------------------------------------------------------------------


@pytest.fixture
def merged(root: Path) -> Path:
    """os-, zd-, st- and hl-0099 live on under other IDs."""
    with open_store(load_project(root)) as store, store.transaction() as tx:
        tx.put(lead("st-0001"))
        tx.put(search("hl-0001"))
        for old, new in (
            (PersonId("os-0099"), PersonId("os-0001")),
            (SourceId("zd-0099"), SourceId("zd-0001")),
            (LeadId("st-0099"), LeadId("st-0001")),
            (SearchId("hl-0099"), SearchId("hl-0001")),
        ):
            tx.add_redirect(IdRedirect(old=old, new=(new,)))
    return root


def test_start_follows_redirects(merged: Path, ok: Run, cli: Callable[[list[str]], Result]) -> None:
    args = ("--person", "os-0099", "--person", "os-0002", "--source", "zd-0099", "--lead", "st-0099")
    out = ok("start", "Najít křest", *args)
    assert out["redirected_from"] == {"os-0099": "os-0001", "zd-0099": "zd-0001", "st-0099": "st-0001"}
    shown = ok("show")
    assert (shown["persons"], shown["sources"]) == (["os-0001", "os-0002"], ["zd-0001"])
    with open_store(load_project(merged)) as store:
        assert store.get_as(Lead, LeadId("st-0001")).searches == (out["search"],)
    text = cli(["--text", "search", "start", "Dál", "--replace", *args]).stdout
    assert "os-0099 je dnes os-0001" in text and "st-0099 je dnes st-0001" in text


def test_cover_and_covered_follow_redirects(merged: Path, ok: Run, cli: Callable[[list[str]], Result]) -> None:
    ok("start", "Najít křest")
    args = ["search", "cover", "--source", "zd-0099", "--thoroughness", "orientation"]
    out = json.loads(cli(args).stdout)
    assert (out["source"], out["source_redirected_from"], out["redirected_from"]) == ("zd-0001", "zd-0099", None)
    assert "zd-0099 je dnes zd-0001" in cli(["--text", *args]).stdout
    found = ok("covered", "--source", "zd-0099")
    assert (found["source"], found["redirected_from"]) == ("zd-0001", "zd-0099") and found["hits"]
    assert "zd-0099 je dnes zd-0001" in cli(["--text", "search", "covered", "--source", "zd-0099"]).stdout


def test_show_and_end_follow_redirects(merged: Path, ok: Run, cli: Callable[[list[str]], Result]) -> None:
    shown = ok("show", "hl-0099")
    assert (shown["id"], shown["redirected_from"], shown["current"]) == ("hl-0001", "hl-0099", False)
    assert "hl-0099 je dnes hl-0001" in cli(["--text", "search", "show", "hl-0099"]).stdout
    set_current_search(merged, SearchId("hl-0099"))
    for args in ((), ("hl-0001",)):
        assert ok("show", *args)["current"] is True
    assert ok("show")["redirected_from"] == "hl-0099"
    refused = cli(["search", "start", "Další"])
    assert json.loads(refused.stdout)["error"] == "search_running"
    out = ok("end", "found", "--finding", "Je tu.")
    assert (out["search"], out["redirected_from"], out["result"]) == ("hl-0001", "hl-0099", "found")
    assert current_search(merged) is None


def test_a_read_register_without_surnames_is_reminded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Callable[[list[str]], Result]
) -> None:
    make_project(tmp_path / "p", source("zd-0001"))
    monkeypatch.chdir(tmp_path / "p")
    assert cli(["search", "start", "Najít křest"]).exit_code == 0
    cover = ["search", "cover", "--source", "zd-0001", "--thoroughness", "with_evidence"]
    assert "target.surnames" in json.loads(cli(cover).stdout)["note"]
    assert json.loads(cli([*cover, "--surname", "Novák"]).stdout)["note"] is None
    assert json.loads(cli([*cover[:-1], "orientation"]).stdout)["note"] is None
    finding = {"search": {"cover": [{"source": "zd-0001", "thoroughness": "with_evidence"}]}}
    (tmp_path / "p/f.json").write_text(json.dumps(finding), encoding="utf-8")
    assert any("zd-0001" in r for r in json.loads(cli(["write", "f.json"]).stdout)["reminders"])
