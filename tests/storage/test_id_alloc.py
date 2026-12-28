import multiprocessing
import sqlite3
import subprocess
import time
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import FactId, PersonId
from rodokmen.project import init_project
from rodokmen.storage.ids import IdAllocator, id_state_dir, index_floor
from rodokmen.storage.index import open_index, refresh
from rodokmen.system import SYSTEM
from tests.factories import person, write_entity

_ROUNDS = 50


def _slow_floor(prefix: str) -> int:
    """Called while the counter lock is held: widens the window between reading and writing the counter."""
    time.sleep(0.002)
    return 0


def _take_ids(state_dir: Path, barrier: Barrier, got: "Queue[list[str]]") -> None:
    a = IdAllocator(state_dir, floor=_slow_floor)
    ids: list[str] = []
    try:
        for _ in range(_ROUNDS):
            barrier.wait(timeout=10)  # both processes go for the lock together, every time
            ids.append(str(a.next(PersonId)))
    except Exception as exc:
        barrier.abort()  # do not leave the other one waiting
        got.put([f"chyba: {exc!r}"])  # the test fails at once instead of waiting for a result
        raise
    got.put(ids)


def _git(cwd: Path, *args: str) -> None:
    env = ["-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *env, *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "--allow-empty", "-q", "-m", "init")
    return repo


def test_next_respects_files_and_counter(tmp_path: Path) -> None:
    a = IdAllocator(tmp_path, floor=lambda p: 12 if p == "os" else 0)
    assert a.next(PersonId) == PersonId("os-0013")
    assert a.next(PersonId) == PersonId("os-0014")
    assert a.next(FactId) == FactId("tv-000001")


def test_never_reuses_after_delete(tmp_path: Path) -> None:
    a = IdAllocator(tmp_path, floor=lambda p: 0)
    a.next(PersonId)
    a.next(PersonId)
    assert a.next(PersonId) == PersonId("os-0003")  # floor dropped, the counter did not


def test_creates_missing_state_dir(tmp_path: Path) -> None:
    a = IdAllocator(tmp_path / "a" / "b", floor=lambda p: 0)
    assert a.next(PersonId) == PersonId("os-0001")
    assert (tmp_path / "a" / "b" / "ids.json").is_file()


def test_worktrees_share_state_dir(git_repo: Path) -> None:
    wt = git_repo.parent / "wt"
    _git(git_repo, "worktree", "add", "-q", str(wt))
    assert id_state_dir(git_repo) == id_state_dir(wt) == git_repo / ".git" / "rodokmen"
    assert id_state_dir(git_repo / ".") == git_repo / ".git" / "rodokmen"


def test_state_dir_outside_git(tmp_path: Path) -> None:
    assert id_state_dir(tmp_path) == tmp_path / ".rodokmen"


def test_two_processes_get_distinct_ids(tmp_path: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    got: Queue[list[str]] = ctx.Queue()
    workers = [ctx.Process(target=_take_ids, args=(tmp_path, barrier, got)) for _ in range(2)]
    try:
        for w in workers:
            w.start()
        first, second = got.get(timeout=30), got.get(timeout=30)
        for w in workers:
            w.join(timeout=10)
    finally:
        for w in workers:
            if w.is_alive():
                w.kill()
    assert set(first).isdisjoint(second)
    assert sorted(first + second) == [f"os-{n:04d}" for n in range(1, 2 * _ROUNDS + 1)]  # no gap, no repeat


def test_index_floor_takes_entities_redirects_and_file_keys(tmp_path: Path) -> None:
    init_project(tmp_path, "Test")
    write_entity(tmp_path, person("os-0003"))
    (tmp_path / "data" / "person" / "os-0009.json").write_text("{broken", encoding="utf-8")  # no entity row
    conn = open_index(tmp_path)
    refresh(conn, tmp_path)
    conn.execute("insert into redirect(old, new) values ('os-0020', 'os-0001')")
    conn.execute("insert into file(path, kind, key) values ('x', 'site_text', 'intro')")  # not an ID: ignored
    floor = index_floor(conn)
    assert floor("os") == 20
    assert floor("tv") == 0


def test_index_floor_file_key_alone() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "create table entity(id, kind, path); create table redirect(old, new);"
        " create table file(path, kind, key, mtime_ns, size, sha256);"
        " insert into file(path, kind, key) values ('p', 'person', 'os-0009');"
    )
    assert index_floor(conn)("os") == 9


@pytest.mark.parametrize("content", ["", "{broken", "[1, 2]", '{"os": "x"}'])
def test_broken_counter_file_is_rodokmen_error(tmp_path: Path, content: str) -> None:
    (tmp_path / "ids.json").write_text(content, encoding="utf-8")
    with pytest.raises(RodokmenError) as e:
        IdAllocator(tmp_path, floor=lambda p: 0).next(PersonId)
    assert e.value.code == "ids_invalid"
    assert str(tmp_path / "ids.json") in e.value.message
    assert "smaž" in (e.value.hint or "")


@pytest.mark.skipif(not SYSTEM.opens_folders, reason="the system keeps a journal of them")
def test_counter_rename_is_made_durable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After `os.replace` of ids.json its directory is fsynced, so a crash cannot bring back an old counter."""
    import os
    import stat

    from rodokmen import durable

    real = durable.full_sync
    synced_dirs: list[int] = []

    def fsync(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            synced_dirs.append(fd)
        real(fd)

    monkeypatch.setattr(durable, "full_sync", fsync)
    IdAllocator(tmp_path / "state", lambda prefix: 0).next(PersonId)
    assert synced_dirs


def test_raise_to_never_lowers(tmp_path: Path) -> None:
    a = IdAllocator(tmp_path, lambda _: 0)
    a.raise_to("tv", 40)
    a.raise_to("tv", 10)
    assert a.next(FactId) == FactId("tv-000041")


def test_raise_to_creates_counter_for_new_prefix(tmp_path: Path) -> None:
    a = IdAllocator(tmp_path / "x", lambda _: 0)
    a.raise_to("os", 7)
    assert a.next(PersonId) == PersonId("os-0008")


def test_raise_to_refuses_a_negative_number(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="-1"):
        IdAllocator(tmp_path, lambda _: 0).raise_to("tv", -1)
    assert not (tmp_path / "ids.json").exists()
