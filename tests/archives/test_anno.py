import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from rodokmen.archives.anno import AnnoAdapter
from rodokmen.archives.base import Adapter, ArchiveContext, ImageRequest
from rodokmen.errors import RodokmenError
from rodokmen.images.ops import OVERVIEW_PIXELS, Box
from rodokmen.net.http import Response
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher, Reply, Sent

ADAPTER: Adapter = AnnoAdapter()
FIXTURES = Path(__file__).parent / "fixtures" / "anno"
COMPLEX = (FIXTURES / "complex.json").read_text(encoding="utf-8")
WHOLE = COMPLEX.replace('"lastHit": 10', '"lastHit": 12')  # the last page of the hits
SNIPPET = (FIXTURES / "snippet.json").read_text(encoding="utf-8")
DOC = "ANNO_xyz19010203"


def to(path: str) -> Callable[[Sent], bool]:
    return lambda sent: urlsplit(sent.url).path.endswith(path)


def params(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def context(fetcher: FakeFetcher, root: Path | None = None) -> ArchiveContext:
    return ArchiveContext(fetcher=fetcher, rules=load_rules(None), root=root)


def jpeg(size: tuple[int, int] = (1200, 1500)) -> bytes:
    file = io.BytesIO()
    Image.new("RGB", size, "white").save(file, "JPEG")
    return file.getvalue()


def outage(code: str = "network") -> RodokmenError:
    return RodokmenError(code, "Spojení selhalo.")


def error_of(call: Callable[[], object]) -> RodokmenError:
    with pytest.raises(RodokmenError) as caught:
        call()
    return caught.value


def test_search_asks_once_and_maps_documents() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX)

    hits = ADAPTER.search(context(fetcher), '"Johann Vymyslil"', {"from": "1900", "to": "1910"})

    assert [urlsplit(url).netloc for url in fetcher.urls] == ["anno.onb.ac.at"]
    assert params(fetcher.urls[0]) == {
        "text": '"Johann Vymyslil"',
        "from": "1",
        "facets": "false",
        "dateFrom": "1900",
        "dateTo": "1910",
    }
    first, _ = hits.hits
    assert (hits.total, hits.complete) == (12, False)  # 10 issues on a page
    assert hits.notes == ("všechny listy: načteno prvních 10 z 12 čísel, další přidá --opt pages=2",)
    assert (first.id, first.title, first.years) == (DOC, "Vymyslený Bote, 3. Februar 1901", "1901-02-03")
    assert first.note == "shod v čísle: 2\nhttps://anno.onb.ac.at/cgi-content/anno?aid=xyz&datum=19010203"


def test_search_pages_until_the_last_hit() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX, WHOLE)

    hits = ADAPTER.search(context(fetcher), "x", {"pages": "5"})

    assert [params(url)["from"] for url in fetcher.urls] == ["1", "11"]
    assert (len(hits.hits), hits.total, hits.complete, hits.notes) == (4, 12, True, ())


def test_search_filters_each_title_with_its_own_request() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX)

    hits = ADAPTER.search(context(fetcher), "x", {"title": "ptb, wrz"})

    assert [params(url)["selectedFilters"] for url in fetcher.urls] == ["title:ptb", "title:wrz"]
    assert all("title" not in params(url) for url in fetcher.urls)
    assert (hits.total, hits.complete) == (24, False)
    assert hits.notes == (
        "ptb: 12",
        "list ptb: načteno prvních 10 z 12 čísel, další přidá --opt pages=2",
        "wrz: 12",
        "list wrz: načteno prvních 10 z 12 čísel, další přidá --opt pages=2",
    )


def test_search_losses_reads_the_three_loss_lists() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX)

    ADAPTER.search(context(fetcher), "x", {"losses": "1"})

    assert [params(url)["selectedFilters"] for url in fetcher.urls] == ["title:vll", "title:vlv", "title:nvv"]


def test_search_notes_a_title_without_hits() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), WHOLE, '{"totalHits": 0}')

    result = ADAPTER.search(context(fetcher), "x", {"title": "ptb,vlv"})

    assert (len(result.hits), result.total, result.notes) == (2, 12, ("ptb: 12", "vlv: 0"))
    assert result.complete


@pytest.mark.parametrize("failure", [500, outage(), "<html>"])
def test_search_keeps_the_hits_when_a_later_page_fails(failure: Reply) -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX, failure)

    result = ADAPTER.search(context(fetcher), "x", {"pages": "3"})

    assert (len(result.hits), result.total, result.complete) == (2, 12, False)
    assert result.notes[-1].startswith("Hledání se nedokončilo: všechny listy, strana 2 (")
    assert len(fetcher.sent) == 2


