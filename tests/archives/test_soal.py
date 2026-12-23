import io
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image

from rodokmen.archives.base import Adapter, ArchiveContext, ImageRequest
from rodokmen.archives.soal import SoalAdapter
from rodokmen.errors import RodokmenError
from rodokmen.images.ops import OVERVIEW_PIXELS, Box
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher, Sent

FIXTURES = Path(__file__).parent / "fixtures" / "soal"
PROPERTIES = (FIXTURES / "ImageProperties.xml").read_text()
HOST = "https://images.soalitomerice.cz"
LEGACY = "a1/kniha-7/0001.jpg"
LEGACY_URL = f"{HOST}/ximage/matriky/zoomify/cz/archives/CZ-214000010/matriky/{LEGACY}"
NEW_URL = f"{HOST}/ximage/matriky/zoomify/cz/archives/CZ-214000010/NAD-999/dao/images/0001/ab-cd.jpg"

ADAPTER: Adapter = SoalAdapter()


def tile(side: int = 256) -> bytes:
    file = io.BytesIO()
    Image.new("RGB", (side, side), "red").save(file, "JPEG")
    return file.getvalue()


def is_tile(sent: Sent) -> bool:
    return "/TileGroup" in sent.url


def fetcher(properties: str = PROPERTIES, side: int = 256) -> FakeFetcher:
    fake = FakeFetcher()
    fake.on(lambda sent: sent.url.endswith("/ImageProperties.xml"), properties)
    fake.on(is_tile, tile(side))
    return fake


def context(fake: FakeFetcher) -> ArchiveContext:
    return ArchiveContext(fetcher=fake, rules=load_rules(None), root=None)


def request(tmp_path: Path, volume: str = NEW_URL, level: int = 0, **other: object) -> ImageRequest:
    return ImageRequest.model_validate(
        {"volume": volume, "frame": 0, "level": level, "out": tmp_path / "out.jpg", **other}
    )


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


def tiles_sent(fake: FakeFetcher) -> list[str]:
    return sorted(url.split("/TileGroup")[1] for url in fake.urls if "/TileGroup" in url)


def levels_sent(fake: FakeFetcher) -> set[str]:
    return {name.split("/")[1].split("-")[0] for name in tiles_sent(fake)}


@pytest.mark.parametrize(
    ("volume", "url"),
    [
        (NEW_URL, NEW_URL),
        (f"{NEW_URL}/ImageProperties.xml", NEW_URL),
        (LEGACY, LEGACY_URL),
        (f"/{LEGACY}/ImageProperties.xml", LEGACY_URL),
    ],
)
def test_both_path_shapes_compose_the_full_scan(tmp_path: Path, volume: str, url: str) -> None:
    fake = fetcher()
    result = ADAPTER.image(context(fake), request(tmp_path, volume))
    assert (result.width, result.height) == size_of(result.path) == (600, 400)
    assert fake.urls[0] == f"{url}/ImageProperties.xml"
    assert all(u.startswith(f"{url}/TileGroup0/2-") for u in fake.urls[1:])
    assert tiles_sent(fake) == [f"0/2-{x}-{y}.jpg" for x in range(3) for y in range(2)]
    assert all(sent.retries == 2 for sent in fake.sent)
    assert fake.sent[0].image is False  # a refusal here must stop the site in the brake
    assert result.link == url
    assert len(result.notes) == 1 and "ne stránka archivu" in result.notes[0]


@pytest.mark.parametrize(("level", "size", "tiles"), [(1, (300, 200), 2), (2, (150, 100), 1)])
def test_reduction_is_a_zoomify_level(tmp_path: Path, level: int, size: tuple[int, int], tiles: int) -> None:
    fake = fetcher()
    result = ADAPTER.image(context(fake), request(tmp_path, level=level))
    assert size_of(result.path) == size
    assert (result.width, result.height) == (600, 400)
    assert len(tiles_sent(fake)) == tiles


def test_level_beyond_the_smallest_one_is_reduced_on_disk(tmp_path: Path) -> None:
    fake = fetcher()
    result = ADAPTER.image(context(fake), request(tmp_path, level=3))
    assert size_of(result.path) == (75, 50)
    assert tiles_sent(fake) == ["0/0-0-0.jpg"]


@pytest.mark.parametrize(
    ("level", "x1", "size", "tiles"),
    [
        (0, 0.4, (240, 400), ["0/2-0-0.jpg", "0/2-0-1.jpg"]),
        (1, 0.5, (150, 200), ["0/1-0-0.jpg"]),
        (3, 0.5, (37, 50), ["0/0-0-0.jpg"]),  # below the smallest level: the rest is reduced on disk
    ],
)
def test_box_downloads_only_its_tiles_and_is_not_cut_twice(
    tmp_path: Path, level: int, x1: float, size: tuple[int, int], tiles: list[str]
) -> None:
    fake = fetcher()
    result = ADAPTER.image(context(fake), request(tmp_path, level=level, box=Box(x0=0, y0=0, x1=x1, y1=1)))
    assert size_of(result.path) == size
    assert (result.width, result.height) == (600, 400)
    assert tiles_sent(fake) == tiles


def test_box_is_cut_from_the_chosen_level(tmp_path: Path) -> None:
    result = ADAPTER.image(context(fetcher()), request(tmp_path, level=1, box=Box(x0=0, y0=0, x1=0.5, y1=1)))
    assert size_of(result.path) == (150, 200)


