"""Warnings about stored files that are not on the disk, or have another content there."""

import hashlib
import os
import sys
from pathlib import Path

import pytest

from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import MediaId
from rodokmen.project import Project
from rodokmen.rules.warnings import RULES, ResearchWarning, check_warnings
from rodokmen.write import media_hashes
from tests.factories import attr
from tests.project import make_project, open_store

CONTENT = b"scan"


def media(n: int, *, disk_only: bool = False) -> MediaFile:
    return MediaFile(
        id=MediaId(f"so-{n:06d}"),
        kind=MediaKind.SCAN,
        path=f"vyzkum/a/{n}.jpg",
        sha256=hashlib.sha256(CONTENT).hexdigest(),
        size=len(CONTENT),
        mime="image/jpeg",
        origin="https://archiv.example/d/12/46" if disk_only else None,
        disk_only=disk_only,
        attribution=attr(),
    )


def put(root: Path, n: int, content: bytes = CONTENT) -> Path:
    path = root / f"vyzkum/a/{n}.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def found(project: Project) -> list[tuple[str, tuple[str, ...]]]:
    return [(w.rule, w.ids) for w in warnings(project)]


def warnings(project: Project) -> list[ResearchWarning]:
    names = [name for name, _ in RULES if name in ("media_missing", "media_changed")]
    assert len(names) == 2
    with open_store(project) as store:
        return [w for name in names for w in check_warnings(store, project, name)]


def test_quiet_when_every_file_is_as_recorded(tmp_path: Path) -> None:
    project = make_project(tmp_path, media(1), media(2, disk_only=True))
    put(tmp_path, 1)
    put(tmp_path, 2)
    assert found(project) == []


@pytest.mark.parametrize("disk_only", [False, True])
def test_a_missing_file_is_named(tmp_path: Path, disk_only: bool) -> None:
    project = make_project(tmp_path, media(1, disk_only=disk_only), media(2, disk_only=True))
    put(tmp_path, 2)
    assert found(project) == [("media_missing", ("so-000001",))]


def test_a_new_clone_without_the_scans_gets_one_warning(tmp_path: Path) -> None:
    project = make_project(tmp_path, *(media(n, disk_only=True) for n in range(1, 6)), media(6))
    put(tmp_path, 6)
    [only] = warnings(project)
    assert (only.rule, only.ids) == ("media_missing", ()) and "5" in only.message


@pytest.mark.parametrize("content", [b"longer content", b"SCAN"])
def test_another_content_is_named(tmp_path: Path, content: bytes) -> None:
    project = make_project(tmp_path, media(1), media(2, disk_only=True))
    put(tmp_path, 1, content)
    put(tmp_path, 2, content)
    assert found(project) == [("media_changed", ("so-000001",)), ("media_changed", ("so-000002",))]


def test_an_unchanged_file_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, media(1))
    path = put(tmp_path, 1)
    assert found(project) == []
    read: list[Path] = []
    real = media_hashes.sha256_of
    monkeypatch.setattr(media_hashes, "sha256_of", lambda p: read.append(p) or real(p))  # pyright: ignore
    assert found(project) == [] and read == []
    if sys.platform == "win32":
        return  # keeps no time of the last change, only what anybody can set
    before = path.stat()
    path.write_bytes(b"SCAN")  # as long as before, and with the old time
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert found(project) == [("media_changed", ("so-000001",))] and read == [path]


@pytest.mark.parametrize("cache", ["{broken", "[]", '{"vyzkum/a/1.jpg": 5}'])
def test_a_broken_cache_is_ignored(tmp_path: Path, cache: str) -> None:
    project = make_project(tmp_path, media(1))
    put(tmp_path, 1, b"SCAN")
    (tmp_path / media_hashes.CACHE_PATH).write_text(cache, encoding="utf-8")
    assert found(project) == [("media_changed", ("so-000001",))]
