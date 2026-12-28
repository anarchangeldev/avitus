import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rodokmen.cli import main
from rodokmen.git import git_output, recent_commits
from rodokmen.model.base import evolve
from rodokmen.model.enums import (
    ContributionKind,
    LeadState,
    PathMode,
    PathState,
    QuestionState,
    RequestState,
    SearchResult,
)
from rodokmen.model.family import Contribution, FamilyQuestion
from rodokmen.model.ids import ContributionId, QuestionId, RequestId, SearchId
from rodokmen.model.kinds import Entity, EntityKind, entity_key
from rodokmen.model.lists import IdRedirect
from rodokmen.model.research import ArchiveRequest, Lead, ResearchPath
from rodokmen.project import Project
from rodokmen.queries import status as status_module
from rodokmen.queries.status import StatusOutput, status
from rodokmen.research.current import CURRENT_PATH, SEARCH_ENV, set_current_search
from rodokmen.rules.warnings import ResearchWarning
from rodokmen.storage import store as store_module
from rodokmen.storage.store import Store
from tests.factories import attr, birth, evidence_chain, lead, person, search, write_entity
from tests.gitutil import commit_all, git, init_repo, isolate_git
from tests.project import make_project, open_store
from tests.rights import can_be_denied


@pytest.fixture(autouse=True)
def no_outside_search_or_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SEARCH_ENV, raising=False)
    isolate_git(monkeypatch)


def _paths(count: int, prefix: str = "cesta") -> tuple[ResearchPath, ...]:
    return tuple(ResearchPath(text=f"{prefix} {i}", mode=PathMode.ONLINE, state=PathState.OPEN) for i in range(count))


def _lead(id: str, state: LeadState = LeadState.NEW, priority: int | None = None, paths: int = 0) -> Lead:
    return evolve(lead(id, state=state), priority=priority, paths=_paths(paths, id))


def _question(id: str, state: QuestionState = QuestionState.OPEN) -> FamilyQuestion:
    return FamilyQuestion(id=QuestionId(id), text="Kdo to je?", state=state, attribution=attr())


def _contribution(id: str, *, processed: bool = False, not_relevant: bool = False) -> Contribution:
    return Contribution(
        id=ContributionId(id),
        kind=ContributionKind.MESSAGE,
        at=datetime(2026, 1, 2, tzinfo=UTC),
        author="teta",
        processed=processed,
        not_relevant=not_relevant,
        attribution=attr(),
    )


def _request(id: str, state: RequestState) -> ArchiveRequest:
    return ArchiveRequest(id=RequestId(id), label=id, title="Žádost", state=state, attribution=attr())


def _status(project: Project, limit: int | None = 10) -> StatusOutput:
    with open_store(project) as store:
        return status(store, project, limit)


def _sample() -> tuple[Entity, ...]:
    return (
        person("os-0001"),
        *evidence_chain("os-0001"),
        birth("tv-000001", "os-0001"),
        search("hl-0001"),
        search("hl-0002", SearchResult.NOT_FOUND),
        _lead("st-0001", priority=1, paths=1),
        _lead("st-0002", LeadState.IN_PROGRESS, priority=3, paths=1),
        _question("ot-0001"),
        _question("ot-0002", QuestionState.ANSWERED),
        _contribution("pr-000001"),
        _contribution("pr-000002", processed=True),
        _contribution("pr-000003", not_relevant=True),
        _request("zr-0001", RequestState.SENT),
        _request("zr-0002", RequestState.SENT),
        _request("zr-0003", RequestState.COLLECTED),
    )


def test_all_fields(tmp_path: Path) -> None:
    project = make_project(tmp_path, *_sample())
    set_current_search(project.root, SearchId("hl-0001"))
    out = _status(project)
    assert out.project == "Test"
    assert out.counts == {
        "persons": 1,
        "facts": 1,
        "records": 1,
        "personas": 1,
        "sources": 1,
        "searches": 2,
        "leads": 2,
    }
    assert out.active_search is not None and out.active_search.id == "hl-0001"
    assert [s.id for s in out.open_searches.items] == ["hl-0001"]
    assert [x.id for x in out.leads.items] == ["st-0002", "st-0001"]
    assert [p.text for p in out.next.items] == ["st-0002 0", "st-0001 0"]
    assert out.questions_open == 1
    assert out.contributions_new == 1
    assert out.requests == {"collected": 1, "sent": 2}
    assert out.integrity == 0
    assert out.recent == ()
    assert out.warnings["debt_no_coverage"] == 1  # hl-0002 ended without coverage
    assert out.note is None


def test_leads_running_first_then_priority_and_only_open_ones(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        _lead("st-0001"),
        _lead("st-0002", priority=2),
        _lead("st-0003", priority=1),
        _lead("st-0004", LeadState.IN_PROGRESS),
        _lead("st-0005", LeadState.IN_PROGRESS, priority=5),
        _lead("st-0006", LeadState.PARKED, priority=1),
        _lead("st-0007", LeadState.CONFIRMED, priority=1),
    )
    out = _status(project)
    assert [x.id for x in out.leads.items] == ["st-0005", "st-0004", "st-0003", "st-0002", "st-0001"]
    assert out.counts["leads"] == 7


