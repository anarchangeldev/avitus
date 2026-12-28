import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from rodokmen.archives.aron import AronAdapter
from rodokmen.archives.base import Adapter, ArchiveContext, ImageRequest
from rodokmen.errors import RodokmenError
from rodokmen.images.ops import Box
from rodokmen.model.enums import DateQuality, SourceKind
from rodokmen.net.http import Response
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher, Reply

FIXTURES = Path(__file__).parent / "fixtures" / "aron"
API = "https://aron.vychodoceskearchivy.cz/api/aron"
SEARCH = f"{API}/apu/listview?listType=SEARCH"
TILES = "https://imgx.vychodoceskearchivy.cz/tiles/aa/bb"

ARON: Adapter = AronAdapter()  # pyright checks the protocol here


def uid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


VOLUME, EMPTY = uid(2), uid(4)
SCAN_2 = f"{API}/referencedfiles/{uid(1002)}"
DZI_2 = f"{TILES}/{uid(3002)}/image.dzi"
LINK_2 = (
    f"https://aron.vychodoceskearchivy.cz/apu/{VOLUME}/dao/{VOLUME}/file/{uid(3002)}"  # of the tiles, not of the scan
)


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def jpeg(size: tuple[int, int] = (800, 600)) -> bytes:
    file = io.BytesIO()
    Image.new("RGB", size, (120, 120, 120)).save(file, "JPEG")
    return file.getvalue()


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


def context(fetcher: FakeFetcher, root: Path | None) -> ArchiveContext:
    return ArchiveContext(fetcher=fetcher, rules=load_rules(None), root=root)


def with_volume(scan: Reply | None = None) -> FakeFetcher:
    fetcher = FakeFetcher()
    fetcher.on(f"{API}/apu/{VOLUME}", fixture("volume.json"))
    if scan is not None:
        fetcher.on(SCAN_2, scan)
    return fetcher


def add_tiles(fetcher: FakeFetcher) -> None:
    fetcher.on(DZI_2, fixture("image.dzi"))
    base = f"{TILES}/{uid(3002)}/image_files/9"
    for name in ("0_0", "1_0", "0_1", "1_1"):
        fetcher.on(f"{base}/{name}.jpg", fixture(f"tile-{name}.jpg"))


# search


def search_fetcher() -> FakeFetcher:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, fixture("listview-1.json"), fixture("listview-2.json"))
    return fetcher


def test_search_asks_page_after_page_with_every_word() -> None:
    fetcher = search_fetcher()
    ARON.search(context(fetcher, None), "Mlýnky, Borkovec,", {})

    assert [(sent.method, sent.url, sent.retries) for sent in fetcher.sent] == [("POST", SEARCH, 2)] * 2
    filters = [
        {"field": "type", "operation": "EQ", "value": "ARCH_DESC"},
        {"operation": "FTXF", "field": "name", "value": "Sbírka matrik Východočeského kraje"},
        {"operation": "FTXF", "field": "description", "value": "Mlýnky"},
        {"operation": "FTXF", "field": "description", "value": "Borkovec"},
    ]
    assert [sent.json for sent in fetcher.sent] == [
        {"filters": filters, "sort": [], "offset": offset, "size": 100, "aggregations": []} for offset in (0, 2)
    ]


def test_search_sorts_by_parish_or_first_village() -> None:
    found = ARON.search(context(search_fetcher(), None), "Mlýnky", {})
    hits = found.hits
    assert (found.total, found.complete, found.notes) == (3, True, ())

    assert [hit.id for hit in hits] == [uid(2), uid(3), uid(1)]  # Borkovec, Mlýnky, Zelenice
    index = hits[1]
    assert index.title.endswith("sign.: 13 (poř.č. 103), 1700-1826")
    assert index.shelfmark == "13 (poř.č. 103)"
    assert index.years == "1700-1826"
    assert index.kinds == "římskokatolický index NAROZENÝCH, ODDANÝCH"
    assert index.places == "Mlýnky, Cihelna"
    assert index.note == "novodobý index"
    assert index.frames is None
    assert hits[0].years == "3.1831-1.1860"