def test_search_names_the_titles_left_out_after_a_failure() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX, outage())

    result = ADAPTER.search(context(fetcher), "x", {"losses": "1"})

    assert (len(result.hits), result.total, result.complete) == (2, None, False)
    assert result.notes == (
        "vll: 12",
        "list vll: načteno prvních 10 z 12 čísel, další přidá --opt pages=2",
        "Hledání se nedokončilo: list vlv, strana 1 (Spojení selhalo.); nehledané listy: nvv",
    )


@pytest.mark.parametrize("replies", [[outage()], ['{"totalHits": 0}', outage()]])
def test_search_without_hits_raises_the_failure(replies: list[str | RodokmenError]) -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), *replies)

    assert error_of(lambda: ADAPTER.search(context(fetcher), "x", {"title": "a,b"})).code == "network"


def test_search_does_not_keep_hits_past_a_bad_certificate() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX, outage("certificate"))

    assert error_of(lambda: ADAPTER.search(context(fetcher), "x", {"pages": "2"})).code == "certificate"


@pytest.mark.parametrize("failure", [500, outage()])
def test_search_snippets_are_excerpts_in_the_note(failure: int | RodokmenError) -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), WHOLE)
    fetcher.on(to("/snippet"), SNIPPET, failure)

    result = ADAPTER.search(context(fetcher), "Vymyslil", {"snip": "1"})

    first, second = result.hits
    assert params(fetcher.urls[1]) == {"documentId": DOC, "query": '"Johann Vymyslil"'}
    assert len(fetcher.urls) == 3
    assert first.note is not None and "\np.3: Herr Johann Vymyslil aus Lhota & Umgebung\np.III: Vymyslil" in first.note
    assert second.note is not None and "úryvek" not in second.note
    assert result.complete
    (warning,) = result.notes
    assert warning.startswith("Úryvek čísla ANNO_xyz19020304 se nepodařilo načíst: ")


@pytest.mark.parametrize(
    "options",
    [
        {"from": "19"},
        {"to": "abcd"},
        {"pages": "0"},
        {"pages": "x"},
        {"snip": "yes"},
        {"losses": "2"},
        {"fond": "1"},
        {"losses": "1", "title": "ptb"},
    ],
)
def test_search_rejects_bad_options_without_a_request(options: dict[str, str]) -> None:
    fetcher = FakeFetcher()

    assert error_of(lambda: ADAPTER.search(context(fetcher), "x", options)).code == "usage"
    assert fetcher.sent == []


@pytest.mark.parametrize(
    ("reply", "code"),
    [(500, "archive_error"), ("<html>", "unexpected_answer"), ('{"documents": []}', "unexpected_answer")],
)
def test_search_failures_are_czech_errors(reply: int | str, code: str) -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), reply)

    error = error_of(lambda: ADAPTER.search(context(fetcher), "x", {}))

    assert error.code == code
    assert "ANNO" in error.message


@pytest.mark.parametrize(("failure", "asked"), [(outage(), 1), (500, 2), ("<html>", 2)])
def test_search_gives_up_excerpts_after_an_outage(failure: Reply, asked: int) -> None:
    """The third outage in a row would stop the site; the hits themselves are complete."""
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), WHOLE)
    fetcher.on(to("/snippet"), failure)

    result = ADAPTER.search(context(fetcher), "x", {"snip": "1"})

    assert len(fetcher.sent) == 1 + asked
    assert (len(result.hits), result.complete, len(result.notes)) == (2, True, asked)
    assert ("Další úryvky už nestahuji" in result.notes[0]) is (asked == 1)


@pytest.mark.parametrize("code", ["network", "certificate"])
def test_search_passes_the_outage_of_the_client_through(code: str) -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), outage(code))

    assert error_of(lambda: ADAPTER.search(context(fetcher), "x", {})).code == code


def test_search_does_not_hide_a_bad_certificate_behind_a_snippet() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX)
    fetcher.on(to("/snippet"), outage("certificate"))

    assert error_of(lambda: ADAPTER.search(context(fetcher), "x", {"snip": "1"})).code == "certificate"


def image_fetcher(picture: bytes) -> FakeFetcher:
    fetcher = FakeFetcher()
    fetcher.on(to("/snippet"), SNIPPET)
    fetcher.on(lambda sent: "iiif=" in sent.url, picture)
    return fetcher


def request(frame: int = 0, **changes: object) -> ImageRequest:
    return ImageRequest.model_validate({"volume": f"{DOC}:Johann Vymyslil", "frame": frame} | changes)


