import contextlib
from collections.abc import Generator
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.enums import SearchResult, Thoroughness
from rodokmen.model.ids import Agent, LeadId, PersonId, SearchId, SourceId
from rodokmen.model.log import CoverageLog, SearchEndLog, SearchStartLog
from rodokmen.model.research import Coverage, Lead, Search
from rodokmen.model.values import Attribution
from rodokmen.research.current import CURRENT_PATH, SEARCH_ENV, current_search, set_current_search, stored_search
from rodokmen.storage.log import read_log
from rodokmen.storage.store import Store
from rodokmen.write import search as search_module
from rodokmen.write.finding import SearchEnd, SearchStep
from rodokmen.write.search import apply_search_step, finish_search_step, start_search
from tests.factories import lead, person, search, source
from tests.project import make_project, open_store

CLAUDE = Agent("claude")
NOW = datetime(2026, 1, 5, 10, 0, tzinfo=ZoneInfo("Europe/Prague"))
LATER = NOW + timedelta(hours=1)
BOOK = Coverage(source=SourceId("zd-0001"), thoroughness=Thoroughness.WITH_EVIDENCE)
END = SearchEnd(result=SearchResult.NOT_FOUND, finding="Křest tu není.", next_step="Zkusit Horní Testov.")


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Store]:
    monkeypatch.delenv(SEARCH_ENV, raising=False)
    project = make_project(
        tmp_path,
        person("os-0001"),
        source("zd-0001"),
        lead("st-0001"),
        search("hl-0001"),
        search("hl-0002", SearchResult.FOUND),
    )
    with open_store(project) as s:
        yield s


def start(store: Store, goal: str = "Najít křest", replace: bool = False) -> SearchId:
    return start_search(store, goal, [], [], [], CLAUDE, NOW, replace)


def do(store: Store, step: SearchStep) -> SearchId:
    with store.transaction() as tx:
        id = apply_search_step(tx, step, store.root, CLAUDE, LATER)
    finish_search_step(store.root, step, id, LATER)
    return id


def code(call: pytest.ExceptionInfo[RodokmenError]) -> str:
    return call.value.code


def test_start_writes_search_current_lead_and_log(store: Store) -> None:
    id = start_search(
        store, "Najít křest", [PersonId("os-0001")], [SourceId("zd-0001")], [LeadId("st-0001")], CLAUDE, NOW
    )
    assert store.get(id) == Search(
        id=id,
        goal="Najít křest",
        started=NOW,
        persons=(PersonId("os-0001"),),
        sources=(SourceId("zd-0001"),),
        attribution=Attribution(by=CLAUDE, at=NOW),
    )
    linked = store.get_as(Lead, LeadId("st-0001"))
    assert linked.searches == (id,) and linked.attribution.changed == NOW
    assert current_search(store.root) == id
    assert list(read_log(store.root)) == [SearchStartLog(event="search_start", at=NOW, search=id, goal="Najít křest")]


def test_second_start_needs_replace(store: Store) -> None:
    first = start(store)
    with pytest.raises(RodokmenError) as e:
        start(store)
    assert code(e) == "search_running" and first in e.value.message and "--replace" in (e.value.hint or "")
    assert current_search(store.root) == first and len(list(read_log(store.root))) == 1
    second = start(store, replace=True)
    assert current_search(store.root) == second != first
    assert store.get_as(Search, first).result is None


@pytest.mark.parametrize("stale", ["hl-0002", "hl-0999"])  # ended, deleted
def test_start_over_a_stale_current_search(store: Store, stale: str) -> None:
    set_current_search(store.root, SearchId(stale))
    id = start(store)
    assert current_search(store.root) == id


def test_start_checks_the_environment_and_the_file(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SEARCH_ENV, "hl-0001")
    with pytest.raises(RodokmenError) as e:
        start(store)
    assert code(e) == "search_running"
    monkeypatch.setenv(SEARCH_ENV, "hl-0002")  # ended, but the main session still works on hl-0001
    set_current_search(store.root, SearchId("hl-0001"))
    with pytest.raises(RodokmenError) as e:
        start(store)
    assert code(e) == "search_running" and stored_search(store.root) == "hl-0001"