def test_search_does_not_guess_from_an_unknown_description() -> None:
    fetcher = FakeFetcher()
    description = "sčítání lidu 1900, Mlýnky, Borkovec\ndva sešity"
    item = {"id": uid(7), "name": "Sbírka kronik: kniha 1", "description": description}
    fetcher.on(SEARCH, json.dumps({"count": 1, "items": [item]}))

    (hit,) = ARON.search(context(fetcher, None), "Mlýnky", {"fond": "Sbírka kronik"}).hits

    assert (hit.kinds, hit.places, hit.years, hit.shelfmark) == (None, None, None, None)
    assert hit.note == "sčítání lidu 1900, Mlýnky, Borkovec dva sešity"
    assert "Sbírka kronik" in json.dumps(fetcher.sent[0].json, ensure_ascii=False)


def page(count: int, *numbers: int) -> str:
    items = [{"id": uid(n), "name": f"kniha {n}", "description": None} for n in numbers]
    return json.dumps({"count": count, "items": items})


def test_search_cut_at_max_says_what_is_missing() -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, *(page(730, *range(first, first + 100)) for first in range(0, 500, 100)))

    found = ARON.search(context(fetcher, None), "Mlýnky", {})

    assert len(fetcher.sent) == 5
    assert (len(found.hits), found.total, found.complete) == (500, 730, False)
    (note,) = found.notes
    assert "chybí 230" in note and "--opt max=730" in note


def test_search_stops_at_the_max_asked_for() -> None:
    fetcher = search_fetcher()
    found = ARON.search(context(fetcher, None), "Mlýnky", {"max": "2"})
    assert len(fetcher.sent) == 1
    assert (found.total, found.complete) == (3, False)
    assert "chybí 1" in found.notes[0]


@pytest.mark.parametrize("second", [page(3), page(3, 2)], ids=["empty", "overlapping"])
def test_search_with_fewer_hits_than_announced_is_not_complete(second: str) -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(3, 1, 2), second)

    found = ARON.search(context(fetcher, None), "Mlýnky", {})

    assert [hit.id for hit in found.hits] == [uid(1), uid(2)]
    assert (found.total, found.complete) == (3, False)
    assert "jen 2" in found.notes[0]


def test_search_that_announces_hits_but_gives_none_fails() -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(3))
    with pytest.raises(RodokmenError) as error:
        ARON.search(context(fetcher, None), "Mlýnky", {})
    assert error.value.code == "unexpected_answer"


def test_search_without_hits_is_complete() -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(0))
    found = ARON.search(context(fetcher, None), "Mlýnky", {})
    assert (found.hits, found.total, found.complete, found.notes) == ((), 0, True, ())


@pytest.mark.parametrize("failure", [RodokmenError("network", "spadlo"), 500, "<html>"])
def test_search_keeps_the_hits_when_a_later_page_fails(failure: Reply) -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(3, 1, 2), failure)

    found = ARON.search(context(fetcher, None), "Mlýnky", {})

    assert (len(found.hits), found.total, found.complete) == (2, 3, False)
    assert "jen 2 z 3" in found.notes[0]


@pytest.mark.parametrize("failure", [RodokmenError("certificate", "x"), SystemExit(3)])
def test_search_does_not_swallow_a_certificate_or_a_stop(failure: BaseException) -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(3, 1, 2), failure)
    with pytest.raises(type(failure)):
        ARON.search(context(fetcher, None), "Mlýnky", {})


@pytest.mark.parametrize(("query", "options"), [(" , ", {}), ("Mlýnky", {"by": "x"}), ("Mlýnky", {"max": "0"})])
def test_search_rejects_wrong_use_without_asking(query: str, options: dict[str, str]) -> None:
    fetcher = FakeFetcher()
    with pytest.raises(RodokmenError) as error:
        ARON.search(context(fetcher, None), query, options)
    assert error.value.code == "usage"
    assert fetcher.sent == []


