import json
from pathlib import Path

import pytest

from rodokmen.cli import main
from rodokmen.model.base import evolve
from rodokmen.model.ids import FactId, PersonaId, PersonId, RelationshipId, SearchId, SourceId
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.model.sources import ImportCounts, ImportRun, Source
from rodokmen.project import Project, load_project
from rodokmen.research.current import SESSION_ENV, all_stored, set_current_search, stored_search
from tests.factories import birth, couple, evidence_chain, note, parent_child, person, search, source
from tests.gitutil import commit_all, git, init_repo, isolate_git
from tests.project import make_project, open_store


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, object]]:
    try:
        main(list(args))
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    return code, json.loads(capsys.readouterr().out)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    isolate_git(monkeypatch)
    monkeypatch.delenv("RODOKMEN_SEARCH", raising=False)


def _project(root: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    project = make_project(
        root,
        *evidence_chain("os-0002"),
        *evidence_chain("os-0003"),
        person("os-0001"),
        person("os-0002"),
        person("os-0003"),
        birth("tv-000001", "os-0002"),
        couple("vz-000001", "os-0002", "os-0003"),
        parent_child("vz-000002", "os-0002", "os-0003", preferred=True),
        note("po-0001", "{os-0002} a {os-0002|děda} a {os-0002:roky}, ne {os-0003}."),
    )
    monkeypatch.chdir(root)
    return project


def _text(root: Path, rel: str) -> str:
    return (root / "data" / rel).read_text(encoding="utf-8")


def test_renumber_rewrites_every_reference_and_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, monkeypatch)
    code, out = _run(capsys, "renumber", "os-0002")
    assert (code, out["old"], out["new"]) == (0, "os-0002", "os-0004")
    assert not (tmp_path / "data/person/os-0002.json").exists()
    assert (tmp_path / "data/person/os-0004.json").exists()
    assert out["references"] == ["po-0001", "tv-000001", "vz-000001", "vz-000002", "zt-0101"]
    for rel in ("note/po-0001.json", "fact/tv-000001.json", "couple/vz-000001.json", "parent_child/vz-000002.json"):
        assert "os-0002" not in _text(tmp_path, rel)
    assert "{os-0004} a {os-0004|děda} a {os-0004:roky}, ne {os-0003}." in _text(tmp_path, "note/po-0001.json")
    with open_store(project) as store:
        assert store.integrity() == ()
        assert [(r.old, r.new) for r in store.redirects()] == [("os-0002", ("os-0004",))]
        # partners stay sorted by ID
        assert store.get(RelationshipId("vz-000001")).partners == ("os-0003", "os-0004")  # pyright: ignore


def test_renumber_persona_also_rewrites_the_import_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run = ImportRun(
        at="2026-01-02T03:04:05+01:00",  # pyright: ignore[reportArgumentType]
        file="stromy/a.ged",
        sha256="0" * 64,
        format="gedcom-7",
        counts=ImportCounts(
            records_new=0,
            records_updated=0,
            records_unchanged=0,
            records_removed=0,
            personas_new=0,
            surnames_new=0,
        ),
        edited=(PersonaId("vy-000001"),),
    )
    project = make_project(
        tmp_path,
        *evidence_chain("os-0001")[1:],
        evolve(source("zd-0001"), imports=(run,)),
        person("os-0001"),
        birth("tv-000001", "os-0001"),
    )
    monkeypatch.chdir(tmp_path)
    code, out = _run(capsys, "renumber", "vy-000001")
    assert (code, out["new"]) == (0, "vy-000002")
    with open_store(project) as store:
        assert store.integrity() == ()
        changed = store.get_as(Source, SourceId("zd-0001"))
        assert changed.imports[0].edited == ("vy-000002",)
        assert "vy-000002" in _text(tmp_path, "fact/tv-000001.json")


def test_renumber_rewrites_old_urls_and_earlier_redirects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _project(tmp_path, monkeypatch)
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0009"), new=(PersonId("os-0002"),), note="{os-0002}"))
        tx.add_old_url(OldUrl(path="stare/a.html", person=PersonId("os-0002")))
    code, _ = _run(capsys, "renumber", "os-0002")
    assert code == 0
    with open_store(project) as store:
        assert store.integrity() == ()
        first = store.redirects()[0]
        assert (first.old, first.new, first.note) == ("os-0009", ("os-0010",), "{os-0010}")
        assert [u.person for u in store.old_urls()] == ["os-0010"]


