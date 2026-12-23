import json
from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import JsonValue
from typer.testing import Result

from rodokmen.commands.migrate import open_worktrees, run_migrate
from rodokmen.errors import RodokmenError
from rodokmen.migrations import MIGRATIONS, Migration
from rodokmen.model.enums import Sex
from rodokmen.model.kinds import EntityKind, encode_entity
from rodokmen.project import CONFIG_FILE, DATA_FORMAT, init_project, load_project
from rodokmen.storage.journal import JOURNAL
from tests.crash import crash_on_replace
from tests.factories import person, surname, write_entity
from tests.gitutil import commit_all, git, init_repo, isolate_git


def rename_field(old: str, new: str) -> Callable[[EntityKind, JsonValue], JsonValue]:
    def apply(kind: EntityKind, data: JsonValue) -> JsonValue:
        if kind is not EntityKind.SURNAME or not isinstance(data, dict) or old not in data:
            return data
        return {(new if k == old else k): v for k, v in data.items()}

    return apply


def set_format(root: Path, n: int) -> None:
    path = root / CONFIG_FILE
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(f"data_format = {n}\n" if ln.startswith("data_format") else ln for ln in lines))


@pytest.fixture
def project_v0(tmp_path: Path) -> Path:
    """Format 0: a surname file with `old_name` (last) instead of `name`, and an untouched person."""
    root = tmp_path / "p"
    init_project(root, "Test")
    set_format(root, 0)
    write_entity(root, person("os-0001"))
    path = root / "data" / "surname" / "pj-0001.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {"id": "pj-0001", "stems": ["testovsk"], "attribution": {"by": "claude"}, "old_name": "Testovský"},
            ensure_ascii=False,
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    return root


def test_migrate_applies_chain(project_v0: Path) -> None:
    rename = Migration(source=0, apply=rename_field("old_name", "name"))
    out = run_migrate(project_v0, (rename,), target=1)
    assert (out.from_format, out.to_format, out.files_changed) == (0, 1, 1)
    assert load_project(project_v0).config.data_format == 1
    expected = encode_entity(surname("pj-0001", "Testovský", ("testovsk",)))
    assert (project_v0 / "data/surname/pj-0001.json").read_bytes() == expected  # canonical shape and order
    assert (project_v0 / "data/person/os-0001.json").read_bytes() == encode_entity(person("os-0001"))
    assert not (project_v0 / JOURNAL).exists()
    toml = (project_v0 / CONFIG_FILE).read_text(encoding="utf-8")
    assert toml.splitlines()[0] == "data_format = 1" and 'name = "Test"' in toml


def test_migrate_invalid_result_changes_nothing(project_v0: Path) -> None:
    before = (project_v0 / "data/surname/pj-0001.json").read_bytes()
    noop = Migration(source=0, apply=lambda _kind, data: data)
    with pytest.raises(RodokmenError) as e:
        run_migrate(project_v0, (noop,), target=1)
    assert e.value.code == "migration_invalid" and "pj-0001" in e.value.message
    assert (project_v0 / "data/surname/pj-0001.json").read_bytes() == before
    assert load_project(project_v0, check_format=False).config.data_format == 0


def test_migrate_missing_step(project_v0: Path) -> None:
    with pytest.raises(RodokmenError) as e:
        run_migrate(project_v0, (), target=1)
    assert e.value.code == "migration_missing"


def test_migrate_refuses_newer_format(tmp_path: Path) -> None:
    root = tmp_path / "p"
    init_project(root, "Test")
    set_format(root, DATA_FORMAT + 1)
    with pytest.raises(RodokmenError) as e:
        run_migrate(root)
    assert e.value.code == "data_format_mismatch"


def test_migrate_noop_when_current(tmp_path: Path) -> None:
    root = tmp_path / "p"
    init_project(root, "Test")
    write_entity(root, person("os-0001"))
    toml = (root / CONFIG_FILE).read_bytes()
    out = run_migrate(root)
    assert (out.from_format, out.to_format, out.files_changed) == (DATA_FORMAT, DATA_FORMAT, 0)
    assert (root / CONFIG_FILE).read_bytes() == toml
    assert MIGRATIONS == ()