@pytest.mark.parametrize(
    ("reply", "code", "text"),
    [
        (500, "archive_error", "ARON vrátil chybu HTTP 500"),
        ("<html>", "unexpected_answer", "nečekanou odpověď"),
        ('{"items": 1}', "unexpected_answer", "nečekanou odpověď"),
        (RodokmenError("certificate", "x"), "certificate", "Kontrolu certifikátu nevypínej."),
        (RodokmenError("network", "spojení selhalo"), "network", "ARON neodpovídá (spojení selhalo) – zkus to"),
        (RodokmenError("browser_only", "jen v prohlížeči"), "browser_only", "jen v prohlížeči"),
    ],
)
def test_outages_have_their_messages(reply: Reply, code: str, text: str) -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, reply)
    with pytest.raises(RodokmenError) as error:
        ARON.search(context(fetcher, None), "Mlýnky", {})
    assert error.value.code == code
    assert text in error.value.message


# volume


def test_volume_is_described(tmp_path: Path) -> None:
    fetcher = with_volume()
    volume = ARON.volume(context(fetcher, tmp_path), VOLUME)

    assert [(sent.url, sent.retries) for sent in fetcher.sent] == [(f"{API}/apu/{VOLUME}", 2)]
    assert volume.id == VOLUME
    assert volume.frames == 3
    assert volume.note is None
    assert volume.url == f"https://aron.vychodoceskearchivy.cz/apu/{VOLUME}"
    assert volume.archive == "Státní oblastní archiv v Hradci Králové"
    assert volume.source_kind is SourceKind.PARISH_REGISTER
    assert volume.shelfmark == "12 (poř.č. 102)"
    assert volume.places == "Borkovec, Mlýnky"
    assert volume.covers is not None
    start, end = volume.covers.start, volume.covers.end
    assert start is not None and start.start is not None and end is not None and end.start is not None
    assert (start.original, start.start.year, start.start.month, start.start.day) == ("3.1831", 1831, 3, None)
    assert (end.original, end.start.year, end.start.month) == ("1860", 1860, None)
    assert start.quality is DateQuality.STATED


def test_volume_is_downloaded_once(tmp_path: Path) -> None:
    fetcher = with_volume()
    first = ARON.volume(context(fetcher, tmp_path), VOLUME)
    again = ARON.volume(context(fetcher, tmp_path), VOLUME)

    assert first == again
    assert len(fetcher.sent) == 1
    assert (tmp_path / ".rodokmen" / "archives" / "aron" / f"{VOLUME}.json").is_file()


def test_damaged_stored_volume_is_downloaded_again(tmp_path: Path) -> None:
    stored = tmp_path / ".rodokmen" / "archives" / "aron" / f"{VOLUME}.json"
    stored.parent.mkdir(parents=True)
    stored.write_text("<html>")
    fetcher = with_volume()

    assert ARON.volume(context(fetcher, tmp_path), VOLUME).frames == 3
    assert len(fetcher.sent) == 1


def test_volume_without_scans_says_so(tmp_path: Path) -> None:
    fetcher = FakeFetcher()
    fetcher.on(f"{API}/apu/{EMPTY}", fixture("volume-empty.json"))
    ctx = context(fetcher, tmp_path)

    volume = ARON.volume(ctx, EMPTY)
    assert volume.frames == 0
    assert volume.note is not None and "nemá v ARONu zveřejněné snímky (scans: 0)" in volume.note

    with pytest.raises(RodokmenError) as error:
        ARON.image(ctx, ImageRequest(volume=EMPTY, frame=1))
    assert (error.value.code, error.value.message) == ("no_scans", volume.note)
    assert len(fetcher.sent) == 2  # never stored: the archive may add the scans later
    assert not list(tmp_path.rglob("*.json"))