@pytest.mark.parametrize("level", [0, 1, 5])
def test_overview_takes_the_coarsest_sharp_level_whatever_level_says(tmp_path: Path, level: int) -> None:
    fake = fetcher('<IMAGE_PROPERTIES WIDTH="2600" HEIGHT="2000" TILESIZE="256" />')
    result = ADAPTER.image(context(fake), request(tmp_path, level=level, overview=True))
    width, height = size_of(result.path)
    assert OVERVIEW_PIXELS * 0.99 < width * height <= OVERVIEW_PIXELS
    assert levels_sent(fake) == {"3"}  # 1300 x 1000; 650 x 500 would be too small
    assert len(tiles_sent(fake)) == 6 * 4
    assert (result.width, result.height) == (2600, 2000)


def test_tile_group_counts_all_tiles_of_lower_levels(tmp_path: Path) -> None:
    fake = fetcher('<IMAGE_PROPERTIES WIDTH="1280" HEIGHT="1280" TILESIZE="64" />', side=64)
    ADAPTER.image(context(fake), request(tmp_path))
    below = 1 + 4 + 9 + 25 + 100  # levels of 40, 80, 160, 320 and 640 px
    first_of_group_1 = 256 - below
    urls = set(tiles_sent(fake))
    assert f"0/5-{(first_of_group_1 - 1) % 20}-{(first_of_group_1 - 1) // 20}.jpg" in urls
    assert f"1/5-{first_of_group_1 % 20}-{first_of_group_1 // 20}.jpg" in urls
    assert "2/5-19-19.jpg" in urls


@pytest.mark.parametrize(
    "volume",
    [
        "https://images.archives.cz/x/a.jpg",
        "https://digi.archives.cz/x/a.jpg",
        "https://evil.test/a.jpg",
        "https://images.soalitomerice.cz.evil.test/a.jpg",
        "https://user@images.soalitomerice.cz/a.jpg",
        "https://images.soalitomerice.cz:8443/a.jpg",
        "https://images.soalitomerice.cz\\@evil.test/a.jpg",
        "http://images.soalitomerice.cz/a.jpg",
        "ftp://images.soalitomerice.cz/a.jpg",
        "https://[::1/a.jpg",
        "https://images.soalitomerice.cz",
        "https://images.soalitomerice.cz/a.jpg?x=1",
        "https://images.soalitomerice.cz/a.jpg#x",
        "../a.jpg",
        "a/%2e%2e/b.jpg",
        "a\\..\\b.jpg",
        "a\nb.jpg",
        "",
    ],
)
@pytest.mark.parametrize("operation", ["image", "link"])
def test_only_addresses_of_the_archive(tmp_path: Path, volume: str, operation: str) -> None:
    fake = FakeFetcher()
    run: dict[str, Callable[[], object]] = {
        "image": lambda: ADAPTER.image(context(fake), request(tmp_path, volume)),
        "link": lambda: ADAPTER.link(context(fake), volume, 0),
    }
    with pytest.raises(RodokmenError) as err:
        run[operation]()
    assert err.value.code == "usage"
    assert "images.soalitomerice.cz" in err.value.message
    assert fake.sent == []


def test_relative_path_is_escaped() -> None:
    assert ADAPTER.link(context(FakeFetcher()), "kniha 1/á.jpg", 0).endswith("/matriky/kniha%201/%C3%A1.jpg")


def test_missing_scan_keeps_the_advice_and_is_not_repeated(tmp_path: Path) -> None:
    fake = FakeFetcher()
    fake.on(f"{NEW_URL}/ImageProperties.xml", 404)
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fake), request(tmp_path))
    assert err.value.code == "scan_not_found"
    assert err.value.message.startswith("Snímek nenalezen (HTTP 404):")
    assert "skonči a snímek ulož z prohlížeče" in err.value.message
    assert len(fake.sent) == 1


@pytest.mark.parametrize("code", ["network", "certificate"])
@pytest.mark.parametrize("where", ["/ImageProperties.xml", "/TileGroup"])
def test_network_errors_keep_their_code(tmp_path: Path, code: str, where: str) -> None:
    fake = FakeFetcher()
    fake.on(lambda sent: where in sent.url, RodokmenError(code, "výpadek"))
    fake.on(lambda sent: sent.url.endswith("/ImageProperties.xml"), PROPERTIES)
    fake.on(is_tile, tile())
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fake), request(tmp_path))
    assert err.value.code == code
    assert not (tmp_path / "out.jpg").exists()


@pytest.mark.parametrize(
    "reply",
    [
        500,
        302,
        "!",
        '<IMAGE_PROPERTIES WIDTH="600" HEIGHT="400" />',
        '<IMAGE_PROPERTIES WIDTH="600" HEIGHT="400" TILESIZE="0" />',
        '<IMAGE_PROPERTIES WIDTH="0" HEIGHT="400" TILESIZE="256" />',
        f'<IMAGE_PROPERTIES WIDTH="{"9" * 5000}" HEIGHT="400" TILESIZE="256" />',
        '<IMAGE_PROPERTIES WIDTH="999999" HEIGHT="999999" TILESIZE="256" />',
    ],
)
def test_unexpected_description_is_an_error(tmp_path: Path, reply: str | int) -> None:
    fake = FakeFetcher()
    fake.on(f"{NEW_URL}/ImageProperties.xml", reply)
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fake), request(tmp_path))
    nonsense_size = isinstance(reply, str) and 'WIDTH="999999"' in reply
    changed = "image_invalid" if nonsense_size else "unexpected_answer"
    assert err.value.code == ("archive_error" if isinstance(reply, int) else changed)
    assert len(fake.sent) == 1
    assert not (tmp_path / "out.jpg").exists()


@pytest.mark.parametrize("operation", ["search", "volume"])
def test_search_and_volume_are_not_supported(operation: str) -> None:
    ctx = context(FakeFetcher())
    with pytest.raises(RodokmenError) as err:
        ADAPTER.search(ctx, "Lhota", {}) if operation == "search" else ADAPTER.volume(ctx, "1")
    assert err.value.code == "not_supported"
