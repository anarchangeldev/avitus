import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.storage import journal
from rodokmen.storage.journal import (
    JOURNAL,
    DeleteOp,
    Journal,
    ReplaceOp,
    clear_journal,
    commit_files,
    recover,
)
from rodokmen.storage.lock import LOCK_PATH, write_lock
from tests.crash import crash_on_replace

A = PurePosixPath("data/person/os-0001.json")
B = PurePosixPath("data/person/os-0002.json")
C = PurePosixPath("data/note/po-0001.json")


def _seed(root: Path) -> None:
    for rel in (A, B, C):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"old\n")


def _tmps(root: Path) -> list[Path]:
    return sorted((root / "data").rglob(".*.tmp"))


def test_journal_round_trip() -> None:
    j = Journal(ops=(ReplaceOp(tmp=PurePosixPath("data/person/.a.tmp"), target=A), DeleteOp(target=B)))
    assert Journal.model_validate_json(j.model_dump_json()) == j
    assert j.version == 1


def test_commit_files_writes_and_deletes(tmp_path: Path) -> None:
    _seed(tmp_path)
    new = PurePosixPath("data/place/mi-0001.json")
    commit_files(tmp_path, ((A, b"new A\n"), (new, b"place\n")), (B,))
    assert (tmp_path / A).read_bytes() == b"new A\n"
    assert (tmp_path / new).read_bytes() == b"place\n"
    assert not (tmp_path / B).exists()
    assert (tmp_path / C).read_bytes() == b"old\n"
    assert not (tmp_path / JOURNAL).exists()
    assert _tmps(tmp_path) == []