def test_stored_volume_without_scans_is_asked_again(tmp_path: Path) -> None:
    """Older versions stored it."""
    stored = tmp_path / ".rodokmen" / "archives" / "aron" / f"{VOLUME}.json"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(fixture("volume-empty.json"))
    fetcher = with_volume()
    ctx = context(fetcher, tmp_path)

    with pytest.raises(RodokmenError) as error:
        ARON.link(ctx, VOLUME, 2)
    assert error.value.code == "volume_unknown"
    assert (ARON.volume(ctx, VOLUME).frames, len(fetcher.sent)) == (3, 1)
    assert ARON.link(ctx, VOLUME, 2) == LINK_2


def in_two_parts() -> dict[str, Any]:
    """The second digital object numbers its files from 1 again; it has one scan only."""
    volume = json.loads(fixture("volume.json"))
    file = {"id": uid(5001), "order": 1, "type": "PUBLISHED"}
    volume["digitalObjects"].append({"id": uid(5000), "files": [file]})
    return volume


def test_parts_numbered_from_one_are_counted_and_told(tmp_path: Path) -> None:
    fetcher = answered(in_two_parts())
    fetcher.on(lambda sent: "/referencedfiles/" in sent.url, jpeg())
    ctx = context(fetcher, tmp_path)

    volume = ARON.volume(ctx, VOLUME)
    assert volume.frames == 4
    assert volume.note is not None and "1 z nich má stejné číslo" in volume.note

    first, second = (ARON.image(ctx, ImageRequest(volume=VOLUME, frame=frame)) for frame in (1, 2))
    assert fetcher.urls[1].endswith(uid(1001))
    assert len(first.notes) == 1 and "Snímek 1 je ve svazku 2×" in first.notes[0]
    assert second.notes == ()
    assert ARON.link(ctx, VOLUME, 2) == LINK_2
    with pytest.raises(RodokmenError) as error:
        ARON.link(ctx, VOLUME, 1)
    assert error.value.code == "ambiguous_frame"


def test_tiles_of_another_part_never_replace_a_missing_scan(tmp_path: Path) -> None:
    volume = in_two_parts()
    files = volume["digitalObjects"][0]["files"]
    volume["digitalObjects"][0]["files"] = [f for f in files if (f["order"], f["type"]) != (1, "TILE")]
    volume["digitalObjects"][1]["files"].append({**files[2], "id": uid(5003)})
    fetcher = answered(volume)
    fetcher.on(lambda sent: "/referencedfiles/" in sent.url, 404)

    with pytest.raises(RodokmenError) as error:
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=1))
    assert error.value.code == "archive_error"
    assert len(fetcher.sent) == 2


def test_missing_volume(tmp_path: Path) -> None:
    fetcher = FakeFetcher()
    fetcher.on(f"{API}/apu/{VOLUME}", 404)
    with pytest.raises(RodokmenError) as error:
        ARON.volume(context(fetcher, tmp_path), VOLUME)
    assert error.value.code == "not_found"
    assert f"Svazek {VOLUME} v ARONu není (HTTP 404)" in error.value.message
    assert not list(tmp_path.rglob("*.json"))


@pytest.mark.parametrize("bad", ["../x", "1234", f"{uid(1)}/..", "https://example.test/a", ""])
def test_volume_id_cannot_leave_the_portal(bad: str) -> None:
    fetcher = FakeFetcher()
    with pytest.raises(RodokmenError) as error:
        ARON.volume(context(fetcher, None), bad)
    assert error.value.code == "usage"
    assert fetcher.sent == []


# image


def test_image_is_the_whole_scan_in_one_request(tmp_path: Path) -> None:
    fetcher = with_volume(jpeg())
    result = ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))

    assert fetcher.urls == [f"{API}/apu/{VOLUME}", SCAN_2]
    assert (fetcher.sent[1].image, fetcher.sent[1].retries) == (True, 2)
    assert (result.width, result.height, result.link, result.from_cache) == (800, 600, LINK_2, False)
    assert result.path == tmp_path / "pracovni" / "archiv" / f"aron-{VOLUME}-2.jpg"
    assert size_of(result.path) == (400, 300)
    assert result.notes == ()