def test_limit_clips_lists_and_next_keeps_five_until_detail(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *(search(f"hl-{i:04d}") for i in range(1, 13)),
        *(_lead(f"st-{i:04d}", paths=1) for i in range(1, 13)),
    )
    out = _status(project)
    assert (len(out.open_searches.items), out.open_searches.more) == (10, 2)
    assert (len(out.leads.items), out.leads.more) == (10, 2)
    assert (len(out.next.items), out.next.more) == (5, 7)
    everything = _status(project, None)
    lists = (everything.open_searches, everything.leads, everything.next)
    assert [len(x.items) for x in lists] == [12, 12, 12]
    assert (len(_status(project, 2).next.items), _status(project, 2).next.more) == (2, 10)


@pytest.mark.parametrize(
    ("current", "said"),
    [
        ("hl-0002", "hl-0002 už skončilo"),
        ("hl-0099", "hl-0099 v databázi není"),
        ("nesmysl", "smaž .rodokmen/current_search"),
    ],
)
def test_current_search_that_is_ended_missing_or_bad_is_not_active_and_noted(
    tmp_path: Path, current: str, said: str
) -> None:
    project = make_project(tmp_path, *_sample())
    (project.root / CURRENT_PATH).write_text(current, encoding="utf-8")
    out = _status(project)
    assert out.active_search is None
    assert out.note is not None and said in out.note
    assert out.note in out.as_text()


def test_empty_current_search_file_is_just_none(tmp_path: Path) -> None:
    project = make_project(tmp_path, *_sample())
    (project.root / CURRENT_PATH).write_text("", encoding="utf-8")
    out = _status(project)
    assert (out.active_search, out.note) == (None, None)


@pytest.mark.parametrize("value", ["nesmysl", "hl-0002"])
def test_bad_or_ended_search_variable_is_noted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    project = make_project(tmp_path, *_sample())
    monkeypatch.setenv(SEARCH_ENV, value)
    out = _status(project)
    assert out.active_search is None
    assert out.note is not None and f"zruš {SEARCH_ENV}" in out.note


def test_unreadable_current_search_file_is_noted(tmp_path: Path) -> None:
    project = make_project(tmp_path, *_sample())
    (project.root / CURRENT_PATH).mkdir()  # reading a folder raises OSError
    out = _status(project)
    assert out.active_search is None
    assert out.note is not None and "nejde přečíst" in out.note and CURRENT_PATH in out.note


def test_long_texts_are_cut_until_detail(tmp_path: Path) -> None:
    long = "dlouhý text " * 125  # 1500 characters
    path = ResearchPath(text=long, mode=PathMode.ONLINE, state=PathState.OPEN)
    project = make_project(
        tmp_path,
        *(evolve(search(f"hl-{i:04d}"), goal=long) for i in range(1, 13)),
        *(evolve(lead(f"st-{i:04d}", title=long), paths=(path,)) for i in range(1, 13)),
    )
    set_current_search(project.root, SearchId("hl-0001"))
    out = _status(project)
    assert len(out.model_dump_json()) <= 12_000
    assert out.active_search is not None
    line = out.next.items[0]
    texts = [out.active_search.goal, out.open_searches.items[0].goal, out.leads.items[0].title]
    texts += [line.text, line.lead.title]
    assert [(len(x), x.endswith("…")) for x in texts] == [(120, True)] * 5
    whole = _status(project, None)
    assert whole.active_search is not None
    first = whole.next.items[0]
    texts = [whole.active_search.goal, whole.open_searches.items[0].goal, whole.leads.items[0].title]
    assert [*texts, first.text, first.lead.title] == [long] * 5


@pytest.mark.skipif(not can_be_denied(), reason="this user reads any file")
def test_unreadable_lead_or_search_file_is_left_out(tmp_path: Path) -> None:
    project = make_project(tmp_path, *_sample(), search("hl-0003"))
    with open_store(project):
        pass  # indexed while readable
    broken = [project.root / "data" / name for name in ("search/hl-0001.json", "lead/st-0001.json")]
    for file in broken:
        file.chmod(0)  # the time of the change stays: the index keeps the rows
    try:
        out = _status(project)
    finally:
        for file in broken:
            file.chmod(0o644)
    assert [s.id for s in out.open_searches.items] == ["hl-0003"]
    assert [x.id for x in out.leads.items] == ["st-0002"]
    assert [p.lead.id for p in out.next.items] == ["st-0002"]


def _no_warnings(store: Store, project: Project) -> tuple[ResearchWarning, ...]:
    return ()


