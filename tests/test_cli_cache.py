"""cache store, cache find, cache from-chrome: images from the user's browser, with no request to any archive."""

import base64
import json
import sys
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import Result

from rodokmen.commands.cache import run_cache_find, run_cache_from_chrome, run_cache_store
from rodokmen.errors import RodokmenError
from rodokmen.net.state import StateStore
from tests.rights import deny

UUID = "0123456789abcdef0123456789abcdef"
OPAVA = f"https://digi.archives.cz/da/showZoomifySeparate?imageNumberSeparate=7&myImageUuid={UUID}"
AHMP = f"https://digi.ahmp.cz/pragapublica/showZoomifySeparate?myImageUuid={UUID}"
EBADATELNA = "https://ebadatelna.soapraha.cz/d/123/7"
IMAGE_PATH = "/ximage/0001/book/0007.jpg"


@pytest.fixture
def images(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("RODOKMEN_SNIMKY", str(tmp_path / "images"))
    return tmp_path / "images"


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StateStore:
    (tmp_path / "state").mkdir()
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "state"))
    return StateStore(tmp_path / "state")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, images: Path, store: StateStore) -> Path:
    """The working folder: a project."""
    path = tmp_path / "project"
    path.mkdir()
    (path / "rodokmen.toml").write_text('data_format = 1\nname = "Test"\n', encoding="utf-8")
    monkeypatch.chdir(path)
    return path


def jpeg(width: int, height: int) -> bytes:
    out = BytesIO()
    Image.new("RGB", (width, height), (120, 90, 60)).save(out, "JPEG")
    return out.getvalue()