def test_scan_from_the_image_cache_is_handed_on(tmp_path: Path) -> None:
    cached = tmp_path / "cache.jpg"
    cached.write_bytes(jpeg())
    fetcher = with_volume(Response(status=200, url=SCAN_2, from_cache=True, cache_path=cached))

    result = ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2, level=0))

    assert (result.path, result.cache_path, result.from_cache) == (cached, cached, True)


def test_box_is_cut_from_the_scan(tmp_path: Path) -> None:
    request = ImageRequest(volume=VOLUME, frame=2, level=0, box=Box(x0=0, y0=0.5, x1=0.5, y1=1))
    result = ARON.image(context(with_volume(jpeg()), tmp_path), request)
    assert size_of(result.path) == (400, 300)


@pytest.mark.parametrize("body", [b"<html>chyba</html>", jpeg()[:200]])
def test_other_page_or_truncated_scan_is_an_error_without_tiles(tmp_path: Path, body: bytes) -> None:
    fetcher = with_volume(body)
    with pytest.raises(RodokmenError) as error:
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))
    assert error.value.code == "unexpected_answer"
    assert "místo snímku vrací jinou stránku" in error.value.message
    assert len(fetcher.sent) == 2


def test_missing_scan_is_composed_from_tiles(tmp_path: Path) -> None:
    fetcher = with_volume(404)
    add_tiles(fetcher)

    result = ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))

    assert fetcher.urls[:3] == [f"{API}/apu/{VOLUME}", SCAN_2, DZI_2]
    assert len(fetcher.urls) == 7
    assert all(sent.image and sent.retries == 2 for sent in fetcher.sent[3:])
    assert (result.width, result.height, result.link) == (800, 600, LINK_2)
    assert result.notes == ("Celý sken nejde stáhnout – složeno z dlaždic (pomalejší).",)
    with Image.open(result.path) as image:
        assert image.size == (400, 300)
        bottom_right = image.convert("RGB").crop((300, 280, 301, 281)).tobytes()
    assert bottom_right[0] > 150 and bottom_right[1] > 150 and bottom_right[2] < 100


def test_box_on_tiles_keeps_their_scale(tmp_path: Path) -> None:
    fetcher = with_volume(404)
    add_tiles(fetcher)
    request = ImageRequest(volume=VOLUME, frame=2, box=Box(x0=0, y0=0, x1=0.5, y1=1))

    result = ARON.image(context(fetcher, tmp_path), request)

    base = f"{TILES}/{uid(3002)}/image_files/9"
    assert sorted(fetcher.urls[3:]) == [f"{base}/0_0.jpg", f"{base}/0_1.jpg"]
    assert size_of(result.path) == (200, 300)
    assert (result.width, result.height, result.cache_path) == (800, 600, None)


@pytest.mark.parametrize("level", [0, 5])
def test_overview_from_tiles_takes_the_coarsest_sharp_level(tmp_path: Path, level: int) -> None:
    dzi = fixture("image.dzi").replace(b'"800"', b'"5200"').replace(b'"600"', b'"4000"').replace(b'"256"', b'"1300"')
    fetcher = with_volume(404)
    fetcher.on(DZI_2, dzi)
    fetcher.on(lambda sent: "image_files/" in sent.url, jpeg((1301, 1000)))

    result = ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2, level=level, overview=True))

    # 2^13 px is the deepest level; 1300 x 1000 is the last one bigger than an overview
    assert fetcher.urls[3:] == [f"{TILES}/{uid(3002)}/image_files/11/0_0.jpg"]
    assert (result.width, result.height) == (5200, 4000)


def test_level_beyond_the_pyramid_takes_the_smallest(tmp_path: Path) -> None:
    fetcher = with_volume(404)
    fetcher.on(DZI_2, fixture("image.dzi"))
    fetcher.on(f"{TILES}/{uid(3002)}/image_files/0/0_0.jpg", jpeg((1, 1)))

    result = ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2, level=10))

    assert (result.width, result.height) == (800, 600)