def test_image_cuts_the_surroundings_of_the_first_hit(tmp_path: Path) -> None:
    fetcher = image_fetcher(jpeg())

    result = ADAPTER.image(context(fetcher, tmp_path), request())

    assert params(fetcher.urls[0]) == {"documentId": DOC, "query": "Johann Vymyslil"}
    assert fetcher.urls[1] == (
        "https://anno.onb.ac.at/cgi-content/annoshow?call=x&iiif=/xyz/19010203/150,1300,1200,1500/1200,/0/default.jpg"
    )
    assert fetcher.sent[1].image is True
    assert (result.width, result.height) == (3000, 4000)  # the whole page
    assert result.notes == (
        "Vzata první strana se shodou: 3 (SNÍMEK 3). Shoda je i na stranách: III (SNÍMEK 5).",
        "Bez --box je to jen výřez kolem shody; na celé stránce odpovídá --box 0.0500,0.3250,0.4500,0.7000.",
    )
    assert "-3-vyrez" in result.path.name  # the page taken, not the 0 asked for
    with Image.open(result.path) as saved:
        assert saved.size == (1200, 1500)  # not halved a second time
    assert result.link == "https://anno.onb.ac.at/cgi-content/anno?aid=xyz&datum=19010203&seite=3"


@pytest.mark.parametrize(("frame", "region"), [(5, "2750,0,250,1460"), (3, "150,1300,1200,1500")])
def test_image_of_a_chosen_page_stays_inside_it(tmp_path: Path, frame: int, region: str) -> None:
    fetcher = image_fetcher(jpeg())

    ADAPTER.image(context(fetcher, tmp_path), request(frame))

    assert f"/{region}/" in fetcher.urls[1]


def test_image_says_that_the_page_has_more_hits(tmp_path: Path) -> None:
    pages = json.loads(SNIPPET)
    pages["snippetPages"][0]["snippets"] *= 3
    fetcher = FakeFetcher()
    fetcher.on(to("/snippet"), json.dumps(pages))
    fetcher.on(lambda sent: "iiif=" in sent.url, jpeg())
    ctx = context(fetcher, tmp_path)

    first, *others = ADAPTER.image(ctx, request(3)).notes
    assert "Shod na straně: 3" in first and "--overview" in first
    assert len(others) == 1
    assert ADAPTER.image(ctx, request(5)).notes[0].startswith("Bez --box")


@pytest.mark.parametrize(("level", "width"), [(0, 1200), (2, 700), (3, 350)])
def test_image_level_chooses_the_width_without_enlarging(tmp_path: Path, level: int, width: int) -> None:
    fetcher = image_fetcher(jpeg())

    result = ADAPTER.image(context(fetcher, tmp_path), request(level=level))

    assert f"/{width},/0/" in fetcher.urls[1]
    assert (result.width, result.height) == (3000, 4000)


def test_image_overview_asks_for_the_whole_page_no_larger_than_needed(tmp_path: Path) -> None:
    fetcher = image_fetcher(jpeg((928, 1238)))

    result = ADAPTER.image(context(fetcher, tmp_path), request(overview=True, level=5))

    assert "/full/928,/0/" in fetcher.urls[1]
    assert OVERVIEW_PIXELS >= 928 * 1238
    assert (result.width, result.height, len(result.notes)) == (3000, 4000, 1)  # which page it is


@pytest.mark.parametrize(
    ("box", "level", "region", "width"),
    [
        ((0.5, 0.25, 1, 0.75), 0, "1500,1000,1500,2000", 1500),
        ((0.5, 0.25, 1, 0.75), 2, "1500,1000,1500,2000", 700),
        ((0, 0, 1, 1), 1, "0,0,3000,4000", 1500),
    ],
)
def test_image_box_is_a_part_of_the_whole_page(
    tmp_path: Path, box: tuple[float, float, float, float], level: int, region: str, width: int
) -> None:
    height = round(width * int(region.split(",")[3]) / int(region.split(",")[2]))
    fetcher = image_fetcher(jpeg((width, height)))
    area = Box(x0=box[0], y0=box[1], x1=box[2], y1=box[3])

    result = ADAPTER.image(context(fetcher, tmp_path), request(box=area, level=level))

    assert f"/{region}/{width},/0/" in fetcher.urls[1]
    assert (result.width, result.height, len(result.notes), result.cache_path) == (3000, 4000, 1, None)
    with Image.open(result.path) as saved:
        assert saved.size == (width, height)  # what IIIF cut is not cut again


def test_image_box_of_a_cached_picture_is_not_cropped_twice(tmp_path: Path) -> None:
    cached = tmp_path / "cached.jpg"
    cached.write_bytes(jpeg((750, 1000)))
    url = "https://anno.onb.ac.at/x"
    fetcher = FakeFetcher()
    fetcher.on(to("/snippet"), SNIPPET)
    fetcher.on(
        lambda sent: "iiif=" in sent.url,
        Response(status=200, url=url, body=cached.read_bytes(), cache_path=cached, from_cache=True),
    )

    result = ADAPTER.image(context(fetcher, tmp_path), request(box=Box(x0=0, y0=0, x1=0.25, y1=0.25)))

    assert result.from_cache
    with Image.open(result.path) as saved:
        assert saved.size == (750, 1000)


