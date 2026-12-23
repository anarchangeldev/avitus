"""Browser-only portals: cache keys, snippet results, tiles from the Chromium cache, JS snippets."""

import base64
import json
import shutil
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from rodokmen.archives.browser import (
    browser_key,
    compose_from_browser,
    default_cache_folders,
    read_snippet_result,
    snippet,
    snippet_names,
    zoomify_levels,
)
from rodokmen.errors import RodokmenError

UUID = "01234567-89AB-cdef-0123-456789abcdef"
EBADATELNA = "https://ebadatelna.soapraha.cz/d/123/7"
IMAGE_PATH = "https://images.archives.cz/ximage/0001/book/0007.jpg"
COLORS = {(0, 0): (200, 30, 30), (1, 0): (30, 200, 30), (0, 1): (30, 30, 200), (1, 1): (200, 200, 30)}
HEADER = (0xFCFB6D1BA7725C30).to_bytes(8, "little")
EOF = (0xF4FA6F45970D41D8).to_bytes(8, "little")


def jpeg(size: tuple[int, int], color: tuple[int, int, int] = (120, 120, 120)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG", quality=95)
    return out.getvalue()


# --- keys


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("https://ebadatelna.soapraha.cz/d/123/7", ("ebadatelna/d/123/sn0007.jpg", "ebadatelna.soapraha.cz")),
        ("https://ebadatelna.soapraha.cz/a/45/1234?x=1", ("ebadatelna/a/45/sn1234.jpg", "ebadatelna.soapraha.cz")),
        (
            "https://www.familysearch.org/ark:/61903/3:1:ABCD-1234-XY9?i=3",
            ("familysearch/3_1_ABCD-1234-XY9.jpg", "www.familysearch.org"),
        ),
        (
            "https://www.familysearch.org/service/records/storage/deepzoomcloud/dz/v1/3:1:ABCD-1234-XY9/$dist",
            ("familysearch/3_1_ABCD-1234-XY9.jpg", "www.familysearch.org"),
        ),
        (
            f"https://digi.archives.cz/da/showZoomifySeparate?imageNumberSeparate=7&myEntityUuid=e&myImageUuid={UUID}",
            ("zaopava/0123456789abcdef0123456789abcdef.jpg", "images.archives.cz"),
        ),
        (
            f"https://digi.ahmp.cz/pragapublica/showZoomifySeparate?imageNumberSeparate=7&myImageUuid={UUID}",
            ("ahmp/0123456789abcdef0123456789abcdef.jpg", "digi-images.ahmp.cz"),
        ),
    ],
)
def test_browser_key(address: str, expected: tuple[str, str]) -> None:
    assert browser_key(address) == expected


@pytest.mark.parametrize("address", ["", "https://example.org/d/1/2", "https://digi.archives.cz/da/permalink?xid=1"])
def test_browser_key_of_other_address(address: str) -> None:
    assert browser_key(address) is None


# --- snippet results


def result_file(folder: Path, changes: dict[str, object] | None = None, *, as_string: bool = False) -> Path:
    data = "data:image/jpeg;base64," + base64.b64encode(jpeg((40, 30))).decode()
    text = json.dumps({"w": 40, "h": 30, "adresa": EBADATELNA, "data": data} | (changes or {}))
    path = folder / "result.json"
    path.write_text(json.dumps(text) if as_string else text, encoding="utf-8")
    return path


@pytest.mark.parametrize("as_string", [False, True])
def test_read_result(tmp_path: Path, as_string: bool) -> None:
    path = result_file(tmp_path, as_string=as_string)
    image = read_snippet_result(path)
    assert (image.key, image.site) == ("ebadatelna/d/123/sn0007.jpg", "ebadatelna.soapraha.cz")
    assert (image.address, image.width, image.height) == (EBADATELNA, 40, 30)
    assert image.data == jpeg((40, 30))
    assert path.exists()  # deleting it is up to the caller, after a successful store