def test_each_lead_file_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, *_sample())
    read: list[str] = []
    real = store_module.decode_entity

    def counting(kind: EntityKind, data: bytes) -> Entity:
        entity = real(kind, data)
        if kind is EntityKind.LEAD:
            read.append(entity_key(entity))
        return entity

    monkeypatch.setattr(store_module, "decode_entity", counting)
    monkeypatch.setattr(status_module, "check_warnings", _no_warnings)  # the rules have their own cache
    _status(project)
    assert sorted(read) == ["st-0001", "st-0002"]


def test_only_recent_commits_have_a_git_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    timeouts: list[object] = []

    def fake(args: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        timeouts.append(options.get("timeout"))
        return subprocess.CompletedProcess(args, 0, stdout="")

    monkeypatch.setattr(subprocess, "run", fake)
    git_output(tmp_path, "rev-parse", "--git-common-dir")
    recent_commits(tmp_path, "data", 5)
    assert timeouts == [None, 5.0]


def test_broken_data_is_counted_and_the_rest_still_reads(tmp_path: Path) -> None:
    project = make_project(tmp_path, *_sample())
    set_current_search(project.root, SearchId("hl-0001"))
    for name in ("search/hl-0001", "lead/st-0001", "family_question/ot-0001"):
        (project.root / "data" / f"{name}.json").write_text("{", encoding="utf-8")
    out = _status(project)
    assert out.integrity >= 3
    assert out.active_search is None
    assert [x.id for x in out.leads.items] == ["st-0002"]
    assert out.questions_open == 0


def test_recent_commits_of_data_only_the_last_five(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    init_repo(project.root)
    for i in range(6):
        (project.root / "data" / f"poznamka-{i}.txt").write_text("x", encoding="utf-8")
        commit_all(project.root, f"data {i}")
    (project.root / "jinde.txt").write_text("x", encoding="utf-8")
    commit_all(project.root, "mimo data")
    (project.root / "data" / "dalsi.txt").write_text("x", encoding="utf-8")
    git(project.root, "add", "-A")
    git(project.root, "commit", "-q", "-m", 'žluťoučký "kůň" | %s \\ {x}\tdruhá\rčást', "-m", "tělo se nevypíše")
    recent = _status(project).recent
    assert len(recent) == 5
    date, message = recent[0].split(" ", 1)
    assert datetime.strptime(date, "%Y-%m-%d")
    assert message == 'žluťoučký "kůň" | %s \\ {x}\tdruhá část'
    assert [line.split(" ", 1)[1] for line in recent[1:]] == ["data 5", "data 4", "data 3", "data 2"]


def test_recent_is_empty_without_commits_or_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path)
    init_repo(project.root)
    assert _status(project).recent == ()
    commit_all(project.root, "první")
    monkeypatch.setenv("PATH", "")
    assert _status(project).recent == ()


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    with pytest.raises(SystemExit) as exc:
        main(list(args))
    return int(exc.value.code or 0), capsys.readouterr().out


def test_cli_with_broken_integrity_ends_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path, *(_lead(f"st-{i:04d}", paths=1) for i in range(1, 13)))
    (tmp_path / "data" / "lead" / "st-0099.json").write_text("{", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    code, out = _run(capsys, "status")
    data = json.loads(out)
    assert (code, data["integrity"], data["leads"]["more"]) == (0, 1, 2)
    code, out = _run(capsys, "status", "--detail")
    assert (code, json.loads(out)["leads"]["more"]) == (0, 0)


def test_cli_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    project = make_project(tmp_path, *_sample())
    set_current_search(project.root, SearchId("hl-0001"))
    monkeypatch.chdir(tmp_path)
    code, out = _run(capsys, "--text", "status")
    assert code == 0, out
    for part in ("Test", "osoby 1", "Aktuální hledání: hl-0001", "st-0002", "Na řadě:", "odesláno 2", "Integrita"):
        assert part in out


def test_text_names_the_persons_marked_in_a_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    title = "Rodiče {os-0001}, {os-0001|dědečka} a {os-0099}"  # the last one is not there
    who = evolve(person("os-0001"), display_name="Jan Testovský")
    make_project(tmp_path, who)
    write_entity(tmp_path, evolve(_lead("st-0001"), title=title))
    monkeypatch.chdir(tmp_path)
    assert "Rodiče Jan Testovský, dědečka a os-0099" in _run(capsys, "--text", "status")[1]
    out = json.loads(_run(capsys, "status")[1])  # the marks stay in the data, as they are written
    assert out["leads"]["items"][0]["title"] == title and "names" not in out


def test_cli_text_of_an_empty_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    code, out = _run(capsys, "--text", "status")
    assert code == 0
    assert "Žádné aktuální hledání." in out and "Integrita v pořádku." in out


def test_current_search_under_its_old_id_is_active(tmp_path: Path) -> None:
    project = make_project(tmp_path, *_sample())
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=SearchId("hl-0099"), new=(SearchId("hl-0001"),)))
    set_current_search(project.root, SearchId("hl-0099"))
    out = _status(project)
    assert out.active_search is not None and (out.active_search.id, out.note) == ("hl-0001", None)