@pytest.mark.parametrize("status", [403, 429, 500])
def test_refused_scan_never_falls_back_to_tiles(tmp_path: Path, status: int) -> None:
    fetcher = with_volume(status)
    with pytest.raises(RodokmenError) as error:
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))
    assert error.value.code == "archive_error"
    assert f"HTTP {status}" in error.value.message
    assert len(fetcher.sent) == 2


def test_stop_of_the_brake_passes_through(tmp_path: Path) -> None:
    fetcher = with_volume(SystemExit(3))
    with pytest.raises(SystemExit):
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))
    assert len(fetcher.sent) == 2


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        ("<html", "unexpected_answer"),
        (RodokmenError("certificate", "x"), "certificate"),
        (RodokmenError("network", "x"), "network"),
    ],
)
def test_broken_tile_server_has_its_message(tmp_path: Path, reply: Reply, code: str) -> None:
    fetcher = with_volume(404)
    fetcher.on(DZI_2, reply)
    with pytest.raises(RodokmenError) as error:
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))
    assert error.value.code == code
    assert "ARON" in error.value.message


def test_tile_address_on_another_host_is_refused(tmp_path: Path) -> None:
    volume = json.loads(fixture("volume.json"))
    for file in volume["digitalObjects"][0]["files"]:
        if file["type"] == "TILE":
            file["referencedFile"] = "https://vychodoceskearchivy.cz.example.test/image.dzi"
    fetcher = FakeFetcher()
    fetcher.on(f"{API}/apu/{VOLUME}", json.dumps(volume))
    fetcher.on(SCAN_2, 404)

    with pytest.raises(RodokmenError) as error:
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))
    assert error.value.code == "unexpected_answer"
    assert len(fetcher.sent) == 2


def test_frame_outside_the_volume(tmp_path: Path) -> None:
    fetcher = with_volume()
    with pytest.raises(RodokmenError) as error:
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=9))
    assert error.value.code == "frame_out_of_range"
    assert "Snímek 9 ve svazku není – svazek má snímky 1–3" in error.value.message
    assert len(fetcher.sent) == 1


# link


def test_link_comes_from_the_stored_volume(tmp_path: Path) -> None:
    fetcher = with_volume()
    ctx = context(fetcher, tmp_path)
    ARON.volume(ctx, VOLUME)

    assert ARON.link(ctx, VOLUME, 2) == LINK_2
    assert len(fetcher.sent) == 1
    with pytest.raises(RodokmenError) as error:
        ARON.link(ctx, VOLUME, 9)
    assert error.value.code == "frame_out_of_range"


def test_link_never_asks_the_network(tmp_path: Path) -> None:
    fetcher = FakeFetcher()
    with pytest.raises(RodokmenError) as error:
        ARON.link(context(fetcher, tmp_path), VOLUME, 2)
    assert error.value.code == "volume_unknown"
    assert error.value.hint is not None and f"rodokmen archive volume aron {VOLUME}" in error.value.hint
    assert fetcher.sent == []


@pytest.mark.parametrize("code", ["network", "certificate"])
def test_outage_in_the_middle_of_tiles_has_its_message(tmp_path: Path, code: str) -> None:
    fetcher = with_volume(404)
    fetcher.on(f"{TILES}/{uid(3002)}/image_files/9/1_1.jpg", RodokmenError(code, "x"))
    add_tiles(fetcher)
    with pytest.raises(RodokmenError) as error:
        ARON.image(context(fetcher, tmp_path), ImageRequest(volume=VOLUME, frame=2))
    assert error.value.code == code
    assert "ARON" in error.value.message


def answered(volume: object) -> FakeFetcher:
    fetcher = FakeFetcher()
    fetcher.on(f"{API}/apu/{VOLUME}", json.dumps(volume))
    return fetcher