@pytest.fixture
def git_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    isolate_git(monkeypatch)
    root = tmp_path / "repo"
    init_project(root, "Test")
    init_repo(root)
    commit_all(root, "init")
    return root


def test_open_worktrees(git_project: Path, tmp_path: Path) -> None:
    assert open_worktrees(git_project) == ()
    side = tmp_path / "side"
    git(git_project, "worktree", "add", "-q", str(side))
    assert open_worktrees(git_project) == (str(side.resolve()),)


def test_open_worktrees_outside_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    assert open_worktrees(tmp_path) == ()


def test_migrate_refuses_with_worktrees(git_project: Path, tmp_path: Path) -> None:
    side = tmp_path / "side"
    git(git_project, "worktree", "add", "-q", str(side))
    with pytest.raises(RodokmenError) as e:
        run_migrate(git_project)
    assert e.value.code == "worktrees_open"
    assert e.value.hint is not None and e.value.hint.startswith("nejdřív slouč nebo zavři: ")
    assert str(side.resolve()) in e.value.hint


def test_cli_migrate(cli: Callable[[list[str]], Result], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "p"
    init_project(root, "Test")
    monkeypatch.chdir(root)
    r = cli(["migrate"])
    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout) == {"from_format": DATA_FORMAT, "to_format": DATA_FORMAT, "files_changed": 0}


def test_interrupted_migration_is_not_applied_twice(project_v0: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Crash after the data renames, before the rodokmen.toml rename (the last op): the rerun finishes the journal
    and sees the new format, so the chain does not run over migrated data again."""
    calls: list[EntityKind] = []
    rename = rename_field("old_name", "name")

    def counting(kind: EntityKind, data: JsonValue) -> JsonValue:
        calls.append(kind)
        return rename(kind, data)

    step = Migration(source=0, apply=counting)
    crash_on_replace(monkeypatch, after=1)  # the surname file is renamed, rodokmen.toml is not
    with pytest.raises(SystemExit):
        run_migrate(project_v0, (step,), target=1)
    monkeypatch.undo()
    assert load_project(project_v0, check_format=False).config.data_format == 0
    calls.clear()
    out = run_migrate(project_v0, (step,), target=1)
    assert calls == []
    assert (out.from_format, out.to_format, out.files_changed) == (1, 1, 0)
    assert load_project(project_v0).config.data_format == 1
    expected = encode_entity(surname("pj-0001", "Testovský", ("testovsk",)))
    assert (project_v0 / "data/surname/pj-0001.json").read_bytes() == expected
    assert not (project_v0 / JOURNAL).exists()


def test_migrate_recover_forgets_index_stamps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """migrate finishes an interrupted commit like Store.open: the index must re-hash the files it renamed."""
    import sqlite3

    from rodokmen.storage import store as store_module
    from rodokmen.storage.index import INDEX_PATH
    from rodokmen.storage.store import Store

    root = tmp_path / "p"
    init_project(root, "Test")
    write_entity(root, person("os-0001"))
    s = Store.open(load_project(root))

    def crash(*args: object) -> None:
        raise SystemExit("crash")

    monkeypatch.setattr(store_module, "record_file", crash)
    with pytest.raises(SystemExit), s.transaction() as tx:
        tx.put(person("os-0001", Sex.F))
    monkeypatch.undo()
    s.close()
    assert (root / JOURNAL).exists()
    run_migrate(root)
    conn = sqlite3.connect(root / INDEX_PATH)
    try:
        (stamp,) = conn.execute("select mtime_ns from file where path = 'data/person/os-0001.json'").fetchone()
    finally:
        conn.close()
    assert stamp is None


def test_migrate_forgets_stamps_of_migrated_files(project_v0: Path) -> None:
    import sqlite3

    from rodokmen.storage.index import INDEX_PATH, open_index, refresh

    conn = open_index(project_v0)
    refresh(conn, project_v0)
    conn.close()
    run_migrate(project_v0, (Migration(source=0, apply=rename_field("old_name", "name")),), target=1)
    conn = sqlite3.connect(project_v0 / INDEX_PATH)
    try:
        stamps = dict(conn.execute("select path, mtime_ns from file").fetchall())
    finally:
        conn.close()
    assert stamps["data/surname/pj-0001.json"] is None
    assert stamps["data/person/os-0001.json"] is not None  # unchanged by the migration