@pytest.mark.parametrize("missing", ["person", "source", "lead"])
def test_start_with_an_unknown_id_changes_nothing(store: Store, missing: str) -> None:
    persons = [PersonId("os-0999")] if missing == "person" else []
    sources = [SourceId("zd-0999")] if missing == "source" else []
    leads = [LeadId("st-0999")] if missing == "lead" else []
    with pytest.raises(RodokmenError) as e:
        start_search(store, "Najít křest", persons, sources, leads, CLAUDE, NOW)
    assert code(e) == "not_found"
    assert current_search(store.root) is None and list(read_log(store.root)) == []


def test_bad_mark_is_an_expected_error(store: Store) -> None:
    with pytest.raises(RodokmenError) as e:
        start(store, goal="Křest {Jana}")
    assert code(e) == "invalid_draft" and e.value.message.startswith("goal: ")
    start(store)
    with pytest.raises(RodokmenError) as e:
        do(store, SearchStep(end=SearchEnd(result=SearchResult.FOUND, finding="{Jan}", next_step="{os-1}")))
    assert code(e) == "invalid_draft"
    assert "search.end.finding: " in e.value.message and "search.end.next_step: " in e.value.message


def test_cover_then_end(store: Store) -> None:
    id = start(store)
    begun = store.get_as(Search, id)
    assert do(store, SearchStep(cover=(BOOK,))) == id
    second = evolve(BOOK, frames="20-25")
    do(store, SearchStep(cover=(second,)))
    assert current_search(store.root) == id
    assert do(store, SearchStep(end=END)) == id
    assert store.get(id) == evolve(
        begun,
        coverage=(BOOK, second),
        result=SearchResult.NOT_FOUND,
        finding="Křest tu není.",
        next_step="Zkusit Horní Testov.",
        ended=LATER,
        attribution=Attribution(by=CLAUDE, at=NOW, changed=LATER),
    )
    assert current_search(store.root) is None
    assert list(read_log(store.root))[1:] == [
        CoverageLog(event="coverage", at=LATER, search=id, coverage=BOOK),
        CoverageLog(event="coverage", at=LATER, search=id, coverage=second),
        SearchEndLog(event="search_end", at=LATER, search=id, result=SearchResult.NOT_FOUND),
    ]


def test_cover_and_end_in_one_step(store: Store) -> None:
    id = start(store)
    do(store, SearchStep(cover=(BOOK,), end=END))
    done = store.get_as(Search, id)
    assert done.coverage == (BOOK,) and done.result is SearchResult.NOT_FOUND


def test_failed_transaction_leaves_log_and_current_search(store: Store) -> None:
    id = start(store)
    with pytest.raises(RuntimeError), store.transaction() as tx:
        apply_search_step(tx, SearchStep(cover=(BOOK,), end=END), store.root, CLAUDE, LATER)
        raise RuntimeError
    assert current_search(store.root) == id and len(list(read_log(store.root))) == 1
    assert store.get_as(Search, id).result is None


@pytest.mark.parametrize("current", [None, "hl-0002", "hl-0999"])  # none, ended, deleted
def test_no_active_search(store: Store, current: str | None) -> None:
    set_current_search(store.root, SearchId(current) if current else None)
    with pytest.raises(RodokmenError) as e:
        do(store, SearchStep(cover=(BOOK,)))
    assert code(e) == "no_active_search" and "search start" in (e.value.hint or "")
    assert current is None or current in e.value.message


