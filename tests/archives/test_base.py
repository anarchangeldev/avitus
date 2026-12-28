import io
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops
from pydantic import ValidationError

from rodokmen.archives import ADAPTERS
from rodokmen.archives.base import (
    TILE_THREADS,
    Adapter,
    ArchiveContext,
    Descriptions,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    VolumeHit,
    check_options,
    deliver,
    events_in,
    fetch_tiles,
    not_supported,
    safe_name,
)
from rodokmen.errors import RodokmenError
from rodokmen.images.bookmap import frame_labels
from rodokmen.images.ops import OVERVIEW_PIXELS, Box
from rodokmen.model.enums import SourceKind
from rodokmen.net.http import Fetcher, Headers, Response
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher, Sent

SITE = "https://scans.test"
RED, GREEN, BLUE, YELLOW = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)


class SampleAdapter:
    name = "sample"
    site = "scans.test"

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        check_options(options, ("fond", "by"))
        not_supported(self, "search", "Najdi svazek v prohlížeči.")

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        return VolumeDescription(id=id, title="Kniha", url=f"{SITE}/{id}", source_kind=SourceKind.PARISH_REGISTER)

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        response = ctx.fetcher.get(f"{SITE}/{req.volume}/{req.frame}.jpg", image=True)
        return deliver(ctx, self, req, response.cache_path or response.body, link=self.link(ctx, req.volume, req.frame))

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        return f"{SITE}/{id}#{frame}"


SAMPLE: Adapter = SampleAdapter()  # pyright checks the protocol here


def context(root: Path | None = None, fetcher: Fetcher | None = None) -> ArchiveContext:
    return ArchiveContext(fetcher=fetcher or FakeFetcher(), rules=load_rules(None), root=root)


def encoded(size: tuple[int, int], colour: tuple[int, int, int] = RED, format: str = "JPEG") -> bytes:
    file = io.BytesIO()
    Image.new("RGB", size, colour).save(file, format)
    return file.getvalue()


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


@pytest.fixture
def scan(tmp_path: Path) -> Path:
    path = tmp_path / "cache" / "scan.jpg"
    path.parent.mkdir()
    path.write_bytes(encoded((800, 400)))
    return path


# --- interface -------------------------------------------------------------------------------------------------------


def test_registry_keys_are_adapter_names() -> None:
    assert all(key == adapter.name for key, adapter in ADAPTERS.items())


def test_not_supported_names_portal_and_operation() -> None:
    with pytest.raises(RodokmenError) as err:
        SAMPLE.search(context(), "Lhota", {"fond": "x"})

    assert err.value.code == "not_supported"
    assert "sample" in err.value.message and "hledání" in err.value.message
    assert err.value.hint == "Najdi svazek v prohlížeči."


def test_unknown_option_names_the_allowed_ones() -> None:
    with pytest.raises(RodokmenError) as err:
        SAMPLE.search(context(), "Lhota", {"fnd": "x"})

    assert err.value.code == "usage"
    assert "fnd" in err.value.message
    assert err.value.hint is not None and "by, fond" in err.value.hint


def test_unknown_option_when_none_are_allowed() -> None:
    with pytest.raises(RodokmenError) as err:
        check_options({"by": "x"}, ())

    assert err.value.hint is not None and "žádné" in err.value.hint


