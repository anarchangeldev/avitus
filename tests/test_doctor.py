import json
import shutil
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from pathlib import Path

import pytest

from rodokmen.commands.doctor import Check, CheckStatus, run_doctor
from rodokmen.project import init_project


def check(start: Path, name: str) -> Check:
    return next(c for c in run_doctor(start).checks if c.name == name)


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "state"
    folder.mkdir()
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(folder))
    return folder


@pytest.fixture
def images(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "images"
    monkeypatch.setenv("RODOKMEN_SNIMKY", str(folder))
    return folder


@contextmanager
def mode(folder: Path, bits: int) -> Generator[None]:
    before = folder.stat().st_mode
    folder.chmod(bits)
    try:
        yield
    finally:
        folder.chmod(before)


def files_under(folder: Path) -> list[Path]:
    return sorted(folder.rglob("*"))


def test_doctor_outside_project_warns(tmp_path: Path) -> None:
    rep = run_doctor(tmp_path)
    statuses = {c.name: c.status for c in rep.checks}
    assert statuses["project"] == CheckStatus.WARN
    assert statuses["python"] == CheckStatus.OK
    assert "node" in statuses


@pytest.mark.parametrize(("version", "status"), [("v22.17.9", CheckStatus.WARN), ("v22.18.0", CheckStatus.OK)])
def test_node_must_be_new_enough_for_the_website(
    version: str, status: CheckStatus, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("node", "npm"):
        (tmp_path / name).write_text(f"#!/bin/sh\necho {version}\n", encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    [node] = [c for c in run_doctor(tmp_path).checks if c.name == "node"]
    assert node.status is status and version in node.detail
    assert (node.hint is None) == (status is CheckStatus.OK)
    if status is CheckStatus.WARN:
        assert "22.18" in node.detail and "nodejs.org" in (node.hint or "")


def test_doctor_in_project_ok(tmp_path: Path) -> None:
    init_project(tmp_path, "T")
    rep = run_doctor(tmp_path)
    assert {c.name: c.status for c in rep.checks}["project"] == CheckStatus.OK


def test_doctor_broken_config_is_error(tmp_path: Path) -> None:
    (tmp_path / "rodokmen.toml").write_text("name = 1\n")
    rep = run_doctor(tmp_path)
    project = next(c for c in rep.checks if c.name == "project")
    assert project.status == CheckStatus.ERROR
    assert project.hint


def test_doctor_pillow(tmp_path: Path) -> None:
    pillow = check(tmp_path, "pillow")
    assert pillow.status == CheckStatus.OK
    assert pillow.detail[0].isdigit()


@pytest.mark.parametrize("found,status", [("/usr/bin/curl", CheckStatus.OK), (None, CheckStatus.WARN)])
def test_doctor_curl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, found: str | None, status: CheckStatus) -> None:
    def which(name: str) -> str | None:
        return found if name == "curl" else None

    monkeypatch.setattr(shutil, "which", which)
    curl = check(tmp_path, "curl")
    assert curl.status == status
    assert found or "brake curl" in curl.detail


def test_doctor_creates_nothing(tmp_path: Path, state: Path, images: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(state / "new" / "deeper"))
    before = files_under(tmp_path)
    rep = run_doctor(tmp_path)
    assert files_under(tmp_path) == before
    statuses = {c.name: c.status for c in rep.checks}
    assert statuses["brake"] == statuses["image_cache"] == CheckStatus.OK


def test_doctor_default_folders_are_not_created(tmp_path: Path) -> None:
    run_doctor(tmp_path)
    assert not (Path.home() / ".cache").exists()
    assert not (Path(tempfile.gettempdir()) / "rodokmen_slusne").exists()


def test_doctor_brake_ok(tmp_path: Path, state: Path) -> None:
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.OK
    assert str(state) in brake.detail
    assert files_under(state) == []


def test_doctor_brake_shows_stopped_sites(tmp_path: Path, state: Path) -> None:
    until = time.time() + 3600
    (state / "archives.cz.json").write_text(json.dumps({"stop": until, "duvod": "HTTP 429"}))
    (state / "example.cz.json").write_text(json.dumps({"stop": time.time() - 5, "duvod": "HTTP 503"}))
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert "archives.cz do " in brake.detail and "HTTP 429" in brake.detail
    at = time.localtime(until)
    assert f"{at.tm_hour}:{at.tm_min:02}" in brake.detail  # tomorrow has a date and no leading zero
    assert "example.cz" not in brake.detail
    assert brake.hint and "rodokmen brake status" in brake.hint
    assert [p.name for p in files_under(state)] == ["archives.cz.json", "example.cz.json"]


def test_doctor_brake_unreadable_state_is_warn(tmp_path: Path, state: Path) -> None:
    (state / "archives.cz.json").mkdir()
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert "archives.cz" in brake.detail


def test_doctor_brake_shows_a_stop_it_can_only_read(tmp_path: Path, state: Path) -> None:
    (state / "archives.cz.json").write_text(json.dumps({"stop": time.time() + 3600, "duvod": "HTTP 429"}))
    with mode(state, 0o500):
        brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert "archives.cz do " in brake.detail and "nejde zapisovat" in brake.detail


@pytest.mark.parametrize("memory_only", [False, True])
def test_doctor_brake_folder_not_writable(
    tmp_path: Path, state: Path, monkeypatch: pytest.MonkeyPatch, memory_only: bool
) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(blocker / "state"))
    if memory_only:
        monkeypatch.setattr(tempfile, "tempdir", str(blocker))
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert str(blocker / "state") in brake.detail
    assert ("jen v paměti" in brake.detail) == memory_only


def test_doctor_image_cache(tmp_path: Path, images: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (images / "web").mkdir(parents=True)
    (images / "web" / "a.jpg").write_bytes(b"x" * 3 * 1024**2)
    monkeypatch.setenv("RODOKMEN_SNIMKY_GB", "2")
    cached = check(tmp_path, "image_cache")
    assert cached.status == CheckStatus.OK
    assert cached.detail == f"{images}: 3 MB z 2 GB"


@pytest.mark.parametrize("value", ["mnoho", "nan", "inf", "-1", "1e300"])
def test_doctor_image_cache_invalid_limit(
    tmp_path: Path, images: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("RODOKMEN_SNIMKY_GB", value)
    cached = check(tmp_path, "image_cache")
    assert cached.status == CheckStatus.WARN
    assert "RODOKMEN_SNIMKY_GB" in cached.detail and value in cached.detail
    assert cached.hint


@pytest.mark.parametrize("content", ["garbage{", "[1]", "", '{"stop": "zitra"}', '{"odmitnuti": 5}'])
def test_doctor_brake_damaged_state_file(tmp_path: Path, state: Path, content: str) -> None:
    (state / "archives.cz.json").write_text(content)
    (state / "example.cz.json").write_text("{}")
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert "archives.cz.json" in brake.detail and "example.cz.json" not in brake.detail
    assert brake.hint and str(state) in brake.hint
    assert (state / "archives.cz.json").read_text() == content


def test_doctor_brake_dangling_state_file(tmp_path: Path, state: Path) -> None:
    (state / "archives.cz.json").symlink_to(tmp_path / "gone")
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert "archives.cz.json" in brake.detail


@pytest.mark.parametrize("below", ["", "sub"])
def test_doctor_brake_dangling_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, below: str) -> None:
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "gone" / "far")
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(link / below))
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert str(link / below) in brake.detail


