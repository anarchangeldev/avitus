"""Writes reach the disk, not only the cache of the drive."""

import os
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import pytest

from rodokmen.model.ids import PersonId
from rodokmen.project import ensure_uid_namespace, init_project, load_project
from rodokmen.storage.ids import IdAllocator
from rodokmen.storage.journal import commit_files
from rodokmen.system import SYSTEM


def _note(seen: list[str], what: str) -> Callable[..., None]:
    def sync(*_: object) -> None:
        seen.append(what)

    return sync


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What reached the system, on any system: `full` or `plain`."""
    seen: list[str] = []
    monkeypatch.setattr(type(SYSTEM), "full_sync", _note(seen, "full"))
    monkeypatch.setattr(os, "fsync", _note(seen, "plain"))
    return seen


@pytest.mark.parametrize("files", [1, 20])
def test_a_commit_asks_the_drive_a_few_times_whatever_its_size(tmp_path: Path, calls: list[str], files: int) -> None:
    writes = tuple((PurePosixPath(f"data/note/{i}.json"), b"{}") for i in range(files))
    commit_files(tmp_path, writes, ())
    assert calls.count("full") == (
        5 if SYSTEM.opens_folders else 2
    )  # tmp files, the journal, its folder (commit point), targets, journal gone
    assert calls.count("plain") == files


def test_the_counter_and_the_config_are_synced_fully(tmp_path: Path, calls: list[str]) -> None:
    IdAllocator(tmp_path / "state", lambda _: 0).next(PersonId)
    assert calls == ["full"] * (2 if SYSTEM.opens_folders else 1)
    calls.clear()
    root = tmp_path / "p"
    init_project(root, "Test")
    config = root / "rodokmen.toml"
    lines = config.read_text(encoding="utf-8").splitlines(keepends=True)
    config.write_text("".join(line for line in lines if not line.startswith("uid_namespace")), encoding="utf-8")
    calls.clear()
    _, added = ensure_uid_namespace(load_project(root))
    assert added and calls == ["full"]
