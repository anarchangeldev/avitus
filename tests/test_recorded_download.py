"""A scan saved to vyzkum/ is written to the database by the command that downloaded it."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from typer.testing import Result

from rodokmen.archives import ADAPTERS
from rodokmen.archives.base import (
    ArchiveContext,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    deliver,
)
from rodokmen.archives.browser import permalink
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.enums import SearchResult as Ended
from rodokmen.model.ids import MediaId, SearchId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Search
from rodokmen.project import load_project
from rodokmen.research.current import SEARCH_ENV, SESSION_ENV, set_current_search
from rodokmen.storage.store import Store
from tests.factories import search, source
from tests.project import make_project
from tests.test_cli_cache import EBADATELNA, jpeg, result_file

Cli = Callable[[list[str]], Result]
BOOK = "https://aron.vychodoceskearchivy.cz/apu/12"
IMAGE = ["archive", "image", "sample", "v1", "3"]


class Portal:
    """One portal whose scans change with `colour`."""

    name = "sample"
    site = "aron.vychodoceskearchivy.cz"
    has_links = True

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.colour: tuple[int, int, int] = (200, 10, 10)
        self.while_loading: Callable[[], None] = lambda: None

    def search(self, ctx: ArchiveContext, query: str, options: object) -> SearchResult:
        raise NotImplementedError

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        raise NotImplementedError

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        self.while_loading()
        scan = self.folder / f"scan{req.frame}.png"
        Image.new("RGB", (300 + req.frame, 200), self.colour).save(scan)
        return deliver(ctx, self, req, scan)

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        if not self.has_links:
            from rodokmen.errors import RodokmenError

            raise RodokmenError("usage", "Odkaz není.", "")
        return f"{BOOK}/{frame}"


@pytest.fixture
def portal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Portal:
    folder = tmp_path / "scans"
    folder.mkdir()
    portal = Portal(folder)
    monkeypatch.setitem(ADAPTERS, "sample", portal)
    monkeypatch.setattr("rodokmen.commands.archive.is_online", lambda: True)
    return portal


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, portal: Portal) -> Path:
    root = tmp_path / "p"
    make_project(root, source("zd-0001"), search("hl-0001"), search("hl-0002", Ended.NOT_FOUND))
    monkeypatch.chdir(root)
    return root


def ok(result: Result) -> dict[str, Any]:
    assert result.exit_code == 0, result.stdout
    return json.loads(result.stdout.splitlines()[-1])


def files(root: Path) -> list[MediaFile]:
    with Store.open(load_project(root)) as store, store.read():
        return [m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile)]


def media_of(root: Path, id: str) -> tuple[MediaId, ...]:
    with Store.open(load_project(root)) as store, store.read():
        return store.get_as(Search, SearchId(id)).media


def test_a_whole_scan_stays_on_the_disk_with_its_link(cli: Cli, root: Path) -> None:
    out = ok(cli([*IMAGE, "--out", "vyzkum/a/sn3.jpg", "--search", "hl-0001", "--found", "křest"]))

    [media] = files(root)
    assert (media.path, media.kind, media.disk_only) == ("vyzkum/a/sn3.jpg", MediaKind.SCAN, True)
    assert (media.origin, media.found, media.publish) == (f"{BOOK}/3", "křest", False)
    assert (out["recorded"]["media"], out["recorded"]["search"]) == (media.id, "hl-0001")
    assert media_of(root, "hl-0001") == (media.id,)


def test_a_cut_goes_to_git(cli: Cli, root: Path) -> None:
    ok(cli([*IMAGE, "--out", "vyzkum/a/sn3.jpg", "--box", "0,0,0.5,0.5"]))
    [media] = files(root)
    assert (media.kind, media.disk_only, media.origin) == (MediaKind.CROP, False, f"{BOOK}/3")


@pytest.mark.parametrize("args", [[], ["--out", "pracovni/a.jpg"], ["--out", "vyzkum/a.jpg", "--overview"]])
def test_a_look_is_not_recorded(cli: Cli, root: Path, args: list[str]) -> None:
    assert ok(cli([*IMAGE, *args]))["recorded"] is None
    assert files(root) == []


@pytest.mark.parametrize("args", [["--found", "křest"], ["--out", "pracovni/a.jpg", "--search", "hl-0001"]])
def test_what_would_be_lost_is_refused_before_the_download(cli: Cli, root: Path, args: list[str]) -> None:
    result = cli([*IMAGE, *args])
    assert result.exit_code == 2 and "vyzkum/" in result.stdout
    assert not (root / "pracovni").exists()


def test_an_unknown_search_is_refused_before_the_download(cli: Cli, root: Path) -> None:
    result = cli([*IMAGE, "--out", "vyzkum/a.jpg", "--search", "hl-0009"])
    assert result.exit_code == 2 and json.loads(result.stdout)["error"] == "not_found"
    assert not (root / "vyzkum/a.jpg").exists()


def test_which_search_gets_it(cli: Cli, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The named one, that of the variable, or the own one of the session; never the one everybody shares."""
    set_current_search(root, SearchId("hl-0001"))
    shared = cli(["--text", *IMAGE, "--out", "vyzkum/1.jpg"])
    assert "bez hledání" in shared.stdout and "--search" in shared.stdout

    monkeypatch.setenv(SESSION_ENV, "one-session")
    set_current_search(root, SearchId("hl-0001"))
    own = cli(["--text", "archive", "image", "sample", "v1", "4", "--out", "vyzkum/2.jpg"])
    assert "hl-0001" in own.stdout

    monkeypatch.setenv(SEARCH_ENV, "hl-0002")
    out = ok(cli(["archive", "image", "sample", "v1", "5", "--out", "vyzkum/3.jpg"]))
    assert out["recorded"]["search"] == "hl-0002"


