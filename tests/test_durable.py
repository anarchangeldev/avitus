"""Writes reach the disk, not only the cache of the drive."""

import errno
import fcntl
import os
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import pytest

from rodokmen import durable
from rodokmen.model.ids import PersonId
from rodokmen.project import ensure_uid_namespace, init_project, load_project
from rodokmen.storage.ids import IdAllocator
from rodokmen.storage.journal import commit_files

FULL = 51  # F_FULLFSYNC of macOS


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What reached the system, on any system: `full` or `plain`."""
    seen: list[str] = []
    monkeypatch.setattr(fcntl, "F_FULLFSYNC", FULL, raising=False)
    monkeypatch.setattr(fcntl, "fcntl", _fcntl(lambda: seen.append("full")))
    monkeypatch.setattr(os, "fsync", _note(seen, "plain"))
    return seen


def _note(seen: list[str], what: str) -> Callable[[int], None]:
    def sync(fd: int) -> None:
        seen.append(what)

    return sync


def _fcntl(then: Callable[[], None]) -> Callable[[int, int], int]:
    def call(fd: int, command: int) -> int:
        assert command == FULL
        then()
        return 0

    return call


def _refuse(code: int) -> Callable[[], None]:
    def fail() -> None:
        raise OSError(code, "no")

    return fail


def test_full_sync_where_the_system_has_it(calls: list[str]) -> None:
    durable.full_sync(1)
    assert calls == ["full"]


def test_plain_sync_without_it(calls: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(fcntl, "F_FULLFSYNC")
    durable.full_sync(1)
    assert calls == ["plain"]


@pytest.mark.parametrize("code", [errno.ENOTSUP, errno.EINVAL, errno.ENOTTY])
def test_plain_sync_when_the_file_system_refuses(calls: list[str], monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    monkeypatch.setattr(fcntl, "fcntl", _fcntl(_refuse(code)))
    durable.full_sync(1)
    assert calls == ["plain"]


def test_a_failed_full_sync_is_an_error(calls: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fcntl, "fcntl", _fcntl(_refuse(errno.EIO)))
    with pytest.raises(OSError):
        durable.full_sync(1)
    assert calls == []


@pytest.mark.parametrize("files", [1, 20])
def test_a_commit_asks_the_drive_a_few_times_whatever_its_size(tmp_path: Path, calls: list[str], files: int) -> None:
    writes = tuple((PurePosixPath(f"data/note/{i}.json"), b"{}") for i in range(files))
    commit_files(tmp_path, writes, ())
    assert calls.count("full") == 5  # tmp files, the journal, its folder (commit point), targets, journal gone
    assert calls.count("plain") == files


def test_the_counter_and_the_config_are_synced_fully(tmp_path: Path, calls: list[str]) -> None:
    IdAllocator(tmp_path / "state", lambda _: 0).next(PersonId)
    assert calls == ["full", "full"]
    calls.clear()
    root = tmp_path / "p"
    init_project(root, "Test")
    config = root / "rodokmen.toml"
    lines = config.read_text(encoding="utf-8").splitlines(keepends=True)
    config.write_text("".join(line for line in lines if not line.startswith("uid_namespace")), encoding="utf-8")
    calls.clear()
    _, added = ensure_uid_namespace(load_project(root))
    assert added and calls == ["full"]