def test_new_id_is_above_every_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch)
    init_repo(tmp_path)
    commit_all(tmp_path, "base")
    git(tmp_path, "checkout", "-q", "-b", "other")
    extra = tmp_path / "data/person/os-0040.json"
    extra.write_text(_text(tmp_path, "person/os-0001.json").replace("os-0001", "os-0040"), encoding="utf-8")
    commit_all(tmp_path, "other clone")
    git(tmp_path, "checkout", "-q", "main")
    code, out = _run(capsys, "renumber", "os-0002")
    assert (code, out["new"]) == (0, "os-0041")


def _two_clones(root: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    """Branches `main` and `other` each add their own os-0004 and a note about them."""
    project = _project(root, monkeypatch)
    init_repo(root)
    commit_all(root, "base")
    for branch, sex, name in (("other", "F", "po-0003"), ("main", "M", "po-0002")):
        git(root, "checkout", "-q", *(["-b", branch] if branch == "other" else [branch]))
        with open_store(project) as store, store.transaction() as tx:
            tx.put(evolve(person("os-0004"), sex=sex))
            tx.put(note(name, f"{{os-0004}} z větve {branch}"))
        commit_all(root, branch)
    return project


def test_renumber_before_the_merge_keeps_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _two_clones(tmp_path, monkeypatch)
    code, out = _run(capsys, "renumber", "os-0004")
    assert code == 0
    new = str(out["new"])
    commit_all(tmp_path, "renumber")
    git(tmp_path, "merge", "-q", "--no-edit", "other")
    with open_store(project) as store:
        assert store.integrity() == ()
    assert f"{{{new}}} z větve main" in _text(tmp_path, "note/po-0002.json")
    assert "{os-0004} z větve other" in _text(tmp_path, "note/po-0003.json")
    assert '"F"' in _text(tmp_path, "person/os-0004.json")


def test_renumber_refuses_during_a_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_clones(tmp_path, monkeypatch)
    with pytest.raises(Exception, match="returned non-zero"):
        git(tmp_path, "merge", "--no-edit", "other")
    code, out = _run(capsys, "renumber", "os-0004")
    assert (code, out["error"]) == (2, "git_in_progress")
    assert "git merge --abort" in str(out["hint"])


@pytest.mark.parametrize("keep", ["--ours", "--theirs"])
def test_renumber_refuses_after_the_clash_was_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], keep: str
) -> None:
    _two_clones(tmp_path, monkeypatch)
    with pytest.raises(Exception, match="returned non-zero"):
        git(tmp_path, "merge", "--no-edit", "other")
    git(tmp_path, "checkout", keep, "data/person/os-0004.json")
    commit_all(tmp_path, "merged")
    code, out = _run(capsys, "renumber", "os-0004")
    assert (code, out["error"]) == (2, "already_merged")


def test_renumber_follows_the_current_search_and_warns_about_the_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path, source("zd-0001"), person("os-0001"), search("hl-0001"))
    with (tmp_path / "rodokmen.toml").open("a", encoding="utf-8") as config:
        config.write("# os-0001\n")
    monkeypatch.chdir(tmp_path)
    set_current_search(tmp_path, SearchId("hl-0001"))
    monkeypatch.setenv(SESSION_ENV, "druha")
    set_current_search(tmp_path, SearchId("hl-0001"))
    code, out = _run(capsys, "renumber", "hl-0001")
    assert code == 0
    assert stored_search(load_project(tmp_path).root) == "hl-0002"
    assert [id for _, id in all_stored(tmp_path)] == ["hl-0002", "hl-0002"]  # also of another session
    code, out = _run(capsys, "renumber", "os-0001")
    assert code == 0
    assert "rodokmen.toml" in str(out["note"])


@pytest.mark.parametrize(
    ("id", "error"),
    [("os-12", "bad_id"), ("intro", "bad_id"), ("os-0099", "not_found"), ("os-0009", "redirected_id")],
)
def test_renumber_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], id: str, error: str
) -> None:
    project = _project(tmp_path, monkeypatch)
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0009"), new=(PersonId("os-0001"),)))
    code, out = _run(capsys, "renumber", id)
    assert (code, out["error"]) == (2, error)
    assert out["hint"]


def test_renumber_text_lists_what_was_rewritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as exc:
        main(["--text", "renumber", str(FactId("tv-000001"))])
    assert not exc.value.code
    text = capsys.readouterr().out
    assert "tv-000001 je nově tv-000002" in text
    assert "data/fact/tv-000002.json" in text
