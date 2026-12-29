from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from rodokmen.archives.base import Adapter, ArchiveContext, ImageRequest
from rodokmen.archives.kramerius import KrameriusAdapter
from rodokmen.errors import RodokmenError
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher

ADAPTER: Adapter = KrameriusAdapter()
SEARCH = (Path(__file__).parent / "fixtures" / "kramerius" / "search.json").read_text(encoding="utf-8")


def context(fetcher: FakeFetcher) -> ArchiveContext:
    return ArchiveContext(fetcher=fetcher, rules=load_rules(None), root=None)


def error_of(call: Callable[[], object]) -> RodokmenError:
    with pytest.raises(RodokmenError) as caught:
        call()
    return caught.value


def answering(reply: str | int | BaseException) -> FakeFetcher:
    fetcher = FakeFetcher()
    fetcher.on(lambda _: True, reply)
    return fetcher


def test_search_sends_the_solr_query_once() -> None:
    fetcher = answering(SEARCH)

    ADAPTER.search(context(fetcher), 'text_ocr:"Jan Vymyslil" OR text_ocr:"Vymyslil Jan"', {})

    (url,) = fetcher.urls
    parts = urlsplit(url)
    assert (parts.netloc, parts.path) == ("kramerius5.nkp.cz", "/search/api/v5.0/search")
    assert {key: values[0] for key, values in parse_qs(parts.query).items()} == {
        "q": '(text_ocr:"Jan Vymyslil" OR text_ocr:"Vymyslil Jan") AND fedora.model:page',
        "fl": "PID,root_title,root_pid,datum_str,details,dostupnost",
        "rows": "30",
        "wt": "json",
        "hl": "true",
        "hl.fl": "text_ocr",
        "hl.fragsize": "250",
    }


def test_search_maps_pages_with_excerpts() -> None:
    result = ADAPTER.search(context(answering(SEARCH)), "x", {})

    first, second = result.hits
    assert (result.total, result.complete) == (41, False)
    [note] = result.notes
    assert "2 z 41" in note and "--opt rows=" in note

    assert (first.id, first.title, first.years) == ("uuid:11111111-aaaa", "Vymyslené listy", "3.2.1901")
    assert first.note == "269 TableOfContents | dostupnost: public\npan Vymyslil ze Lhoty | druhý úryvek"
    assert (second.title, second.note) == ("(bez názvu)", "dostupnost: private")


def test_search_with_every_page_is_complete() -> None:
    whole = SEARCH.replace('"numFound": 41', '"numFound": 2')
    assert whole != SEARCH

    result = ADAPTER.search(context(answering(whole)), "x", {})

    assert (result.total, result.complete, result.notes) == (2, True, ())


def test_search_rows_option() -> None:
    fetcher = answering(SEARCH)

    ADAPTER.search(context(fetcher), "x", {"rows": "5"})

    assert "rows=5&" in fetcher.urls[0]


@pytest.mark.parametrize(("query", "options"), [("x", {"rows": "0"}), ("x", {"snip": "1"}), (" ", {})])
def test_search_rejects_bad_input_without_a_request(query: str, options: dict[str, str]) -> None:
    fetcher = FakeFetcher()

    assert error_of(lambda: ADAPTER.search(context(fetcher), query, options)).code == "usage"
    assert fetcher.sent == []


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (403, "archive_error"),
        (500, "archive_error"),
        ("<html>", "unexpected_answer"),
        ('{"response": {}}', "unexpected_answer"),
    ],
)
def test_search_failures_are_czech_errors(reply: int | str, code: str) -> None:
    error = error_of(lambda: ADAPTER.search(context(answering(reply)), "x", {}))

    assert error.code == code
    assert "Kramerius" in error.message
    assert "licence" not in error.message


def test_search_passes_the_outage_of_the_client_through() -> None:
    outage = RodokmenError("network", "Spojení selhalo.")

    assert error_of(lambda: ADAPTER.search(context(answering(outage)), "x", {})) is outage


def test_only_search_is_offered() -> None:
    ctx = context(FakeFetcher())

    for call in (
        lambda: ADAPTER.volume(ctx, "uuid:x"),
        lambda: ADAPTER.image(ctx, ImageRequest(volume="uuid:x", frame=0)),
        lambda: ADAPTER.link(ctx, "uuid:x", 0),
    ):
        assert error_of(call).code == "not_supported"


VOLUME = "uuid:ed965480-9fd9-11e5-a7d7-005056827e52"


def test_search_inside_one_volume_of_the_ndk() -> None:
    fetcher = answering(SEARCH)

    ADAPTER.search(context(fetcher), 'text_ocr:"Vymyslil"', {"volume": VOLUME})

    (url,) = fetcher.urls
    parts, query = urlsplit(url), parse_qs(urlsplit(url).query)
    assert (parts.netloc, parts.path) == ("ndk.cz", "/search/api/v5.0/search")
    assert query["fq"] == [f'root_pid:"{VOLUME}"']
    assert query["q"] == ['(text_ocr:"Vymyslil") AND fedora.model:page']
    # rows of an index: short excerpts and all of them
    assert (query["hl.fragsize"], query["hl.snippets"], query["hl.method"]) == (["110"], ["40"], ["original"])


def test_search_in_the_whole_ndk() -> None:
    fetcher = answering(SEARCH)

    ADAPTER.search(context(fetcher), "x", {"library": "ndk"})

    query = parse_qs(urlsplit(fetcher.urls[0]).query)
    assert urlsplit(fetcher.urls[0]).netloc == "ndk.cz" and "fq" not in query


def test_excerpts_from_one_volume_are_not_cut_and_have_no_entities() -> None:
    long = "řádek rejstříku " * 40
    reply = SEARCH.replace("druhý úryvek", f"Vraný &gt; <em>Vrána</em> {long}")
    assert reply != SEARCH

    whole = ADAPTER.search(context(answering(reply)), "x", {"volume": VOLUME}).hits[0].note
    short = ADAPTER.search(context(answering(reply)), "x", {}).hits[0].note

    assert whole is not None and short is not None
    assert "Vraný > Vrána" in whole and whole.count("řádek") == 40
    assert short.count("řádek") < 40


@pytest.mark.parametrize(
    "options", [{"volume": 'x" OR *:*'}, {"library": "jina"}, {"library": "nkp", "volume": VOLUME}]
)
def test_wrong_volume_or_library_sends_nothing(options: dict[str, str]) -> None:
    fetcher = FakeFetcher()

    assert error_of(lambda: ADAPTER.search(context(fetcher), "x", options)).code == "usage"
    assert fetcher.sent == []