@pytest.mark.parametrize("wrong", [{"level": -1}, {"frame": -1}])
def test_image_request_rejects_negative_numbers(wrong: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        ImageRequest.model_validate({"volume": "a", "frame": 1} | wrong)


def test_search_result_is_complete_unless_said_otherwise() -> None:
    result = SearchResult(hits=(VolumeHit(id="v1", title="Kniha"),))

    assert (result.total, result.complete, result.notes) == (None, True, ())


def test_incomplete_search_has_to_say_what_is_missing() -> None:
    with pytest.raises(ValidationError, match="poznámk"):
        SearchResult(hits=(), total=300, complete=False)

    assert not SearchResult(hits=(), complete=False, notes=("Strana 2 se nenačetla.",)).complete


# --- file names and descriptions -------------------------------------------------------------------------------------


def test_safe_name_keeps_a_plain_name() -> None:
    assert safe_name("0a1b-22_x.json") == "0a1b-22_x.json"


def test_safe_names_do_not_collide() -> None:
    names = ["a/b.json", "a_b.json", "a?b.json", "a:b.json", "A_b.json", "č.json", "š.json", "x" * 300, "x" * 301]

    results = [safe_name(name) for name in names]

    assert len({result.lower() for result in results}) == len(names)  # macOS ignores case
    assert all(len(result) <= 150 and result.isascii() for result in results)
    assert results[0].endswith(".json")


@pytest.mark.parametrize("name", ["../../etc/x", "..", ".", "", ".hidden", "/abs", "a\0b", "a\n"])
def test_safe_name_never_leaves_the_folder(name: str) -> None:
    result = safe_name(name)

    assert result[0].isalnum() or result[0] == "_"
    assert not set("/\0\n") & set(result)


def test_descriptions_are_stored_per_adapter(tmp_path: Path) -> None:
    store = Descriptions(tmp_path, "sample")
    assert store.read("v1.json") is None

    store.write("v1.json", "žluť")
    store.write("a/b.bin", b"\x00\xff")

    folder = tmp_path / ".rodokmen" / "archives" / "sample"
    assert (folder / "v1.json").read_text(encoding="utf-8") == "žluť"
    assert store.read_text("v1.json") == "žluť"
    assert store.read("a/b.bin") == b"\x00\xff"
    assert Descriptions(tmp_path, "other").read("v1.json") is None
    assert len(list(folder.iterdir())) == 2  # no temporary files left


def test_descriptions_without_project_store_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    store = Descriptions(None, "sample")

    store.write("v1.json", "x")

    assert store.read_text("v1.json") is None
    assert list(tmp_path.iterdir()) == []


def test_descriptions_survive_an_unwritable_folder(tmp_path: Path) -> None:
    (tmp_path / ".rodokmen").write_text("a file, not a folder")
    store = Descriptions(tmp_path, "sample")

    store.write("v1.json", "x")  # the description is already downloaded, only its reuse is lost

    assert store.read("v1.json") is None


def test_undecodable_description_counts_as_missing(tmp_path: Path) -> None:
    store = Descriptions(tmp_path, "sample")
    store.write("v1.json", b"\xff\xfe\x00")

    assert store.read_text("v1.json") is None


# --- deliver ---------------------------------------------------------------------------------------------------------


def test_full_resolution_is_the_cache_file_itself(tmp_path: Path, scan: Path) -> None:
    project = tmp_path / "project"
    req = ImageRequest(volume="v1", frame=3, level=0)

    result = deliver(context(project), SAMPLE, req, scan, link="L", from_cache=True)

    whole = {"width": 800, "height": 400, "file_width": 800, "file_height": 400, "reduction": 1}
    assert (
        result.model_dump() == {"path": scan, "cache_path": scan, "from_cache": True, "link": "L", "notes": ()} | whole
    )
    assert not project.exists()


def test_full_resolution_into_out_copies_the_bytes(tmp_path: Path, scan: Path) -> None:
    out = tmp_path / "mine" / "a.jpg"

    result = deliver(context(), SAMPLE, ImageRequest(volume="v1", frame=3, level=0, out=out), scan)

    assert (result.path, result.cache_path) == (out, scan)
    assert out.read_bytes() == scan.read_bytes()


def test_default_level_is_half_in_the_default_place(tmp_path: Path, scan: Path) -> None:
    result = deliver(context(tmp_path), SAMPLE, ImageRequest(volume="v1", frame=3), scan)

    assert result.path == tmp_path / "pracovni" / "archiv" / "sample-v1-3.jpg"
    assert size_of(result.path) == (400, 200)
    assert (result.width, result.height) == (800, 400)  # always the whole scan


def test_default_name_of_a_url_volume_is_safe(tmp_path: Path, scan: Path) -> None:
    result = deliver(context(tmp_path), SAMPLE, ImageRequest(volume="https://x.test/../a?b=1", frame=3), scan)

    assert result.path.parent == tmp_path / "pracovni" / "archiv"
    assert result.path.suffix == ".jpg"


VOLUMES = {
    "aron": "00000000-0000-4000-8000-000000000002",
    "portafontium": "soap-xx/am-vzorov/k05",
    "soal": "https://images.soalitomerice.cz/ximage/matriky/zoomify/cz/archives/CZ-214000010/NAD-856/dao/images/0089/"
    "cc0249e3-fe22-449d-bf0f-50c3589b0d5e.jpg",
    "matricula": "https://img.data.matricula-online.eu/image/" + "aHR0cDovL2hvc3Q3" * 10 + "/?size=2",
    "prihlasky": "Vzorek,Jan,1850,1870",
    "anno": "ANNO_xyz19010203:Johann Vymyslil",
    "kramerius": "uuid:0a1b2c3d-0000-4000-8000-000000000001",
}


@pytest.mark.parametrize("portal", ADAPTERS)
def test_default_names_keep_the_frame_for_the_book_map(tmp_path: Path, scan: Path, portal: str) -> None:
    """However long the volume is, the name ends with the frame and the book map reads the same number."""
    wanted: list[dict[str, Any]] = [{}, {"overview": True}, {"box": Box(x0=0.1, y0=0, x1=0.9, y1=0.5)}]
    paths = [
        deliver(
            context(tmp_path), ADAPTERS[portal], ImageRequest(volume=VOLUMES[portal], frame=frame, **part), scan
        ).path
        for frame in (57, 58)
        for part in wanted
    ]

    assert [
        path.stem.endswith(f"-{57 + n // 3}{end}")
        for n, (path, end) in enumerate(zip(paths, ("", "-prehled", "-vyrez-100-0-900-500") * 2, strict=True))
    ] == [True] * 6
    assert len(set(paths)) == 6 and all(len(path.name) < 200 for path in paths)
    assert frame_labels(paths) == ["sn. 57"] * 3 + ["sn. 58"] * 3


def test_result_tells_how_much_the_file_is_reduced(tmp_path: Path, scan: Path) -> None:
    def measured(**wanted: Any) -> tuple[int, int, float]:
        result = deliver(context(tmp_path), SAMPLE, ImageRequest(volume="v", frame=1, **wanted), scan)
        assert size_of(result.path) == (result.file_width, result.file_height)
        return result.file_width, result.file_height, result.reduction

    half = Box(x0=0, y0=0, x1=0.5, y1=0.5)
    assert measured(level=0) == (800, 400, 1)
    assert measured(level=2) == (200, 100, 4)
    assert measured(level=0, box=half) == (400, 200, 1)
    assert measured(level=1, box=half) == (200, 100, 2)
    assert measured(overview=True) == (800, 400, 1)  # small enough as it is


def test_box_and_level_together(tmp_path: Path, scan: Path) -> None:
    box = Box(x0=0, y0=0, x1=0.5, y1=0.5)

    full = deliver(context(), SAMPLE, ImageRequest(volume="v", frame=1, level=0, box=box, out=tmp_path / "f.jpg"), scan)
    small = deliver(
        context(), SAMPLE, ImageRequest(volume="v", frame=1, level=2, box=box, out=tmp_path / "s.jpg"), scan
    )

    assert size_of(full.path) == (400, 200)
    assert size_of(small.path) == (100, 50)


def test_box_and_size_follow_the_exif_orientation(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6
    scan = tmp_path / "turned.jpg"
    Image.new("RGB", (800, 400)).save(scan, exif=exif.tobytes())
    box = Box(x0=0, y0=0, x1=1, y1=0.5)

    result = deliver(context(tmp_path), SAMPLE, ImageRequest(volume="v", frame=1, level=1, box=box), scan)

    assert (result.width, result.height) == (400, 800)
    assert size_of(result.path) == (200, 200)


def test_overview_fits_the_pixel_budget(tmp_path: Path) -> None:
    scan = tmp_path / "big.jpg"
    scan.write_bytes(encoded((3000, 2000)))

    result = deliver(context(tmp_path), SAMPLE, ImageRequest(volume="v", frame=1, overview=True), scan)

    width, height = size_of(result.path)
    assert OVERVIEW_PIXELS * 0.99 < width * height <= OVERVIEW_PIXELS
    assert (result.width, result.height) == (3000, 2000)


def test_overview_with_box_is_refused_before_any_request() -> None:
    with pytest.raises(ValidationError, match="výřez"):
        ImageRequest(volume="v", frame=1, overview=True, box=Box(x0=0, y0=0, x1=1, y1=0.5))


def test_bytes_are_written_even_in_full_resolution(tmp_path: Path) -> None:
    data = encoded((80, 40))

    result = deliver(context(tmp_path), SAMPLE, ImageRequest(volume="v", frame=1, level=0), data)

    assert result.path.read_bytes() == data
    assert result.cache_path is None


def test_scan_already_reduced_by_the_portal(tmp_path: Path) -> None:
    """Zoomify serves the reduced level itself: it must not be reduced twice."""
    req = ImageRequest(volume="v", frame=1, level=2)

    result = deliver(context(tmp_path), SAMPLE, req, encoded((200, 100)), scan_level=2, full_size=(800, 400))

    assert size_of(result.path) == (200, 100)
    assert (result.width, result.height) == (800, 400)


@pytest.mark.parametrize(
    ("scan_level", "full_size"),
    [(1, None), (2, (800, 400)), (-1, (800, 400))],
    ids=["size of the full scan unknown", "coarser than asked for", "negative"],
)
def test_wrong_scan_level_is_a_bug_of_the_adapter(
    tmp_path: Path, scan_level: int, full_size: tuple[int, int] | None
) -> None:
    req = ImageRequest(volume="v", frame=1, level=1)

    with pytest.raises(ValueError, match="scan_level"):
        deliver(context(tmp_path), SAMPLE, req, encoded((200, 100)), scan_level=scan_level, full_size=full_size)

    assert list(tmp_path.iterdir()) == []


def test_overview_may_come_from_a_coarser_level(tmp_path: Path) -> None:
    """An overview ignores `level`, so a portal may serve it from fewer tiles."""
    req = ImageRequest(volume="v", frame=1, overview=True)

    result = deliver(context(tmp_path), SAMPLE, req, encoded((200, 100)), scan_level=2, full_size=(800, 400))

    assert (result.width, result.height) == (800, 400)


@pytest.mark.parametrize("level", [0, 1])
def test_without_project_out_is_required(level: int) -> None:
    with pytest.raises(RodokmenError) as err:
        deliver(context(), SAMPLE, ImageRequest(volume="v", frame=1, level=level), encoded((80, 40)))

    assert err.value.code == "out_required"
    assert err.value.hint is not None and "--out" in err.value.hint


@pytest.mark.parametrize("cut", [b"<html>blocked</html>", encoded((80, 40))[:-20], b""])
@pytest.mark.parametrize("on_disk", [True, False])
def test_incomplete_scan_is_never_delivered(tmp_path: Path, cut: bytes, on_disk: bool) -> None:
    path = tmp_path / "cut.jpg"
    path.write_bytes(cut)
    out = tmp_path / "out.jpg"

    with pytest.raises(RodokmenError) as err:
        deliver(context(), SAMPLE, ImageRequest(volume="v", frame=7, out=out), path if on_disk else cut)

    assert err.value.code == "image_incomplete"
    assert "7" in err.value.message
    assert not out.exists()


@pytest.mark.parametrize("level", [0, 1])
def test_notes_of_the_card_come_with_the_image(tmp_path: Path, scan: Path, level: int) -> None:
    req = ImageRequest(volume="v", frame=1, level=level)

    result = deliver(context(tmp_path), SAMPLE, req, scan, notes=("karton 12, obraz 34",))

    assert result.notes == ("karton 12, obraz 34",)


@pytest.mark.parametrize(("level", "size"), [(1, (101, 51)), (2, (50, 25))])
def test_cropped_picture_is_not_cropped_again(tmp_path: Path, level: int, size: tuple[int, int]) -> None:
    req = ImageRequest(volume="v", frame=1, level=level, box=Box(x0=0, y0=0, x1=0.25, y1=0.25))
    data = encoded((101, 51))

    result = deliver(context(tmp_path), SAMPLE, req, data, scan_level=1, full_size=(808, 408), cropped=True)

    assert size_of(result.path) == size
    assert (result.width, result.height, result.cache_path) == (808, 408, None)
    assert result.path == tmp_path / "pracovni" / "archiv" / "sample-v-1-vyrez-0-0-250-250.jpg"
    assert (result.path.read_bytes() == data) == (level == 1)  # no second JPEG loss without need


@pytest.mark.parametrize("wrong", ["no box", "no full size", "cache file"])
def test_cropped_picture_never_passes_as_the_whole_scan(tmp_path: Path, scan: Path, wrong: str) -> None:
    box = None if wrong == "no box" else Box(x0=0, y0=0, x1=0.5, y1=0.5)
    full_size = None if wrong == "no full size" else (800, 400)
    picture = scan if wrong == "cache file" else encoded((400, 200))

    with pytest.raises(ValueError, match="cropped"):
        deliver(
            context(tmp_path / "project"),
            SAMPLE,
            ImageRequest(volume="v", frame=1, level=0, box=box),
            picture,
            full_size=full_size,
            cropped=True,
        )

    assert not (tmp_path / "project").exists()


@pytest.mark.parametrize(
    ("scan_size", "box", "cropped"),
    [
        ((400, 200), "0,0,0.5,0.5", True),  # the whole level, said to be cropped
        ((200, 100), "0,0,0.5,0.5", False),  # cropped already, would be cropped twice
        ((200, 100), None, False),  # cropped, although the whole scan was asked for
    ],
    ids=["whole as cropped", "cropped forgotten", "crop as whole"],
)
def test_scan_that_does_not_fit_the_request_is_refused(
    tmp_path: Path, scan_size: tuple[int, int], box: str | None, cropped: bool
) -> None:
    req = ImageRequest(volume="v", frame=1, level=1, box=Box.parse(box) if box else None)

    with pytest.raises(ValueError, match="does not fit"):
        deliver(context(tmp_path), SAMPLE, req, encoded(scan_size), scan_level=1, full_size=(800, 400), cropped=cropped)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("scan_size", [(200, 100), (201, 101)])
def test_portals_may_round_a_reduced_level_either_way(tmp_path: Path, scan_size: tuple[int, int]) -> None:
    req = ImageRequest(volume="v", frame=1, level=2)

    result = deliver(context(tmp_path), SAMPLE, req, encoded(scan_size), scan_level=2, full_size=(803, 403))

    assert size_of(result.path) == scan_size


def test_portal_that_chose_the_size_itself(tmp_path: Path) -> None:
    """IIIF serves any width: no level describes it, so it is neither checked nor reduced."""
    req = ImageRequest(volume="v", frame=1, level=3, box=Box.parse("0,0,0.5,0.5"))
    data = encoded((170, 85))

    result = deliver(context(tmp_path), SAMPLE, req, data, scan_level=None, full_size=(800, 400), cropped=True)

    assert result.path.read_bytes() == data
    assert (result.width, result.height) == (800, 400)
    with pytest.raises(ValueError, match="scan_level"):
        deliver(context(tmp_path), SAMPLE, ImageRequest(volume="v", frame=1), data, scan_level=None)


def test_tiles_of_a_box_are_delivered_at_a_reduced_level(tmp_path: Path) -> None:
    """Level 1 of an 821 x 581 scan fetched as tiles, level 2 asked for."""
    fake, _ = wave_tiles(411, 291, 100, 1)
    ctx = context(tmp_path, fake)
    req = ImageRequest(volume="v", frame=1, level=2, box=Box.parse("0.26,0.3,0.51,0.7"))

    data = fetch_tiles(ctx, tile_url, width=411, height=291, tile_size=100, overlap=1, box=req.box)
    result = deliver(ctx, SAMPLE, req, data, scan_level=1, full_size=(821, 581), cropped=True)

    assert pixels(data).size == (103, 116)
    assert size_of(result.path) == (52, 58)
    assert (result.width, result.height) == (821, 581)


def test_crop_and_overview_do_not_overwrite_the_whole_frame(tmp_path: Path, scan: Path) -> None:
    def name(**wanted: Any) -> str:
        return deliver(context(tmp_path), SAMPLE, ImageRequest(volume="v", frame=1, **wanted), scan).path.name

    assert name() == "sample-v-1.jpg"
    assert name(overview=True) == "sample-v-1-prehled.jpg"
    assert name(box=Box.parse("0.1,0.25,0.905,1")) == "sample-v-1-vyrez-100-250-905-1000.jpg"  # per mille


def test_adapter_end_to_end(tmp_path: Path) -> None:
    fake = FakeFetcher()
    fake.on(f"{SITE}/v1/2.jpg", encoded((80, 40)))

    result = SAMPLE.image(context(tmp_path, fake), ImageRequest(volume="v1", frame=2))

    assert result.link == f"{SITE}/v1#2"
    assert fake.sent == [Sent("GET", f"{SITE}/v1/2.jpg", image=True)]


# --- tiles -----------------------------------------------------------------------------------------------------------


def tile_url(column: int, row: int) -> str:
    return f"{SITE}/{column}_{row}.png"


def pixels(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def near(image: Image.Image, xy: tuple[int, int], colour: tuple[int, int, int]) -> bool:
    found = image.getpixel(xy)
    assert isinstance(found, tuple)
    return all(abs(a - b) < 12 for a, b in zip(found, colour, strict=True))


def test_zoomify_tiles_are_composed() -> None:
    fake = FakeFetcher()
    fake.on(tile_url(0, 0), encoded((256, 256), RED, "PNG"))
    fake.on(tile_url(1, 0), encoded((44, 256), GREEN, "PNG"))
    fake.on(tile_url(0, 1), encoded((256, 144), BLUE, "PNG"))
    fake.on(tile_url(1, 1), encoded((44, 144), YELLOW, "PNG"))

    image = pixels(fetch_tiles(context(fetcher=fake), tile_url, width=300, height=400, retries=2))

    assert image.size == (300, 400)
    assert near(image, (100, 100), RED) and near(image, (290, 100), GREEN)
    assert near(image, (100, 390), BLUE) and near(image, (290, 390), YELLOW)
    assert all(sent.image and sent.retries == 2 for sent in fake.sent)
    assert len(fake.sent) == 4


def test_dzi_overlap_is_cut_off() -> None:
    """Every tile carries `overlap` extra pixels on its inner edges; here they are yellow."""

    def tile(size: tuple[int, int], left: int, right: int, colour: tuple[int, int, int]) -> bytes:
        image = Image.new("RGB", size, YELLOW)
        image.paste(colour, (left, 0, size[0] - right, size[1]))
        file = io.BytesIO()
        image.save(file, "PNG")
        return file.getvalue()

    fake = FakeFetcher()
    fake.on(tile_url(0, 0), tile((108, 50), 0, 8, RED))
    fake.on(tile_url(1, 0), tile((116, 50), 8, 8, GREEN))
    fake.on(tile_url(2, 0), tile((38, 50), 8, 0, BLUE))

    image = pixels(fetch_tiles(context(fetcher=fake), tile_url, width=230, height=50, tile_size=100, overlap=8))

    assert image.size == (230, 50)
    for x, colour in ((80, RED), (120, GREEN), (180, GREEN), (215, BLUE)):
        assert near(image, (x, 25), colour)
    yellow = [x for x in range(230) if near(image, (x, 25), YELLOW)]
    assert yellow == []


def wave_tiles(width: int, height: int, tile_size: int, overlap: int) -> tuple[FakeFetcher, Image.Image]:
    """Tiles of grey waves: JPEG keeps them well, yet a shift by one pixel changes them by about 4 everywhere."""

    def wave(position: int) -> int:
        return 4 * abs(position % 60 - 30)

    whole = Image.frombytes("L", (width, height), bytes(wave(x) + wave(y) for y in range(height) for x in range(width)))
    fake = FakeFetcher()
    for row in range(-(-height // tile_size)):
        for column in range(-(-width // tile_size)):
            x, y = column * tile_size, row * tile_size
            corners = (
                max(0, x - overlap),
                max(0, y - overlap),
                min(width, x + tile_size + overlap),
                min(height, y + tile_size + overlap),
            )
            file = io.BytesIO()
            whole.crop(corners).save(file, "PNG")
            fake.on(tile_url(column, row), file.getvalue())
    return fake, whole.convert("RGB")


@pytest.mark.parametrize("overlap", [0, 3])
@pytest.mark.parametrize(
    ("box", "tiles"),
    [
        ("0.1,0.1,0.3,0.2", [(0, 0), (1, 0)]),
        ("0.26,0.3,0.51,0.7", [(1, 0), (2, 0), (1, 1), (2, 1), (1, 2), (2, 2)]),
        ("0.9,0.9,1,1", [(3, 2), (4, 2)]),  # reaches the last, short tiles
        ("0,0,0.2439,0.3448", [(0, 0)]),  # ends exactly at the edge of a tile
        ("0,0,1,1", [(column, row) for row in range(3) for column in range(5)]),
    ],
)
def test_box_downloads_only_the_covering_tiles(box: str, tiles: list[tuple[int, int]], overlap: int) -> None:
    fake, source = wave_tiles(410, 290, 100, overlap)
    ctx, area = context(fetcher=fake), Box.parse(box)
    whole = pixels(fetch_tiles(ctx, tile_url, width=410, height=290, tile_size=100, overlap=overlap))
    fake.sent.clear()

    part = pixels(fetch_tiles(ctx, tile_url, width=410, height=290, tile_size=100, overlap=overlap, box=area))

    assert sorted(fake.urls) == sorted(tile_url(*cell) for cell in tiles)
    region = area.region(410, 290)
    for picture in (whole, source):
        expected = picture.crop((region.x, region.y, region.x + region.width, region.y + region.height))
        assert part.size == expected.size
        difference = ImageChops.difference(part, expected).tobytes()
        assert sum(difference) / len(difference) < 1  # JPEG


def test_box_under_one_pixel_sends_nothing() -> None:
    fake = FakeFetcher()

    with pytest.raises(RodokmenError) as err:
        fetch_tiles(
            context(fetcher=fake), tile_url, width=300, height=100, box=Box(x0=0.5, y0=0.5, x1=0.5001, y1=0.5001)
        )

    assert err.value.code == "usage"
    assert fake.sent == []


def test_too_wide_picture_names_the_composed_area() -> None:
    """JPEG allows 65 535 px a side."""
    fake = FakeFetcher()
    fake.on(lambda sent: True, encoded((1000, 1), format="PNG"))

    with pytest.raises(RodokmenError) as err:
        fetch_tiles(
            context(fetcher=fake), tile_url, width=80_000, height=1, tile_size=1000, box=Box(x0=0.1, y0=0, x1=1, y1=1)
        )

    assert err.value.code == "image_write"
    assert "72000 × 1" in err.value.message


def test_box_with_a_short_last_tile() -> None:
    """The last tile lacks one pixel (rounding of the level): the box keeps the size of a crop of the whole level."""
    fake = FakeFetcher()
    fake.on(tile_url(1, 0), encoded((43, 100)))
    box = Box(x0=0.9, y0=0, x1=1, y1=1)

    part = pixels(fetch_tiles(context(fetcher=fake), tile_url, width=300, height=100, box=box))

    assert part.size == (30, 100)
    assert fake.urls == [tile_url(1, 0)]


@pytest.mark.parametrize("reply", [404, b"<html>", encoded((256, 256))[:-20], encoded((100, 256))])
def test_missing_tile_is_an_error_naming_it(reply: int | bytes) -> None:
    fake = FakeFetcher()
    fake.on(tile_url(1, 0), reply)
    fake.on(lambda sent: True, encoded((256, 256)))

    with pytest.raises(RodokmenError) as err:
        fetch_tiles(context(fetcher=fake), tile_url, width=600, height=256)

    assert err.value.code == "tile_missing"
    assert tile_url(1, 0) in err.value.message


def test_last_tile_may_be_one_pixel_short() -> None:
    """Portals round the size of a reduced level up or down."""
    fake = FakeFetcher()
    fake.on(tile_url(0, 0), encoded((256, 99)))
    fake.on(tile_url(1, 0), encoded((43, 99)))

    assert pixels(fetch_tiles(context(fetcher=fake), tile_url, width=300, height=100)).size == (300, 100)


@pytest.mark.parametrize(("width", "height"), [(0, 10), (100_000, 100_000)])
def test_nonsense_size_sends_nothing(width: int, height: int) -> None:
    fake = FakeFetcher()

    with pytest.raises(RodokmenError):
        fetch_tiles(context(fetcher=fake), tile_url, width=width, height=height)

    assert fake.sent == []


@pytest.mark.parametrize(("tile_size", "overlap"), [(0, 0), (-1, 0), (256, -1)])
def test_nonsense_tiles_send_nothing(tile_size: int, overlap: int) -> None:
    fake = FakeFetcher()

    with pytest.raises(RodokmenError) as err:
        fetch_tiles(context(fetcher=fake), tile_url, width=300, height=100, tile_size=tile_size, overlap=overlap)

    assert err.value.code == "image_invalid"
    assert fake.sent == []


class StoppedForTest(SystemExit):
    pass


class SlowFetcher(FakeFetcher):
    """Answers take a moment, errors come at once: the other threads cannot run far ahead of a stop."""

    def get(
        self,
        url: str,
        *,
        headers: Headers = (),
        image: bool | None = None,
        retries: int = 0,
        timeout_s: float | None = None,
    ) -> Response:
        response = super().get(url, headers=headers, image=image, retries=retries, timeout_s=timeout_s)
        time.sleep(0.01)
        return response


def test_stop_in_a_worker_ends_the_rest_and_reaches_the_caller() -> None:
    fake = SlowFetcher()
    fake.on(tile_url(5, 0), StoppedForTest(3))
    fake.on(lambda sent: True, encoded((256, 256)))

    with pytest.raises(StoppedForTest):
        fetch_tiles(context(fetcher=fake), tile_url, width=256 * 200, height=256)

    assert len(fake.sent) <= 5 + 2 * TILE_THREADS


class MissingThenStopped:
    """Tile 0 is missing while tile 1, already on its way, is stopped by the brake."""

    def __init__(self) -> None:
        self.both = threading.Barrier(2)
        self.requests = 0

    def get(
        self,
        url: str,
        *,
        headers: Headers = (),
        image: bool | None = None,
        retries: int = 0,
        timeout_s: float | None = None,
    ) -> Response:
        self.requests += 1
        self.both.wait(timeout=2)
        if url == tile_url(0, 0):
            return Response(status=404, url=url)
        raise StoppedForTest(3)

    def post_json(self, url: str, body: object, *, retries: int = 0, timeout_s: float | None = None) -> Response:
        raise AssertionError

    def post_form(self, url: str, fields: Mapping[str, str], *, headers: Headers = (), retries: int = 0) -> Response:
        raise AssertionError


def test_stop_wins_over_a_missing_tile() -> None:
    with pytest.raises(StoppedForTest):
        fetch_tiles(context(fetcher=MissingThenStopped()), tile_url, width=512, height=256)


@pytest.mark.parametrize("code", ["network", "certificate"])
def test_client_error_reaches_the_adapter_unchanged(code: str) -> None:
    """Not as `tile_missing`: the adapter may word an outage of its archive itself."""
    fake = FakeFetcher()
    fake.on(lambda sent: True, RodokmenError(code, "scans.test neodpovídá."))

    with pytest.raises(RodokmenError) as err:
        fetch_tiles(context(fetcher=fake), tile_url, width=300, height=100)

    assert err.value.code == code


# --- FakeFetcher -----------------------------------------------------------------------------------------------------


def test_fake_fetcher_answers_in_turn_and_records() -> None:
    fake = FakeFetcher()
    fake.on(lambda sent: sent.method == "POST", "first", RodokmenError("network", "x"), "last")

    assert fake.post_json(SITE, {"offset": 0}).text() == "first"
    with pytest.raises(RodokmenError):
        fake.post_json(SITE, {"offset": 1})
    assert [fake.post_json(SITE, None).text() for _ in range(2)] == ["last", "last"]
    assert fake.sent[1].json == {"offset": 1}
    with pytest.raises(AssertionError, match="unexpected request: GET"):
        fake.get(SITE)


@pytest.mark.parametrize(
    ("kinds", "events"),
    [
        ("římskokatolická matrika NAROZENÝCH, ODDANÝCH", ("birth", "marriage")),
        ("římskokatolický index ZEMŘELÝCH", ("death",)),
        ("(* N, oo O, + Z)", ("birth", "marriage", "death")),
        ("*i", ("birth",)),
        ("*oo+", ("birth", "marriage", "death")),
        ("Nová kniha", ()),
        (None, ()),
    ],
)
def test_events_in_the_words_of_a_portal(kinds: str | None, events: tuple[str, ...]) -> None:
    assert events_in(kinds) == events