def test_doctor_brake_folder_cannot_be_listed(tmp_path: Path, state: Path) -> None:
    with mode(state, 0o300):
        brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert str(state) in brake.detail and "nejde přečíst" in brake.detail


def test_doctor_brake_nonsense_stop_time(tmp_path: Path, state: Path) -> None:
    (state / "archives.cz.json").write_text(json.dumps({"stop": 1e20, "duvod": "HTTP 429"}))
    (state / "example.cz.json").write_text(json.dumps({"stop": time.time() + 3600, "duvod": "HTTP 503"}))
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert "archives.cz má v souboru stavu nesmyslný čas stopky (HTTP 429)" in brake.detail
    assert "example.cz do " in brake.detail and "HTTP 503" in brake.detail
    assert "out of range" not in brake.detail
    assert brake.hint and str(state) in brake.hint


def test_doctor_brake_shows_stop_in_fallback_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(blocker / "state"))
    fallback = Path(tempfile.gettempdir()) / "rodokmen_slusne"
    fallback.mkdir()
    (fallback / "archives.cz.json").write_text(json.dumps({"stop": time.time() + 3600, "duvod": "HTTP 429"}))
    brake = check(tmp_path, "brake")
    assert brake.status == CheckStatus.WARN
    assert str(fallback) in brake.detail and "archives.cz do " in brake.detail


@pytest.mark.parametrize("kind", ["file", "unreadable", "dangling", "below_dangling"])
def test_doctor_image_cache_unusable_folder(
    tmp_path: Path, images: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    match kind:
        case "file":
            images.write_text("")
        case "unreadable":
            images.mkdir()
        case _:
            images.symlink_to(tmp_path / "gone")
    if kind == "below_dangling":
        monkeypatch.setenv("RODOKMEN_SNIMKY", str(images / "sub"))
    with mode(images, 0o000) if kind == "unreadable" else nullcontext():
        cached = check(tmp_path, "image_cache")
    assert cached.status == CheckStatus.WARN
    assert str(images) in cached.detail
    assert cached.hint and "RODOKMEN_SNIMKY" in cached.hint