def test_volume_without_a_known_kind_keeps_the_description(tmp_path: Path) -> None:
    volume = json.loads(fixture("volume.json"))
    volume["description"] = "sčítání lidu 1900, Mlýnky, Borkovec"

    described = ARON.volume(context(answered(volume), tmp_path), VOLUME)

    assert described.note == "sčítání lidu 1900, Mlýnky, Borkovec"
    assert (described.kinds, described.places, described.source_kind) == (None, None, SourceKind.CENSUS)


@pytest.mark.parametrize("missing", ["digitalObjects", "files"])
def test_volume_without_its_scan_keys_is_not_stored(tmp_path: Path, missing: str) -> None:
    volume = json.loads(fixture("volume.json"))
    del (volume if missing == "digitalObjects" else volume["digitalObjects"][0])[missing]

    with pytest.raises(RodokmenError) as error:
        ARON.volume(context(answered(volume), tmp_path), VOLUME)

    assert error.value.code == "unexpected_answer"
    assert not list(tmp_path.rglob("*.json"))


def test_volume_with_tiles_only_has_scans(tmp_path: Path) -> None:
    volume = json.loads(fixture("volume.json"))
    files = volume["digitalObjects"][0]["files"]
    volume["digitalObjects"][0]["files"] = [file for file in files if file["type"] == "TILE"]
    fetcher = answered(volume)
    ctx = context(fetcher, tmp_path)

    described = ARON.volume(ctx, VOLUME)
    assert (described.frames, described.note) == (3, None)
    assert ARON.link(ctx, VOLUME, 2) == LINK_2

    add_tiles(fetcher)
    result = ARON.image(ctx, ImageRequest(volume=VOLUME, frame=2))
    assert result.link == LINK_2 and size_of(result.path) == (400, 300)


def test_volume_without_tiles_links_the_scan(tmp_path: Path) -> None:
    volume = json.loads(fixture("volume.json"))
    files = volume["digitalObjects"][0]["files"]
    volume["digitalObjects"][0]["files"] = [file for file in files if file["type"] == "PUBLISHED"]
    ctx = context(answered(volume), tmp_path)
    ARON.volume(ctx, VOLUME)
    assert ARON.link(ctx, VOLUME, 2) == LINK_2.replace(uid(3002), uid(1002))


@pytest.mark.parametrize("operation", ["search", "volume"])
def test_certificate_of_the_catalogue_does_not_blame_the_image_server(operation: str) -> None:
    fetcher = FakeFetcher()
    fetcher.on(lambda sent: True, RodokmenError("certificate", "x"))
    ctx = context(fetcher, None)

    with pytest.raises(RodokmenError) as error:
        ARON.search(ctx, "Mlýnky", {}) if operation == "search" else ARON.volume(ctx, VOLUME)

    assert error.value.code == "certificate"
    assert "neplatný certifikát" in error.value.message and "Kontrolu certifikátu nevypínej" in error.value.message
    assert "obrázkový server" not in error.value.message


def test_search_keeps_the_highest_count_announced() -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(300, *range(100)), page(0))

    found = ARON.search(context(fetcher, None), "Mlýnky", {})

    assert (len(found.hits), found.total, found.complete) == (100, 300, False)
    assert "jen 100" in found.notes[0]


def test_search_by_shelfmark_looks_into_the_name() -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(1, 1))
    ARON.search(context(fetcher, None), "2069", {"by": "sign"})

    sent = fetcher.sent[0]
    assert isinstance(sent.json, dict) and isinstance(sent.json["filters"], list)
    assert sent.json["filters"][-1] == {"operation": "FTXF", "field": "name", "value": "2069"}


def test_search_does_not_wait_long_for_a_silent_portal() -> None:
    fetcher = FakeFetcher()
    fetcher.on(SEARCH, page(1, 1))
    ARON.search(context(fetcher, None), "Mlýnky", {})
    assert (fetcher.sent[0].timeout_s or 90) <= 45