def test_the_same_scan_again_is_no_error(cli: Cli, root: Path) -> None:
    first = ok(cli([*IMAGE, "--out", "vyzkum/a.jpg"]))
    again = ok(cli([*IMAGE, "--out", "vyzkum/a.jpg", "--search", "hl-0001"]))
    elsewhere = ok(cli([*IMAGE, "--out", "vyzkum/b.jpg", "--search", "hl-0001"]))

    assert {o["recorded"]["media"] for o in (first, again, elsewhere)} == {files(root)[0].id}
    assert elsewhere["recorded"]["path"] == "vyzkum/a.jpg"
    assert len(files(root)) == 1 and media_of(root, "hl-0001") == (files(root)[0].id,)


def test_an_overwritten_file_changes_its_record(cli: Cli, root: Path, portal: Portal) -> None:
    ok(cli([*IMAGE, "--out", "vyzkum/a.jpg", "--found", "křest"]))
    [old] = files(root)
    portal.colour = (10, 10, 200)
    ok(cli([*IMAGE, "--out", "vyzkum/a.jpg"]))
    [new] = files(root)
    assert (new.id, new.found) == (old.id, "křest") and new.sha256 != old.sha256
    assert cli(["check"]).stdout.count("media_changed") == 0


def test_a_scan_without_a_link_is_downloaded_and_said(cli: Cli, root: Path, portal: Portal) -> None:
    portal.has_links = False
    out = ok(cli([*IMAGE, "--out", "vyzkum/a.jpg"]))
    assert out["recorded"] is None and any("--origin" in note for note in out["notes"])
    assert (root / "vyzkum/a.jpg").is_file() and files(root) == []


FETCH = ["archive", "fetch", "sample", "v1", "3-4", "--out", "vyzkum/kniha_sn{}.jpg"]


def test_fetch_records_each_frame_and_those_already_there(cli: Cli, root: Path) -> None:
    ok(cli([*IMAGE, "--level", "1", "--out", "pracovni/kniha_sn3.jpg"]))
    (root / "vyzkum").mkdir(exist_ok=True)
    (root / "pracovni/kniha_sn3.jpg").rename(root / "vyzkum/kniha_sn3.jpg")

    out = ok(cli([*FETCH, "--search", "hl-0001"]))

    assert (out["kept"], len(out["recorded"])) == (1, 2)
    assert {m.origin for m in files(root)} == {f"{BOOK}/3", f"{BOOK}/4"} and all(m.disk_only for m in files(root))
    assert set(media_of(root, "hl-0001")) == {m.id for m in files(root)}
    assert ok(cli(FETCH))["kept"] == 2 and len(files(root)) == 2


def test_fetch_keeps_the_search_it_started_with(
    cli: Cli, root: Path, portal: Portal, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SESSION_ENV, "one-session")
    set_current_search(root, SearchId("hl-0001"))
    portal.while_loading = lambda: set_current_search(root, SearchId("hl-0002"))
    assert {r["search"] for r in ok(cli(FETCH))["recorded"]} == {"hl-0001"}


def test_a_kept_file_changed_by_somebody_is_left_alone(cli: Cli, root: Path) -> None:
    ok(cli(FETCH))
    old = {m.sha256 for m in files(root)}
    (root / "vyzkum/kniha_sn3.jpg").write_bytes(jpeg(50, 50))
    out = ok(cli(FETCH))
    assert {m.sha256 for m in files(root)} == old
    assert any("kniha_sn3.jpg" in note for note in out["notes"])


def test_an_image_from_the_browser_is_recorded_too(
    cli: Cli, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RODOKMEN_SNIMKY", str(tmp_path / "images"))
    (tmp_path / "state").mkdir()
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "state"))
    args = ["--out", "vyzkum/x.jpg", "--overview", "--search", "hl-0001"]
    out = ok(cli(["cache", "store", str(result_file(root, jpeg(80, 60))), *args]))
    [media] = files(root)
    assert (media.path, media.origin, media.disk_only) == ("vyzkum/x.jpg", EBADATELNA, True)
    assert out["recorded"]["search"] == "hl-0001"


def test_the_link_of_a_browser_image_is_the_permanent_one() -> None:
    """An address of the picture itself may hold a token and expires."""
    picture = "https://www.familysearch.org/dz/v1/3:1:3Q9M-ABCD-EFG/$dist?token=secret"
    assert permalink(picture) == "https://www.familysearch.org/ark:/61903/3:1:3Q9M-ABCD-EFG"
    assert permalink(EBADATELNA) == EBADATELNA
    assert permalink("neco") is None
