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