def test_image_says_when_the_match_is_not_on_the_page() -> None:
    fetcher = image_fetcher(jpeg())

    error = error_of(lambda: ADAPTER.image(context(fetcher), request(7)))

    assert error.message == "Shoda je jen na stránkách 3, III, ne na stránce 7."
    assert len(fetcher.sent) == 1


def test_image_says_when_the_issue_has_no_match() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/snippet"), '{"snippetPages": []}')

    error = error_of(lambda: ADAPTER.image(context(fetcher), request()))

    assert error.message.startswith(f"V čísle {DOC} se „Johann Vymyslil“ nenašlo")
    assert error.hint is not None and "rodokmen archive search anno" in error.hint


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("https://anno.onb.ac.at/cgi-content", "https://elsewhere.test/cgi-content"),
        ("https://anno.onb.ac.at/cgi-content", "https://anno.onb.ac.at@elsewhere.test/cgi-content"),
        ("&iiif=", "&other="),
        ('"imageHeight": 4000', '"imageHeight": 10'),
        ('"imageWidth": 3000', '"imageWidth": 0'),
    ],
)
def test_image_refuses_an_unexpected_address_or_size(old: str, new: str) -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/snippet"), SNIPPET.replace(old, new))

    assert error_of(lambda: ADAPTER.image(context(fetcher), request())).code == "unexpected_answer"
    assert len(fetcher.sent) == 1


@pytest.mark.parametrize("volume", [DOC, f"{DOC}:", ":Vymyslil"])
def test_image_needs_issue_and_query(volume: str) -> None:
    fetcher = FakeFetcher()

    error = error_of(lambda: ADAPTER.image(context(fetcher), ImageRequest(volume=volume, frame=0)))

    assert error.code == "usage"
    assert fetcher.sent == []


def test_image_http_error_is_reported() -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/snippet"), SNIPPET)
    fetcher.on(lambda sent: "iiif=" in sent.url, 404)

    assert "HTTP 404" in error_of(lambda: ADAPTER.image(context(fetcher), request())).message


def test_volume_and_link_are_not_offered() -> None:
    ctx = context(FakeFetcher())

    assert error_of(lambda: ADAPTER.volume(ctx, DOC)).code == "not_supported"
    assert error_of(lambda: ADAPTER.link(ctx, DOC, 1)).code == "not_supported"


@pytest.mark.parametrize("answer", ["{}", '{"snippetPages": null}'])
def test_missing_snippet_pages_mean_no_match(answer: str) -> None:
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), WHOLE)
    fetcher.on(to("/snippet"), answer)

    hits = ADAPTER.search(context(fetcher), "x", {"snip": "1"})

    assert (len(hits.hits), hits.notes) == (2, ())
    assert error_of(lambda: ADAPTER.image(context(fetcher), request())).code == "no_match"


def test_snippets_without_image_fields_serve_search_but_not_image() -> None:
    bare = re.sub(r',\s*"image(URL|Width|Height)": ("[^"]*"|\d+)', "", SNIPPET)
    fetcher = FakeFetcher()
    fetcher.on(to("/complex"), COMPLEX)
    fetcher.on(to("/snippet"), bare)

    first = ADAPTER.search(context(fetcher), "x", {"snip": "1"}).hits[0]

    assert first.note is not None and "p.3: Herr Johann" in first.note
    assert error_of(lambda: ADAPTER.image(context(fetcher), request())).code == "unexpected_answer"


def test_image_excerpt_is_named_as_a_crop_and_never_as_the_whole_page(tmp_path: Path) -> None:
    fetcher = image_fetcher(jpeg())

    excerpt = ADAPTER.image(context(fetcher, tmp_path), request(3))
    same = ADAPTER.image(context(fetcher, tmp_path), request(3, box=Box(x0=0.05, y0=0.325, x1=0.45, y1=0.7)))

    assert "-vyrez-50-325-450-700" in excerpt.path.name
    assert same.path == excerpt.path  # the box in the note gives the same picture and name
    with Image.open(excerpt.path) as saved:
        assert saved.size == (1200, 1500)  # what IIIF cut is not cut again


def test_image_of_the_library_image_server(tmp_path: Path) -> None:
    address = "https://digital.onb.ac.at/rep/access/xyz/image/00000003.tif?hash=0a1b&iiif=/xyz/00000003.tif"
    snippets = SNIPPET.replace("https://anno.onb.ac.at/cgi-content/annoshow?call=x&iiif=/xyz/19010203", address)
    fetcher = FakeFetcher()
    fetcher.on(to("/snippet"), snippets)
    fetcher.on(lambda sent: "iiif=" in sent.url, jpeg())

    ADAPTER.image(context(fetcher, tmp_path), request())

    assert fetcher.urls[1] == f"{address}/150,1300,1200,1500/1200,/0/default.jpg"