def size(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


def result_file(root: Path, data: bytes, address: str = EBADATELNA) -> Path:
    url = "data:image/jpeg;base64," + base64.b64encode(data).decode()
    path = root / "result.json"
    path.write_text(json.dumps({"w": 1, "h": 1, "adresa": address, "data": url}), encoding="utf-8")
    return path


def chrome(folder: Path, width: int, height: int, level: int, *, skip: tuple[int, int] | None = None) -> Path:
    """A synthetic "simple" cache with the tiles of one Zoomify level of `width` x `height`."""
    folder.mkdir(parents=True, exist_ok=True)
    for y in range(-(-height // 256)):
        for x in range(-(-width // 256)):
            if (x, y) == skip:
                continue
            key = f"1/0/_dk_https://x.cz https://x.cz https://x.cz{IMAGE_PATH}/TileGroup0/{level}-{x}-{y}.jpg".encode()
            header = (0xFCFB6D1BA7725C30).to_bytes(8, "little") + bytes(4) + len(key).to_bytes(4, "little") + bytes(8)
            body = jpeg(min(256, width - x * 256), min(256, height - y * 256))
            eof = (0xF4FA6F45970D41D8).to_bytes(8, "little")
            (folder / f"{level}{x}{y}_0").write_bytes(header + key + body + eof)
    return folder


# --- store


def test_store(root: Path, images: Path, store: StateStore) -> None:
    data = jpeg(40, 30)
    source = result_file(root, data)
    out = run_cache_store(root, source, out=root / "copy" / "x.jpg")
    path = images / "ebadatelna/d/123/sn0007.jpg"
    assert (out.path, out.width, out.height, out.stored, out.already_cached) == (path, 40, 30, True, False)
    assert path.read_bytes() == data == (root / "copy" / "x.jpg").read_bytes()
    assert not source.exists()
    state = store.read("ebadatelna.soapraha.cz")
    assert (state.downloaded, state.from_cache) == (1, 0)


def test_store_again_warns(root: Path) -> None:
    run_cache_store(root, result_file(root, jpeg(40, 30)))
    out = run_cache_store(root, result_file(root, jpeg(40, 30)))
    assert out.stored and out.already_cached
    assert "rodokmen cache find" in out.as_text()


@pytest.mark.parametrize("address", [OPAVA, AHMP, EBADATELNA])
def test_smaller_never_replaces_larger(root: Path, images: Path, store: StateStore, address: str) -> None:
    first = run_cache_store(root, result_file(root, jpeg(80, 60), address))
    source = result_file(root, jpeg(40, 30), address)
    out = run_cache_store(root, source, out=root / "x.jpg")
    assert (out.path, out.width, out.height, out.stored) == (first.path, 80, 60, False)
    assert size(first.path) == size(root / "x.jpg") == (80, 60)
    assert not source.exists()
    assert "nechávám ho" in out.as_text()
    keys = store.keys()
    assert [store.read(key).downloaded for key in keys] == [1]


@pytest.mark.parametrize("new", [(80, 10), (120, 59), (79, 200)])
def test_cached_stays_unless_new_covers_both_dimensions(root: Path, new: tuple[int, int]) -> None:
    path = run_cache_store(root, result_file(root, jpeg(80, 60), OPAVA)).path
    out = run_cache_store(root, result_file(root, jpeg(*new), OPAVA))
    assert (out.stored, out.width, out.height, size(path)) == (False, 80, 60, (80, 60))


def test_unreadable_cached_file_is_not_replaced(root: Path, images: Path) -> None:
    """Its size cannot be told, so it could be the larger one."""
    path = run_cache_store(root, result_file(root, jpeg(80, 60), OPAVA)).path
    source = result_file(root, jpeg(40, 30), OPAVA)
    deny(path)
    with pytest.raises(RodokmenError) as err:
        run_cache_store(root, source)
    path.chmod(0o600)
    assert err.value.code == "cache_unreadable" and source.exists()
    assert size(path) == (80, 60)


@pytest.mark.parametrize("link", [None, "symlink_to", "hardlink_to"])
def test_out_must_not_be_the_source(root: Path, images: Path, link: str | None) -> None:
    source = result_file(root, jpeg(40, 30))
    before = source.read_bytes()
    out = source
    if link:
        out = root / "x.jpg"
        getattr(out, link)(source)
    with pytest.raises(RodokmenError) as err:
        run_cache_store(root, source, out=out)
    assert err.value.code == "usage"
    assert source.read_bytes() == before and not images.exists()


@pytest.mark.parametrize("out", ["zdroje/x.jpg", "Vyrezy/sub/x.jpg", "pracovni/../zdroje/x.jpg", "x.png", "x"])
def test_out_is_checked_like_in_other_commands(root: Path, images: Path, tmp_path: Path, out: str) -> None:
    target = root / out
    (root / "pracovni").mkdir()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"evidence")
    source = result_file(root, jpeg(40, 30))
    folder = chrome(tmp_path / "chrome", 400, 300, 1)

    for command in (
        lambda: run_cache_store(root, source, out=target),
        lambda: run_cache_from_chrome(root, OPAVA, IMAGE_PATH, "800x600", out=target, folders=[folder]),
    ):
        with pytest.raises(RodokmenError) as err:
            command()
        assert err.value.code == "usage" and "--out" in err.value.message
    assert target.read_bytes() == b"evidence"
    assert source.exists() and not images.exists()


def test_repeated_after_failed_copy(root: Path) -> None:
    source = result_file(root, jpeg(40, 30))
    (root / "file").write_text("")
    with pytest.raises(RodokmenError):
        run_cache_store(root, source, out=root / "file" / "x.jpg")
    out = run_cache_store(root, source, out=root / "x.jpg")
    assert out.stored and "pozor" not in out.as_text() and "příště" not in out.as_text()


def test_larger_replaces_smaller_and_broken(root: Path, images: Path) -> None:
    path = run_cache_store(root, result_file(root, jpeg(40, 30), OPAVA)).path
    assert run_cache_store(root, result_file(root, jpeg(80, 60), OPAVA)).stored
    assert size(path) == (80, 60)
    path.write_bytes(jpeg(200, 200)[:-2])  # truncated: its header still says it is larger
    assert run_cache_store(root, result_file(root, jpeg(40, 30), OPAVA)).stored
    assert size(path) == (40, 30)


def test_json_stays_after_any_failure(root: Path, images: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = result_file(root, jpeg(40, 30)[:-2])
    with pytest.raises(RodokmenError, match="není celý"):
        run_cache_store(root, source)
    source = result_file(root, b"\xff\xd8\xff nonsense \xff\xd9")
    with pytest.raises(RodokmenError, match="není čitelný"):
        run_cache_store(root, source)
    assert not images.exists()

    source = result_file(root, jpeg(40, 30))
    (root / "file").write_text("")
    with pytest.raises(RodokmenError) as err:
        run_cache_store(root, source, out=root / "file" / "x.jpg")
    assert err.value.code == "image_write"
    monkeypatch.setenv("RODOKMEN_SNIMKY", str(root / "file"))
    with pytest.raises(RodokmenError, match="nejde zapisovat"):
        run_cache_store(root, source)
    assert source.exists()


# --- find


def test_find(root: Path, store: StateStore, cli: Callable[[list[str]], Result]) -> None:
    path = run_cache_store(root, result_file(root, jpeg(2000, 1000))).path
    r = cli(["cache", "find", EBADATELNA, "--overview"])
    data = json.loads(r.stdout)
    overview = root / "pracovni/archiv/ebadatelna-d-123-sn0007-prehled.jpg"
    assert r.exit_code == 0
    assert (data["found"], data["path"], data["width"], data["height"]) == (True, path.as_posix(), 2000, 1000)
    assert data["overview"] == overview.as_posix() and size(overview)[0] < 2000
    state = store.read("ebadatelna.soapraha.cz")
    assert (state.downloaded, state.from_cache) == (1, 1)


@pytest.mark.parametrize("address", [EBADATELNA, "https://example.org/x"])
def test_find_without_hit(root: Path, store: StateStore, cli: Callable[[list[str]], Result], address: str) -> None:
    r = cli(["cache", "find", address])
    assert r.exit_code == 1 and json.loads(r.stdout)["found"] is False
    assert store.keys() == []


def test_find_removes_truncated(root: Path) -> None:
    path = run_cache_store(root, result_file(root, jpeg(40, 30))).path
    path.write_bytes(path.read_bytes()[:-2])
    assert run_cache_find(root, EBADATELNA).status_code() == 1
    assert not path.exists()


def test_overview_outside_a_project(root: Path, tmp_path: Path, store: StateStore) -> None:
    """Nothing is stored, counted or deleted when it is not clear where the overview belongs."""
    source = result_file(root, jpeg(40, 30))
    with pytest.raises(RodokmenError) as err:
        run_cache_store(tmp_path, source, overview=True)
    assert err.value.code == "out_required" and source.exists() and store.keys() == []
    out = run_cache_store(tmp_path, source, out=tmp_path / "x.jpg", overview=True)
    assert out.overview == tmp_path / "x-prehled.jpg" and (tmp_path / "x-prehled.jpg").exists()
    assert run_cache_find(None, EBADATELNA).found


def test_broken_project_only_warns(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / "rodokmen.toml").write_text("nonsense", encoding="utf-8")
    assert run_cache_store(root, result_file(root, jpeg(40, 30))).stored
    assert run_cache_find(root, EBADATELNA).found
    assert "konfiguraci projektu nejde načíst" in capsys.readouterr().err


# --- from-chrome


@pytest.mark.parametrize(("address", "folder"), [(OPAVA, "zaopava"), (AHMP, "ahmp")])
def test_from_chrome(root: Path, images: Path, store: StateStore, tmp_path: Path, address: str, folder: str) -> None:
    cache = [chrome(tmp_path / "chrome", 400, 300, 1)]
    out = run_cache_from_chrome(root, address, IMAGE_PATH[1:], "800x600", out=root / "x.jpg", folders=cache)
    assert (out.path, out.width, out.height, out.stored) == (images / folder / f"{UUID}.jpg", 400, 300, True)
    assert size(out.path) == size(root / "x.jpg") == (400, 300)
    assert store.keys() == []  # like tools/cache.py: composing is not counted


def test_from_chrome_full_and_never_smaller(root: Path, tmp_path: Path) -> None:
    folder = chrome(tmp_path / "chrome", 400, 300, 1)
    chrome(folder, 800, 600, 2)
    assert run_cache_from_chrome(root, OPAVA, IMAGE_PATH, "800x600", folders=[folder]).width == 400
    larger = run_cache_from_chrome(root, OPAVA, IMAGE_PATH, "800×600", full=True, folders=[folder])
    assert (larger.width, larger.stored, larger.note) == (800, True, None)
    out = run_cache_from_chrome(root, OPAVA, IMAGE_PATH, "800x600", folders=[folder])
    assert (out.width, out.stored, size(out.path)) == (800, False, (800, 600))


def test_from_chrome_missing_tiles(root: Path, images: Path, tmp_path: Path) -> None:
    cache = [chrome(tmp_path / "chrome", 400, 300, 1, skip=(0, 1))]
    with pytest.raises(RodokmenError, match=r"chybí 1 dlaždic \(řádky 1–1 z 2\)") as err:
        run_cache_from_chrome(root, OPAVA, IMAGE_PATH, "800x600", folders=cache)
    assert err.value.code == "missing_tiles"
    assert "zoomAndPanToView(x, y, 0.5)" in (err.value.hint or "")
    assert not images.exists()


def test_from_chrome_with_wrong_dimensions_stores_nothing(root: Path, images: Path, tmp_path: Path) -> None:
    cache = [chrome(tmp_path / "chrome", 400, 300, 1)]
    with pytest.raises(RodokmenError, match="rozměry nesouhlasí s dlaždicemi"):
        run_cache_from_chrome(root, OPAVA, IMAGE_PATH, "800x500", folders=cache)
    assert not images.exists()


@pytest.mark.parametrize(
    ("address", "dimensions"),
    [
        (EBADATELNA, "800x600"),
        ("https://example.org", "800x600"),
        (OPAVA, "800"),
        (OPAVA, "0x5"),
        (OPAVA, "99999x99999"),
    ],
)
def test_from_chrome_usage(root: Path, tmp_path: Path, address: str, dimensions: str) -> None:
    with pytest.raises(RodokmenError) as err:
        run_cache_from_chrome(root, address, IMAGE_PATH, dimensions, folders=[tmp_path])
    assert err.value.code == "usage"


# --- wiring


def test_from_the_command_line(root: Path, cli: Callable[[list[str]], Result]) -> None:
    source = result_file(root, jpeg(40, 30))
    r = cli(["cache", "store", str(source), "--out", "a.jpg", "--overview"])
    assert r.exit_code == 0, r.stdout
    assert (root / "a.jpg").exists() and (root / "a-prehled.jpg").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the cache of a browser on Windows is not read yet")
def test_from_chrome_from_the_command_line(root: Path, cli: Callable[[list[str]], Result]) -> None:
    command = ["cache", "from-chrome", OPAVA, IMAGE_PATH, "800x600", "--full", "--out", "b.jpg"]
    r = cli(command)
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == "no_browser_cache"
    chrome(Path.home() / ".cache/chromium/Default/Cache/Cache_Data", 800, 600, 2)
    r = cli(command)
    assert r.exit_code == 0 and json.loads(r.stdout)["width"] == 800
    assert size(root / "b.jpg") == (800, 600)