def data_url(data: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(data).decode()


@pytest.mark.parametrize(
    ("changes", "code", "message"),
    [
        ({"chybi": ["3-1-0"]}, "missing_tiles", "chybějící dlaždice: ['3-1-0'] – prohlížeč je nenačetl"),
        ({"chybi": ["3-1-0"], "data": ""}, "missing_tiles", "chybějící dlaždice"),
        ({"adresa": "https://example.org/x"}, "not_snippet_result", "soubor není výsledek úryvku"),
        ({"data": "data:text/html;base64,QUJD"}, "not_snippet_result", "soubor není výsledek úryvku"),
        ({"data": None}, "not_snippet_result", "soubor není výsledek úryvku"),
        ({"data": data_url(jpeg((40, 30))[:-2])}, "incomplete_image", "snímek z prohlížeče není celý"),
        ({"data": data_url(b"<html>zablokovano</html>")}, "incomplete_image", "snímek z prohlížeče není celý"),
        ({"data": "data:image/jpeg;base64,/9j/4"}, "incomplete_image", "snímek z prohlížeče není celý"),
        ({"data": "data:image/jpeg;base64,žž"}, "incomplete_image", "snímek z prohlížeče není celý"),
        ({"data": data_url(jpeg((40, 30))).replace("/", "/!", 9)}, "incomplete_image", "snímek z prohlížeče není celý"),
        ({"data": "data:image/jpeg"}, "incomplete_image", "snímek z prohlížeče není celý"),
    ],
)
def test_bad_result(tmp_path: Path, changes: dict[str, object], code: str, message: str) -> None:
    with pytest.raises(RodokmenError) as err:
        read_snippet_result(result_file(tmp_path, changes))
    assert err.value.code == code
    assert message in err.value.message
    assert err.value.hint


def test_line_breaks_in_base64_are_fine(tmp_path: Path) -> None:
    head, _, text = data_url(jpeg((40, 30))).partition(",")
    broken = "\r\n".join(text[i : i + 76] for i in range(0, len(text), 76))
    assert read_snippet_result(result_file(tmp_path, {"data": f"{head},{broken}"})).data == jpeg((40, 30))


def test_empty_missing_list_is_fine(tmp_path: Path) -> None:
    assert read_snippet_result(result_file(tmp_path, {"chybi": []})).width == 40


def test_text_instead_of_result(tmp_path: Path) -> None:
    """The snippets return a plain sentence when the page is not ready; Playwright saves it as a JSON string."""
    path = tmp_path / "result.json"
    path.write_text(json.dumps("snímek se ještě načítá – zkus to za chvíli"), encoding="utf-8")
    with pytest.raises(RodokmenError, match="snímek se ještě načítá") as err:
        read_snippet_result(path)
    assert err.value.code == "not_snippet_result"


@pytest.mark.parametrize("content", [b"{", b"\xff\xfe", b"[1]", b"7"])
def test_unreadable_result(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "result.json"
    path.write_bytes(content)
    with pytest.raises(RodokmenError) as err:
        read_snippet_result(path)
    assert err.value.code == "not_snippet_result"


def test_result_file_missing(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as err:
        read_snippet_result(tmp_path / "nothing.json")
    assert err.value.code == "file_unreadable"


# --- tiles from the Chromium cache


def cache_entry(folder: Path, name: str, key: str, body: bytes, *, header: bytes = HEADER) -> None:
    """One file of the "simple" format: header, key, body (stream 1), EOF record, then the HTTP headers (stream 0)."""
    folder.mkdir(parents=True, exist_ok=True)
    raw = key.encode()
    start = header + (5).to_bytes(4, "little") + len(raw).to_bytes(4, "little") + bytes(8)
    (folder / f"{name}_0").write_bytes(start + raw + body + EOF + bytes(16) + b"HTTP/1.1 200" + EOF + bytes(16))


def tile_key(level: int, x: int, y: int, image: str = IMAGE_PATH) -> str:
    return f"1/0/_dk_https://archives.cz https://archives.cz {image}/TileGroup0/{level}-{x}-{y}.jpg"


def fill(folder: Path, level: int, width: int, height: int, *, skip: tuple[int, int] | None = None) -> None:
    for (x, y), color in COLORS.items():
        if (x, y) != skip:
            size = (min(256, width - x * 256), min(256, height - y * 256))
            cache_entry(folder, f"{level}{x}{y}", tile_key(level, x, y), jpeg(size, color))


def assert_quadrants(data: bytes | None, size: tuple[int, int]) -> None:
    assert data is not None
    with Image.open(BytesIO(data)) as image:
        assert (image.format, image.size) == ("JPEG", size)
        for (x, y), color in COLORS.items():
            pixel = image.getpixel((x * 256 + 20, y * 256 + 20))
            assert isinstance(pixel, tuple)
            assert all(abs(a - b) < 8 for a, b in zip(pixel, color, strict=True))


def test_levels() -> None:
    assert zoomify_levels(801, 600) == ((201, 150), (401, 300), (801, 600))
    assert zoomify_levels(256, 256) == ((256, 256),)


def test_compose_half_resolution(tmp_path: Path) -> None:
    fill(tmp_path, 1, 400, 300)
    image = compose_from_browser(IMAGE_PATH, 800, 600, folders=[tmp_path])
    assert (image.width, image.height, image.missing) == (400, 300, ())
    assert_quadrants(image.data, (400, 300))


def test_compose_full_resolution_across_browsers(tmp_path: Path) -> None:
    fill(tmp_path / "a", 1, 400, 300, skip=(1, 1))
    cache_entry(tmp_path / "b", "last", tile_key(1, 1, 1), jpeg((144, 44), COLORS[1, 1]))
    image = compose_from_browser(
        "/ximage/0001/book/0007.jpg", 400, 300, full=True, folders=[tmp_path / "a", tmp_path / "b"]
    )
    assert_quadrants(image.data, (400, 300))


def test_missing_tiles_are_data(tmp_path: Path) -> None:
    fill(tmp_path, 1, 400, 300, skip=(1, 0))
    image = compose_from_browser(IMAGE_PATH, 800, 600, folders=[tmp_path])
    assert (image.data, image.missing) == (None, ((1, 0),))
    assert (image.width, image.height) == (400, 300)


def test_unusable_entries_count_as_missing(tmp_path: Path) -> None:
    fill(tmp_path, 1, 400, 300, skip=(0, 0))
    whole = jpeg((256, 256))
    cache_entry(tmp_path, "truncated", tile_key(1, 0, 0), whole[:-2])
    cache_entry(tmp_path, "corrupt", tile_key(1, 0, 0), whole[:40] + b"\xff\xd9")
    cache_entry(tmp_path, "page", tile_key(1, 0, 0), b"<html>zablokovano</html>")
    cache_entry(tmp_path, "header", tile_key(1, 0, 0), whole, header=bytes(8))
    cache_entry(tmp_path, "other", tile_key(1, 0, 0, IMAGE_PATH.replace("0007", "10007")), whole)
    (tmp_path / "short_0").write_bytes(HEADER)
    assert compose_from_browser(IMAGE_PATH, 800, 600, folders=[tmp_path]).missing == ((0, 0),)


def test_tile_with_absurd_size_counts_as_missing(tmp_path: Path) -> None:
    """A damaged header claiming 65535 x 65535 pixels makes Pillow raise DecompressionBombError."""
    fill(tmp_path, 1, 400, 300, skip=(0, 0))
    tile = jpeg((256, 256))
    size = tile.index(b"\xff\xc0") + 5  # height and width in the SOF0 segment
    damaged = tile[:size] + b"\xff" * 4 + tile[size + 4 :]
    with pytest.raises(Image.DecompressionBombError):
        Image.open(BytesIO(damaged))
    cache_entry(tmp_path, "damaged", tile_key(1, 0, 0), damaged)
    assert compose_from_browser(IMAGE_PATH, 800, 600, folders=[tmp_path]).missing == ((0, 0),)


@pytest.mark.parametrize(
    ("width", "height"),
    [(700, 600), (800, 550), (500, 600), (800, 500), (500, 500), (900, 600), (800, 604), (400, 300)],
    ids=["narrow", "low", "column-less", "row-less", "full-too-small", "wide", "tall", "lower-level"],
)
def test_wrong_dimensions(tmp_path: Path, width: int, height: int) -> None:
    fill(tmp_path, 1, 400, 300)
    if (width, height) == (400, 300):  # a tile above the top level of these dimensions
        cache_entry(tmp_path, "top", tile_key(2, 0, 0), jpeg((256, 256)))
    with pytest.raises(RodokmenError, match="rozměry nesouhlasí s dlaždicemi") as err:
        compose_from_browser(IMAGE_PATH, width, height, full=width <= 500 and height <= 500, folders=[tmp_path])
    assert err.value.code == "size_mismatch"


@pytest.mark.parametrize(
    ("position", "size"), [((0, 0), (255, 256)), ((0, 0), (200, 256)), ((1, 0), (144, 255)), ((1, 1), (142, 44))]
)
def test_tile_of_wrong_size(tmp_path: Path, position: tuple[int, int], size: tuple[int, int]) -> None:
    fill(tmp_path, 1, 400, 300, skip=position)
    cache_entry(tmp_path, "wrong", tile_key(1, *position), jpeg(size))
    with pytest.raises(RodokmenError, match="rozměry nesouhlasí s dlaždicemi"):
        compose_from_browser(IMAGE_PATH, 800, 600, folders=[tmp_path])


def test_edge_tiles_may_differ_by_rounding(tmp_path: Path) -> None:
    fill(tmp_path, 1, 399, 299)
    image = compose_from_browser(IMAGE_PATH, 799, 599, folders=[tmp_path])
    assert (image.width, image.height, image.missing) == (400, 300, ())


def test_small_image_has_no_half_level(tmp_path: Path) -> None:
    cache_entry(tmp_path, "only", tile_key(0, 0, 0), jpeg((200, 100)))
    image = compose_from_browser(IMAGE_PATH, 200, 100, folders=[tmp_path])
    assert (image.width, image.height, image.missing) == (200, 100, ())


@pytest.mark.parametrize(
    ("path", "width"),
    [
        ("", 800),
        ("https://images.archives.cz/", 800),
        ("0007.jpg", 800),
        ("/book/0007.jpg", 800),
        ("/ximage/0001/book", 800),
        (IMAGE_PATH, 0),
    ],
)
def test_compose_rejects_bad_input(tmp_path: Path, path: str, width: int) -> None:
    with pytest.raises(RodokmenError) as err:
        compose_from_browser(path, width, 600, folders=[tmp_path])
    assert err.value.code == "usage"


@pytest.mark.parametrize("path", ["ximage/0001/book/0007.jpg", "/ximage/0001/book/0007.jpg/"])
def test_compose_accepts_path_without_leading_slash(tmp_path: Path, path: str) -> None:
    fill(tmp_path, 1, 400, 300)
    assert_quadrants(compose_from_browser(path, 800, 600, folders=[tmp_path]).data, (400, 300))


def test_compose_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fill(tmp_path, 1, 400, 300)
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(RodokmenError, match="Windows") as err:
        compose_from_browser(IMAGE_PATH, 800, 600, folders=[tmp_path])
    assert err.value.code == "unsupported_browser_cache"


def test_compose_unknown_cache_format(tmp_path: Path) -> None:
    blockfile, changed, empty = tmp_path / "blockfile", tmp_path / "changed", tmp_path / "empty"
    for folder in (blockfile, empty):
        folder.mkdir()
    (blockfile / "data_0").write_bytes(bytes(100))
    (blockfile / "data_1").write_bytes(bytes(100))
    cache_entry(changed, "a", tile_key(1, 0, 0), jpeg((256, 256)), header=bytes(8))
    with pytest.raises(RodokmenError, match="formát mezipaměti") as err:
        compose_from_browser(IMAGE_PATH, 800, 600, folders=[blockfile, changed])
    assert err.value.code == "unsupported_browser_cache"
    # an empty cache is not an unknown one: its tiles are only missing
    assert len(compose_from_browser(IMAGE_PATH, 800, 600, folders=[blockfile, empty]).missing) == 4


def test_no_browser_cache(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError, match="nenašel jsem mezipaměť Chromu") as err:
        compose_from_browser(IMAGE_PATH, 800, 600, folders=[])
    assert err.value.code == "no_browser_cache"


def test_default_cache_folders(tmp_path: Path) -> None:
    wanted = [
        tmp_path / "Library/Caches/Google/Chrome/Default/Cache/Cache_Data",
        tmp_path / "Library/Caches/Google/Chrome/Profile 1/Cache/Cache_Data",
        tmp_path / "Library/Caches/Microsoft Edge/Default/Cache/Cache_Data",
        tmp_path / ".cache/BraveSoftware/Brave-Browser/Default/Cache/Cache_Data",
    ]
    for folder in [*wanted, tmp_path / "Library/Caches/Firefox/Default/Cache/Cache_Data"]:
        folder.mkdir(parents=True)
    assert default_cache_folders(tmp_path) == tuple(wanted)


# --- snippets


def test_snippet_names() -> None:
    assert snippet_names() == (
        "ebadatelna-save",
        "familysearch-save",
        "mza-zoom",
        "soal-addresses",
        "trebon-zoom",
        "zaopava-views",
    )


def test_unknown_snippet() -> None:
    with pytest.raises(RodokmenError) as err:
        snippet("../browser")
    assert err.value.code == "unknown_snippet"
    assert "trebon-zoom" in (err.value.hint or "")


@pytest.mark.parametrize("name", snippet_names())
def test_snippet_has_no_old_commands(name: str) -> None:
    text = snippet(name)
    assert text.strip()
    assert "tools/" not in text and ".py" not in text


@pytest.mark.parametrize(
    ("name", "pause"),
    [("soal-addresses", 3000), ("zaopava-views", 2500), ("trebon-zoom", 6000), ("mza-zoom", 5000)],
)
def test_snippet_keeps_its_pause(name: str, pause: int) -> None:
    assert f", {pause})" in snippet(name)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_snippets_are_valid_javascript(tmp_path: Path) -> None:
    for name in snippet_names():
        path = tmp_path / f"{name}.mjs"  # a module: `zaopava-views` awaits at the top level
        path.write_text(snippet(name), encoding="utf-8")
        done = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, check=False)
        assert done.returncode == 0, f"{name}: {done.stderr}"