def test_end_of_the_environment_search_keeps_the_file(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    mine = start(store)
    monkeypatch.setenv(SEARCH_ENV, "hl-0001")
    assert do(store, SearchStep(end=END)) == "hl-0001"
    assert stored_search(store.root) == mine
    monkeypatch.setenv(SEARCH_ENV, mine)  # the same search in both
    do(store, SearchStep(end=END))
    assert stored_search(store.root) is None


def test_named_search(store: Store) -> None:
    mine = start(store)
    ended = SearchId("hl-0002")
    do(store, SearchStep(search=ended, cover=(BOOK,)))  # coverage may be filled in later
    assert store.get_as(Search, ended).coverage == (BOOK,)
    with pytest.raises(RodokmenError) as e:
        do(store, SearchStep(search=ended, end=END))
    assert code(e) == "search_ended" and store.get_as(Search, ended).finding is None
    do(store, SearchStep(search=SearchId("hl-0001"), end=END))
    assert current_search(store.root) == mine


def test_cover_of_an_unknown_source(store: Store) -> None:
    start(store)
    with pytest.raises(RodokmenError) as e:
        do(store, SearchStep(cover=(evolve(BOOK, source="zd-0999"),)))
    assert code(e) == "not_found"


@pytest.mark.parametrize("broken", [b"nic\n", b"\xff\xfe"])
def test_end_with_an_unreadable_file_still_logs(store: Store, monkeypatch: pytest.MonkeyPatch, broken: bytes) -> None:
    path = store.root / CURRENT_PATH
    path.write_bytes(broken)
    monkeypatch.setenv(SEARCH_ENV, "hl-0001")
    do(store, SearchStep(cover=(BOOK,), end=END))
    assert [e.event for e in read_log(store.root)] == ["coverage", "search_end"]
    assert path.read_bytes() == broken


def test_running_search_says_where_it_comes_from(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    set_current_search(store.root, SearchId("hl-0001"))
    with pytest.raises(RodokmenError) as e:
        start(store)
    assert CURRENT_PATH in e.value.message and (e.value.hint or "").startswith("rodokmen search end")
    monkeypatch.setenv(SEARCH_ENV, "hl-0002")  # `search end` alone would act on hl-0002
    with pytest.raises(RodokmenError) as e:
        start(store)
    assert CURRENT_PATH in e.value.message and f"{SEARCH_ENV}=hl-0001 rodokmen search end" in (e.value.hint or "")
    monkeypatch.setenv(SEARCH_ENV, "hl-0001")
    with pytest.raises(RodokmenError) as e:
        start(store)
    assert SEARCH_ENV in e.value.message and (e.value.hint or "").startswith("rodokmen search end")


# --- a step after the write fails -----------------------------------------------------------------------------


def _fail(*args: object, **kwargs: object) -> None:
    raise OSError(28, "No space left on device")


@contextlib.contextmanager
def _locked(root: Path) -> Generator[None]:
    raise RodokmenError("write_locked", "zapisuje jiný proces")
    yield


def end(store: Store, id: SearchId) -> None:
    with store.transaction() as tx:
        apply_search_step(tx, SearchStep(end=END), store.root, CLAUDE, LATER)
    finish_search_step(store.root, SearchStep(end=END), id, LATER)


def test_failed_log_still_forgets_the_ended_search(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    id = start(store)
    monkeypatch.setattr(search_module, "append_log", _fail)
    with pytest.raises(OSError, match="No space left"):
        end(store, id)
    assert current_search(store.root) is None


def test_failed_log_is_told_even_when_forgetting_fails_too(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    id = start(store)
    monkeypatch.setattr(search_module, "append_log", _fail)
    monkeypatch.setattr(search_module, "write_lock", _locked)
    with pytest.raises(OSError, match="No space left"):
        end(store, id)


def test_start_takes_the_lock_after_the_log(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search_module, "write_lock", _locked)
    notes: list[str] = []
    id = start_search(store, "Najít křest", [], [], [], CLAUDE, NOW, notes=notes)
    assert store.get_as(Search, id) and [e.search for e in read_log(store.root)] == [id]
    assert len(notes) == 1 and "zapisuje jiný proces" in notes[0]