def test_commit_files_rejects_paths_outside_root(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        commit_files(tmp_path, ((PurePosixPath("../x.json"), b"x"),), ())
    with pytest.raises(ValueError):
        commit_files(tmp_path, (), (PurePosixPath("/etc/passwd"),))


@pytest.mark.parametrize("crash_after", [0, 1, 2])
def test_recover_rolls_forward(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash_after: int) -> None:
    _seed(tmp_path)
    crash_on_replace(monkeypatch, after=crash_after)
    new = PurePosixPath("data/place/mi-0001.json")
    with pytest.raises(SystemExit):
        commit_files(tmp_path, ((A, b"new A\n"), (B, b"new B\n"), (new, b"place\n")), (C,))
    monkeypatch.undo()
    assert (tmp_path / JOURNAL).exists()
    assert set(recover(tmp_path)) == {A, B, new, C}
    assert (tmp_path / new).read_bytes() == b"place\n"
    assert (tmp_path / A).read_bytes() == b"new A\n"
    assert (tmp_path / B).read_bytes() == b"new B\n"
    assert not (tmp_path / C).exists()
    assert not (tmp_path / JOURNAL).exists()
    assert _tmps(tmp_path) == []
    assert recover(tmp_path) == ()  # idempotent


def test_crash_while_writing_tmp_leaves_old_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(tmp_path)
    real = os.fsync
    calls = 0

    def fsync(fd: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:  # the second temporary file
            raise SystemExit("crash")
        real(fd)

    monkeypatch.setattr(journal.os, "fsync", fsync)
    with pytest.raises(SystemExit):
        commit_files(tmp_path, ((A, b"new A\n"), (B, b"new B\n")), (C,))
    monkeypatch.undo()
    assert not (tmp_path / JOURNAL).exists()
    assert _tmps(tmp_path) == []
    assert all((tmp_path / p).read_bytes() == b"old\n" for p in (A, B, C))


def test_recover_without_journal_removes_orphans(tmp_path: Path) -> None:
    _seed(tmp_path)
    (tmp_path / "data/person/.os-0001.json.tmp").write_bytes(b"half")
    (tmp_path / "data/.id_redirects.json.tmp").write_bytes(b"half")
    (tmp_path / ".rodokmen").mkdir()
    (tmp_path / (JOURNAL + ".tmp")).write_bytes(b"{")
    assert recover(tmp_path) == ()
    assert _tmps(tmp_path) == []
    assert not (tmp_path / (JOURNAL + ".tmp")).exists()
    assert (tmp_path / A).read_bytes() == b"old\n"


def test_recover_on_empty_project(tmp_path: Path) -> None:
    assert recover(tmp_path) == ()


def test_keep_journal_until_cleared(tmp_path: Path) -> None:
    _seed(tmp_path)
    commit_files(tmp_path, ((A, b"new A\n"),), (C,), keep_journal=True)
    assert (tmp_path / A).read_bytes() == b"new A\n"
    assert (tmp_path / JOURNAL).exists()
    assert set(recover(tmp_path)) == {A, C}  # re-running finished operations is harmless
    assert (tmp_path / A).read_bytes() == b"new A\n"
    assert not (tmp_path / JOURNAL).exists()
    commit_files(tmp_path, ((B, b"new B\n"),), (), keep_journal=True)
    clear_journal(tmp_path)
    assert not (tmp_path / JOURNAL).exists()


@pytest.mark.parametrize("content", [b"{", b'{"version": 1, "ops": [{"op": "move"}]}'])
def test_recover_rejects_unreadable_journal(tmp_path: Path, content: bytes) -> None:
    _seed(tmp_path)
    (tmp_path / ".rodokmen").mkdir()
    (tmp_path / JOURNAL).write_bytes(content)
    with pytest.raises(RodokmenError) as e:
        recover(tmp_path)
    assert e.value.code == "journal_invalid"
    assert e.value.hint is not None
    assert (tmp_path / JOURNAL).exists()
    assert all((tmp_path / p).read_bytes() == b"old\n" for p in (A, B, C))


# --- lock ---------------------------------------------------------------------------------------------------

_HOLDER = """
import sys, time
from rodokmen.locks import lock
f = open(sys.argv[1], "a")
lock(f.fileno())
print("locked", flush=True)
time.sleep(float(sys.argv[2]))
"""


@pytest.fixture
def held_lock(tmp_path: Path) -> Iterator[tuple[Path, float]]:
    """A second process holds the write lock of `tmp_path` for 0.6 s."""
    path = tmp_path / LOCK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    hold = 0.6
    proc = subprocess.Popen([sys.executable, "-c", _HOLDER, str(path), str(hold)], stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "locked"
    yield tmp_path, hold
    proc.wait(timeout=10)


def test_concurrent_writer_times_out(held_lock: tuple[Path, float]) -> None:
    root, _ = held_lock
    with pytest.raises(RodokmenError) as e, write_lock(root, timeout_s=0.2):
        pass
    assert e.value.code == "write_locked"
    assert e.value.hint is not None


def test_concurrent_writer_waits(held_lock: tuple[Path, float]) -> None:
    root, _ = held_lock
    start = time.monotonic()
    with write_lock(root, timeout_s=10):
        waited = time.monotonic() - start
    assert waited > 0.1


def test_lock_released_after_use(tmp_path: Path) -> None:
    with write_lock(tmp_path, timeout_s=0.2):
        pass
    with write_lock(tmp_path, timeout_s=0.2):
        assert (tmp_path / LOCK_PATH).exists()


def test_recover_removes_orphan_tmp_in_project_root(tmp_path: Path) -> None:
    """A crash before the journal leaves the temporary file of a root-level target (rodokmen.toml of `migrate`)."""
    orphan = tmp_path / journal.tmp_path(PurePosixPath("rodokmen.toml"))
    orphan.write_bytes(b"data_format = 2\n")
    (tmp_path / "rodokmen.toml").write_bytes(b"data_format = 1\n")
    assert recover(tmp_path) == ()
    assert not orphan.exists()
    assert (tmp_path / "rodokmen.toml").read_bytes() == b"data_format = 1\n"


def test_recover_sweeps_only_the_config_tmp_in_root(tmp_path: Path) -> None:
    (tmp_path / ".rodokmen.toml.tmp").write_bytes(b"half")
    (tmp_path / ".editor-swap.tmp").write_bytes(b"not ours")
    assert recover(tmp_path) == ()
    assert not (tmp_path / ".rodokmen.toml.tmp").exists()
    assert (tmp_path / ".editor-swap.tmp").read_bytes() == b"not ours"


def test_unreadable_journal_is_journal_invalid(tmp_path: Path) -> None:
    (tmp_path / JOURNAL).mkdir(parents=True)  # a directory: reading it raises IsADirectoryError
    with pytest.raises(RodokmenError) as e:
        recover(tmp_path)
    assert e.value.code == "journal_invalid"
