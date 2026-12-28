"""`rodokmen media add` from the command line."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.common import MediaFile
from rodokmen.model.enums import SearchResult
from rodokmen.model.ids import MediaId, SearchId
from rodokmen.model.log import LogEntry
from rodokmen.model.research import Search
from rodokmen.project import load_project
from rodokmen.research.current import SEARCH_ENV, set_current_search
from rodokmen.storage.log import read_log
from rodokmen.storage.store import Store
from tests.factories import search, source
from tests.project import make_project


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv(SEARCH_ENV, raising=False)
    root = tmp_path / "p"
    make_project(root, source("zd-0001"), search("hl-0001"))
    (root / "vyzkum" / "x").mkdir(parents=True)
    (root / "vyzkum" / "x" / "1.jpg").write_bytes(b"first")
    (root / "vyzkum" / "x" / "2.jpg").write_bytes(b"second")
    monkeypatch.chdir(root / "vyzkum")  # paths are relative to the current folder
    return root


def test_add(cli: Callable[[list[str]], Result], root: Path) -> None:
    first = cli(["media", "add", "x/1.jpg", "--kind", "scan"])
    assert first.exit_code == 0, first.stdout
    out = json.loads(first.stdout)
    assert (out["path"], out["search"]) == ("vyzkum/x/1.jpg", None)

    set_current_search(root, SearchId("hl-0001"))
    args = ["x/2.jpg", "--kind", "crop", "--found", "křest", "--derived-from", out["media"], "--publish"]
    second = cli(["--text", "media", "add", *args])
    assert second.exit_code == 0, second.stdout
    assert "vyzkum/x/2.jpg" in second.stdout and "hl-0001" in second.stdout


def test_add_to_a_named_search(cli: Callable[[list[str]], Result], root: Path) -> None:
    """Also to an ended one, and not to the one that is running."""
    with Store.open(load_project(root)) as store, store.transaction() as tx:
        tx.put(search("hl-0002", SearchResult.NOT_FOUND))
    set_current_search(root, SearchId("hl-0001"))

    r = cli(["media", "add", "x/1.jpg", "--kind", "scan", "--search", "hl-0002"])

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["search"] == "hl-0002"
    with Store.open(load_project(root)) as store, store.read():
        named, running = store.get(SearchId("hl-0002")), store.get(SearchId("hl-0001"))
    assert isinstance(named, Search) and isinstance(running, Search)
    assert (named.media, running.media) == ((out["media"],), ())


def test_add_to_a_search_that_is_not_there(cli: Callable[[list[str]], Result], root: Path) -> None:
    r = cli(["media", "add", "x/1.jpg", "--kind", "scan", "--search", "hl-0009"])
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, "not_found")
    assert not list((root / "data" / "media").glob("*.json"))


def test_a_failed_log_is_a_note_not_an_error(
    cli: Callable[[list[str]], Result], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(root: Path, entry: LogEntry) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("rodokmen.write.media.append_log", fail)
    set_current_search(root, SearchId("hl-0001"))
    r = cli(["media", "add", "x/1.jpg", "--kind", "scan"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["search"], out["media"][:3]) == ("hl-0001", "so-")
    assert "znovu ho nepřidávej" in out["note"] and "disk full" in out["note"]


@pytest.mark.parametrize("failing", ["store.clear_journal", "journal._run"])
def test_an_unfinished_write_is_a_note_not_an_error(
    cli: Callable[[list[str]], Result], root: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    def fail(*args: object) -> None:
        raise OSError("disk full")

    set_current_search(root, SearchId("hl-0001"))
    with monkeypatch.context() as m:
        m.setattr(f"rodokmen.storage.{failing}", fail)
        r = cli(["media", "add", "x/1.jpg", "--kind", "scan"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert "znovu ho nepřidávej" in out["note"] and "disk full" in out["note"]
    assert [e.event for e in read_log(root)] == ["media"]
    again = cli(["media", "add", "x/1.jpg", "--kind", "scan"])  # finishes the write first
    assert json.loads(again.stdout)["error"] == "media_exists" and out["media"] in again.stdout


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["../../x.jpg", "--kind", "scan"], "bad_path"),
        (["x/1.jpg", "--kind", "scan", "--derived-from", "os-0001"], "bad_id"),
    ],
)
def test_errors(cli: Callable[[list[str]], Result], root: Path, args: list[str], error: str) -> None:
    r = cli(["media", "add", *args])
    assert r.exit_code == 2, r.stdout
    assert json.loads(r.stdout)["error"] == error


def test_add_a_scan_kept_only_on_the_disk(cli: Callable[[list[str]], Result], root: Path) -> None:
    link = "https://archiv.example/d/12/46"
    r = cli(["media", "add", "x/1.jpg", "--kind", "scan", "--disk-only", "--origin", link])
    assert r.exit_code == 0, r.stdout
    with Store.open(load_project(root)) as store, store.read():
        media = store.get(MediaId(json.loads(r.stdout)["media"]))
    assert isinstance(media, MediaFile) and media.disk_only and media.origin == link


def test_add_more_files_with_common_options(cli: Callable[[list[str]], Result], root: Path) -> None:
    link = "https://archiv.example/d/12"
    options = ["--kind", "scan", "--disk-only", "--origin", link, "--search", "hl-0001"]
    r = cli(["media", "add", "x/1.jpg", "x/2.jpg", *options])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert [f["path"] for f in out["files"]] == ["vyzkum/x/1.jpg", "vyzkum/x/2.jpg"] and out["search"] == "hl-0001"
    with Store.open(load_project(root)) as store, store.read():
        assert store.get_as(Search, SearchId("hl-0001")).media == tuple(f["media"] for f in out["files"])
        assert all(store.get_as(MediaFile, MediaId(f["media"])).origin == link for f in out["files"])


def test_a_list_overrides_the_common_options(cli: Callable[[list[str]], Result], root: Path) -> None:
    own = {"path": "x/2.jpg", "kind": "crop", "disk_only": False, "found": "křest", "publish": True}
    (root / "vyzkum/list.json").write_text(json.dumps([{"path": "x/1.jpg"}, own]), encoding="utf-8")
    link = "https://archiv.example/d/12"
    r = cli(["media", "add", "--list", "list.json", "--kind", "scan", "--disk-only", "--origin", link])
    assert r.exit_code == 0, r.stdout
    ids = [MediaId(f["media"]) for f in json.loads(r.stdout)["files"]]
    with Store.open(load_project(root)) as store, store.read():
        first, second = (store.get_as(MediaFile, id) for id in ids)
    assert (first.kind, first.disk_only, first.found, first.publish) == ("scan", True, None, False)
    assert (second.kind, second.disk_only, second.found, second.publish) == ("crop", False, "křest", True)
    assert second.origin == link


@pytest.mark.parametrize(
    ("args", "listed", "code"),
    [
        (["x/1.jpg", "x/9.jpg", "--kind", "scan"], None, "bad_path"),
        (["x/1.jpg", "x/2.jpg"], None, "usage"),
        ([], None, "usage"),
        (["--kind", "scan"], [], "usage"),
        (["--kind", "scan"], [{"path": "x/1.jpg", "neznam": 1}], "bad_list"),
        (["--kind", "scan"], {"path": "x/1.jpg"}, "bad_list"),
    ],
)
def test_all_files_or_none(
    cli: Callable[[list[str]], Result], root: Path, args: list[str], listed: object, code: str
) -> None:
    if listed is not None:
        (root / "vyzkum/list.json").write_text(json.dumps(listed), encoding="utf-8")
        args = [*args, "--list", "list.json"]
    r = cli(["media", "add", *args])
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, code)
    assert not list((root / "data" / "media").glob("*.json"))
