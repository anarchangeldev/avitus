import json
import ssl
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.log import NetworkLog
from rodokmen.net.brake import Brake, Stopped, reset_process_state
from rodokmen.net.cache import ImageCache
from rodokmen.net.client import Client, Fetcher, Headers, Response
from rodokmen.net.clock import FakeClock
from rodokmen.net.rules import Access, Rules, SiteRule, load_rules
from rodokmen.net.state import BrakeState, StateStore
from rodokmen.storage.log import read_log
from tests.net.fakes import Answer, FakeTransport

JPG = b"\xff\xd8\xff\xe0" + b"picture" * 20 + b"\xff\xd9"
QUERY = "https://archive.example/api/search?q=1"
IMAGE = "https://imgx.example.cz/a.jpg"
BANNED = "https://www.mza.cz/actapublica/matrika/detail/123"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(1_800_000_000.0)


@pytest.fixture
def fake() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def cache(tmp_path: Path) -> ImageCache:
    return ImageCache(tmp_path / "images", 1024**3)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


@pytest.fixture
def store(tmp_path: Path) -> StateStore:
    folder = tmp_path / "state"
    folder.mkdir()
    return StateStore(folder)


def make(
    rules: Rules, store: StateStore, cache: ImageCache, fake: FakeTransport, project: Path, clock: FakeClock
) -> Client:
    return Client(rules, Brake(rules, store, clock), cache, fake, project, clock)


@pytest.fixture
def client(store: StateStore, cache: ImageCache, fake: FakeTransport, project: Path, clock: FakeClock) -> Client:
    return make(load_rules(None), store, cache, fake, project, clock)


def ok(url: str, body: bytes = b"{}", *headers: tuple[str, str], status: int = 200) -> Response:
    return Response(status=status, headers=headers, body=body, url=url)


def moved(url: str, location: str, status: int = 302) -> Response:
    return ok(url, b"", ("Location", location), status=status)


def saved(store: StateStore, key: str) -> BrakeState:
    with store.locked(key) as handle:
        return handle.state


def logged(project: Path) -> list[str]:
    return [entry.url for entry in read_log(project) if isinstance(entry, NetworkLog)]


def test_is_a_fetcher(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = ok(QUERY, b'{"a": 1}')
    fetcher: Fetcher = client
    assert fetcher.get(QUERY).json_body() == {"a": 1}


def test_image_from_cache_no_request(
    client: Client, fake: FakeTransport, cache: ImageCache, clock: FakeClock, store: StateStore
) -> None:
    path = cache.store(IMAGE, JPG, None)
    for _ in range(3):
        found = client.get(IMAGE)
        assert (found.status, found.body, found.from_cache, found.cache_path) == (200, JPG, True, path)
        assert found.header("Content-Type") == "image/jpeg"
    assert (fake.sent, clock.slept) == ([], [])
    assert saved(store, "imgx.example.cz").from_cache == 3


def test_image_stored_when_complete(client: Client, fake: FakeTransport, store: StateStore) -> None:
    fake.answers[IMAGE] = ok(IMAGE, JPG, ("Content-Length", str(len(JPG))))
    first, second = client.get(IMAGE), client.get(IMAGE)
    assert (first.from_cache, second.from_cache, second.body) == (False, True, JPG)
    assert first.cache_path is not None and first.cache_path == second.cache_path
    assert len(fake.sent) == 1
    state = saved(store, "imgx.example.cz")
    assert (state.downloaded, state.from_cache) == (1, 1)


@pytest.mark.parametrize(
    "answer",
    [
        ok(IMAGE, JPG, ("Content-Length", "999")),
        ok(IMAGE, JPG[:-2]),
        ok(IMAGE, JPG, ("Content-Encoding", "gzip")),
        ok(IMAGE, JPG, status=404),
        ok(IMAGE, b"<html>blocked</html>"),
    ],
)
def test_unusable_image_not_stored(client: Client, fake: FakeTransport, cache: ImageCache, answer: Response) -> None:
    fake.answers[IMAGE] = answer
    assert client.get(IMAGE).cache_path is None
    assert cache.find(IMAGE) is None


def test_image_argument_decides_over_the_address(client: Client, fake: FakeTransport, project: Path) -> None:
    fake.answers |= {QUERY: ok(QUERY, JPG), IMAGE: ok(IMAGE, JPG)}
    client.get(QUERY, image=True)
    assert client.get(QUERY, image=True).from_cache
    client.get(IMAGE, image=False)
    assert not client.get(IMAGE, image=False).from_cache
    assert logged(project) == [IMAGE, IMAGE]


def test_query_logged_image_not(client: Client, fake: FakeTransport, project: Path) -> None:
    fake.answers |= {QUERY: ok(QUERY), IMAGE: ok(IMAGE, JPG)}
    client.get(QUERY)
    client.get(IMAGE)
    assert logged(project) == [QUERY]


def test_free_host_is_neither_braked_logged_nor_cached(
    client: Client, fake: FakeTransport, project: Path, clock: FakeClock, cache: ImageCache
) -> None:
    url = "http://localhost/a.jpg"
    fake.answers |= {url: ok(url, JPG), "http://localhost/x": ok("http://localhost/x")}
    for address in (url, url, "http://localhost/x"):
        client.get(address)
    assert (len(fake.sent), logged(project), clock.slept, cache.find(url)) == (3, [], [], None)


def test_queries_wait_for_their_slot(client: Client, fake: FakeTransport, clock: FakeClock) -> None:
    fake.answers[QUERY] = ok(QUERY)
    client.get(QUERY)
    client.get(QUERY)
    assert clock.slept == [2.0]


def test_image_stored_by_a_parallel_worker_during_the_wait(
    store: StateStore, cache: ImageCache, fake: FakeTransport, project: Path
) -> None:
    class Parallel(FakeClock):
        def sleep(self, s: float) -> None:
            super().sleep(s)
            cache.store(IMAGE, JPG, None)

    clock = Parallel(1_800_000_000.0)
    client = make(load_rules(None), store, cache, fake, project, clock)
    other = IMAGE.replace("a.jpg", "b.jpg")
    fake.answers[other] = ok(other, JPG)
    client.get(other)  # takes the slot, so the next image has to wait
    found = client.get(IMAGE)
    assert (found.from_cache, found.body) == (True, JPG)
    assert [req.url for req in fake.sent] == [other]
    state = saved(store, "imgx.example.cz")
    assert (state.downloaded, state.from_cache) == (1, 1)


def test_retries(client: Client, fake: FakeTransport, project: Path, clock: FakeClock) -> None:
    fake.answers[QUERY] = [TimeoutError("slow"), ConnectionResetError("reset"), ok(QUERY)]
    assert client.get(QUERY, retries=2).status == 200
    assert clock.slept == [5, 10]
    assert logged(project) == [QUERY] * 3


def test_a_retry_is_told_at_once(client: Client, fake: FakeTransport, capsys: pytest.CaptureFixture[str]) -> None:
    fake.answers[QUERY] = [TimeoutError("slow"), ok(QUERY)]
    client.get(QUERY, retries=2)
    out, err = capsys.readouterr()
    assert out == ""  # belongs to the JSON of the command
    assert "archive.example neodpovídá" in err and "pokus 2 ze 3" in err


def test_timeouts_come_from_the_rules(fake: FakeTransport, client: Client) -> None:
    anno = "https://anno.onb.ac.at/x"
    fake.answers |= {QUERY: ok(QUERY), anno: ok(anno)}
    client.get(QUERY)
    client.get(anno)
    assert [(sent.connect_timeout_s, sent.timeout_s) for sent in fake.sent] == [(90, 90), (90, 120)]


def test_post_json_passes_the_timeout(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = ok(QUERY, b"[1]")
    client.post_json(QUERY, {}, timeout_s=7)
    assert fake.sent[0].timeout_s == 7


def test_exhausted_retries(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = TimeoutError("slow")
    with pytest.raises(RodokmenError) as caught:
        client.get(QUERY, retries=1)
    assert (caught.value.code, len(fake.sent)) == ("network", 2)
    assert "vlastní připojení" in (caught.value.hint or "")


def test_retries_count_towards_three_failures(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = TimeoutError("slow")
    with pytest.raises(Stopped):
        client.get(QUERY, retries=5)
    assert len(fake.sent) == 3
    with pytest.raises(Stopped):
        client.get(QUERY)
    assert len(fake.sent) == 3


def test_failures_of_one_request_commands_add_up(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = TimeoutError()
    for _ in range(2):
        with pytest.raises(RodokmenError):
            client.get(QUERY)
        reset_process_state()  # the next command is a new process
    with pytest.raises(Stopped):
        client.get(QUERY)


def test_answer_resets_the_failures(client: Client, fake: FakeTransport) -> None:
    slow = TimeoutError("slow")
    fake.answers[QUERY] = [slow, slow, ok(QUERY, status=404), slow, slow, ok(QUERY)]
    assert client.get(QUERY, retries=2).status == 404
    assert client.get(QUERY, retries=2).status == 200


def test_429_stops_and_raises(client: Client, fake: FakeTransport, store: StateStore, clock: FakeClock) -> None:
    fake.answers[QUERY] = ok(QUERY, status=429)
    with pytest.raises(Stopped):
        client.get(QUERY, retries=3)
    assert saved(store, "archive.example").stop == clock.now() + 1800
    with pytest.raises(Stopped):
        client.get(QUERY)
    assert len(fake.sent) == 1


def test_403_stops_a_query_not_an_image(client: Client, fake: FakeTransport) -> None:
    fake.answers |= {IMAGE: ok(IMAGE, status=403), QUERY: ok(QUERY, status=403)}
    assert client.get(IMAGE).status == 403
    with pytest.raises(Stopped):
        client.get(QUERY)


def test_kramerius_403_is_a_licence(client: Client, fake: FakeTransport) -> None:
    url = "https://kramerius5.nkp.cz/search/api/v5.0/item/uuid:x/streams/TEXT_OCR"
    fake.answers[url] = ok(url, status=403)
    assert client.get(url).status == 403


@pytest.mark.parametrize(("kind", "stops"), [("text/html; charset=utf-8", True), ("application/json", False)])
def test_ban_text(
    store: StateStore, cache: ImageCache, fake: FakeTransport, project: Path, clock: FakeClock, kind: str, stops: bool
) -> None:
    site = SiteRule(
        suffix="archive.example", name="Test", access=Access.SCRIPT, ban_text="blocked", checked=date(2026, 12, 22)
    )
    rules = Rules(free=(), image_pattern=r"\.jpg", sites=(site,), licences_403=())
    client = make(rules, store, cache, fake, project, clock)
    fake.answers[QUERY] = ok(QUERY, b"you are blocked", ("Content-Type", kind))
    if stops:
        with pytest.raises(Stopped):
            client.get(QUERY)
    else:
        assert client.get(QUERY).status == 200


def test_forbidden_never_sent(client: Client, fake: FakeTransport, project: Path, cache: ImageCache) -> None:
    cache.store(BANNED + ".jpg", JPG, None)
    for url in (BANNED, BANNED + ".jpg"):  # not even from the cache
        with pytest.raises(Stopped):
            client.get(url)
    assert (fake.sent, logged(project)) == ([], [])


def test_default_user_agent(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = ok(QUERY)
    client.get(QUERY)
    client.get(QUERY, headers=(("user-agent", "Other"),), timeout_s=7)
    assert fake.sent[0].headers == (("User-Agent", "Mozilla/5.0 (rodokmen)"),)
    assert fake.sent[1].headers == (("user-agent", "Other"),)
    assert (fake.sent[0].timeout_s, fake.sent[1].timeout_s) == (90, 7)


def test_certificate_error_message(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = ssl.SSLCertVerificationError("bad")
    for _ in range(4):  # does not count as a failed connection
        with pytest.raises(RodokmenError) as caught:
            client.get(QUERY, retries=3)
        assert caught.value.code == "certificate"
        assert "certifikát serveru neprošel ověřením – kontrolu nevypínej" in caught.value.message
    assert len(fake.sent) == 4


def test_our_own_network_does_not_count(client: Client, fake: FakeTransport) -> None:
    for error in (RodokmenError("network", "DNS"), ssl.SSLError("handshake")):
        fake.answers[QUERY] = error
        for _ in range(4):
            with pytest.raises(RodokmenError) as caught:
                client.get(QUERY, retries=3)
            assert caught.value.code == "network"
    assert len(fake.sent) == 8


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hosts",
        "archive.example/x",
        "https:///x",
        "https://archive.example/Šumava",
        "https://archive.example/a b",
        "https://archive.example:port/",
        "https://user:word@archive.example/",
        "https://archive.example\\@www.mza.cz/",
        "https:/www.mza.cz/x",
        "https:www.mza.cz/x",
        "//www.mza.cz/x",
        "https://www%2Emza.cz/x",
        "https://www.mza.cz\\x",
        "https://archive.example/a\\b",
        "https://archive.example/a\tb",
        "https://archive.example/a\nb",
        " https://archive.example/a",
        "https://archive.example/a\x7f",
        "https://@archive.example/",
        "https://www.mza.cz/actapublica/matrika/hledani/../detail/1",
        "https://www.mza.cz/actapublica/matrika/hledani/%2E%2e/detail/1",
        "https://www.mza.cz/actapublica/matrika/hledani/%2e%2e%2fdetail/1",
        "https://www.mza.cz/actapublica/matrika/hledani/..%5Cdetail/1",
        "http://a..b/",
        "http://./",
        f"http://{'a' * 64}.example/",
        "https://[::1/",
    ],
)
def test_invalid_address(client: Client, fake: FakeTransport, project: Path, url: str) -> None:
    with pytest.raises(RodokmenError) as caught:
        client.get(url)
    assert (caught.value.code, fake.sent, logged(project)) == ("usage", [], [])


def test_post_json(client: Client, fake: FakeTransport, project: Path) -> None:
    fake.answers[QUERY] = [ConnectionResetError(), ok(QUERY, b"[1]")]
    assert client.post_json(QUERY, {"place": "Š"}, retries=1).json_body() == [1]
    sent = fake.sent[1]
    assert sent.method == "POST" and sent.body is not None and json.loads(sent.body) == {"place": "Š"}
    assert ("Content-Type", "application/json") in sent.headers
    assert logged(project) == [QUERY] * 2


def test_post_form(client: Client, fake: FakeTransport, project: Path, clock: FakeClock) -> None:
    fake.answers[QUERY] = [TimeoutError(), ok(QUERY)]
    fields = {"surname": "Šíp & syn", "year": "1890", "empty": ""}
    assert client.post_form(QUERY, fields, headers=(("Cookie", "a=b"),), retries=1).status == 200
    sent = fake.sent[1]
    assert (sent.method, sent.body) == ("POST", b"surname=%C5%A0%C3%ADp+%26+syn&year=1890&empty=")
    assert ("Content-Type", "application/x-www-form-urlencoded") in sent.headers
    assert ("Cookie", "a=b") in sent.headers
    assert logged(project) == [QUERY] * 2
    client.post_form(QUERY, {})
    assert clock.slept == [5, 2.0]  # the pause before the retry, then the brake


def test_post_form_redirect_becomes_get(client: Client, fake: FakeTransport) -> None:
    end = "https://archive.example/end"
    fake.answers |= {QUERY: moved(QUERY, end), end: ok(end)}
    assert client.post_form(QUERY, {"a": "1"}, headers=(("Cookie", "a=b"), ("User-Agent", "u"))).url == end
    sent = fake.sent[1]
    assert (sent.method, sent.body, sent.headers) == ("GET", None, (("Cookie", "a=b"), ("User-Agent", "u")))


def test_post_is_a_query_whatever_the_address(client: Client, fake: FakeTransport, project: Path) -> None:
    fake.answers[IMAGE] = ok(IMAGE, JPG)
    assert client.post_json(IMAGE, None).cache_path is None
    assert logged(project) == [IMAGE]


def test_redirect_passes_the_brake_at_every_hop(
    client: Client, fake: FakeTransport, project: Path, clock: FakeClock
) -> None:
    end = "https://archive.example/record/%C5%A0?a=1"
    fake.answers |= {QUERY: moved(QUERY, "/record/\xc5\xa0?a=1"), end: ok(end)}
    assert client.get(QUERY).url == end
    assert clock.slept == [2.0]
    assert logged(project) == [QUERY, end]


def test_redirect_to_a_banned_page(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = moved(QUERY, BANNED)
    with pytest.raises(Stopped):
        client.get(QUERY)
    assert [req.url for req in fake.sent] == [QUERY]


@pytest.mark.parametrize(
    "location",
    [
        "file:///etc/hosts",
        "ftp://archive.example/a",
        "data:text/plain,a",
        "https://u@www.mza.cz/x",
        "https://www%2Emza.cz/",
    ],
)
def test_redirect_only_to_http(client: Client, fake: FakeTransport, location: str) -> None:
    fake.answers[QUERY] = moved(QUERY, location)
    with pytest.raises(RodokmenError) as caught:
        client.get(QUERY)
    assert (caught.value.code, len(fake.sent)) == ("network", 1)  # the fault of the server, not of the caller
    assert "archive.example" in caught.value.message


def everything_said(exc: BaseException | None) -> str:
    """Texts of the error, its hint and all chained exceptions, suppressed ones too."""
    said = ""
    while exc is not None:
        said += f"{exc!s} {exc!r} {getattr(exc, 'message', '')} {getattr(exc, 'hint', '')}\n"
        exc = exc.__cause__ or exc.__context__
    return said


SECRET_ADDRESSES = [
    "https://user:SECRET@other.example/x",
    "https://SECRET@other.example/x",
    "https://other.example:SECRET/x",
    "https://other.example/../x?token=SECRET",
    "https://other.example/../x#SECRET",
    "ftp://other.example/x?token=SECRET",
    "https://[SECRET/x",
]


@pytest.mark.parametrize("url", [*SECRET_ADDRESSES, "https://other.example/x?token=SECRET \udc80"])
def test_refused_address_is_not_repeated(client: Client, fake: FakeTransport, url: str) -> None:
    for call in (lambda: client.get(url), lambda: client.post_json(url, None), lambda: client.post_form(url, {})):
        with pytest.raises(RodokmenError) as caught:
            call()
        assert caught.value.code == "usage"
        assert "SECRET" not in everything_said(caught.value)
    assert fake.sent == []


@pytest.mark.parametrize("url", SECRET_ADDRESSES)
def test_refused_redirect_is_not_repeated(client: Client, fake: FakeTransport, url: str) -> None:
    fake.answers[QUERY] = moved(QUERY, url)
    with pytest.raises(RodokmenError) as caught:
        client.get(QUERY)
    assert caught.value.code == "network"
    assert "SECRET" not in everything_said(caught.value)


def test_endless_redirects_do_not_repeat_the_query(client: Client, fake: FakeTransport) -> None:
    def url(n: int) -> str:
        return f"https://archive.example/{n}?token=SECRET"

    fake.answers |= {url(n): moved(url(n), url(n + 1)) for n in range(12)}
    with pytest.raises(RodokmenError) as caught:
        client.get(url(0))
    assert "SECRET" not in everything_said(caught.value)


@pytest.mark.parametrize("value", ["SECRET\n", "SECRET\r\nX: y", "SECRET\0", "SECRET\x7f", "SECRETŠ", "SECRET\udc80"])
def test_bad_header_value(client: Client, fake: FakeTransport, project: Path, store: StateStore, value: str) -> None:
    for url in (QUERY, BANNED):  # even before the ban
        with pytest.raises(RodokmenError) as caught:
            client.get(url, headers=(("Cookie", value),))
        assert caught.value.code == "usage" and "Cookie" in caught.value.message
        assert "SECRET" not in everything_said(caught.value)
    assert (fake.sent, logged(project), store.keys()) == ([], [], [])


@pytest.mark.parametrize("name", ["", "Cookie: SECRET", "SECRET\n", "SECRETŠ"])
def test_bad_header_name(client: Client, fake: FakeTransport, name: str) -> None:
    with pytest.raises(RodokmenError) as caught:
        client.get(QUERY, headers=(("Referer", "r"), (name, "SECRET")))
    assert caught.value.code == "usage"
    assert "SECRET" not in everything_said(caught.value)
    assert fake.sent == []


def test_allowed_header_values(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = ok(QUERY)
    assert client.get(QUERY, headers=(("X-Note", "caf\xe9\tb"), ("X-Empty", ""))).status == 200


def test_redirect_loop_ends_at_once(client: Client, fake: FakeTransport) -> None:
    other = "https://archive.example/b"
    fake.answers |= {QUERY: moved(QUERY, other), other: moved(other, QUERY + "#part")}
    with pytest.raises(RodokmenError) as caught:
        client.get(QUERY)
    assert (caught.value.code, len(fake.sent)) == ("network", 2)


def test_post_may_be_redirected_to_its_own_address(client: Client, fake: FakeTransport) -> None:
    fake.answers[QUERY] = [moved(QUERY, QUERY, 303), ok(QUERY)]
    assert client.post_json(QUERY, {}).status == 200
    assert [req.method for req in fake.sent] == ["POST", "GET"]


def test_redirect_to_a_stopped_site(client: Client, fake: FakeTransport) -> None:
    other = "https://other.example/x"
    fake.answers |= {other: ok(other, status=429), QUERY: moved(QUERY, other)}
    with pytest.raises(Stopped):
        client.get(other)
    fake.sent.clear()
    with pytest.raises(Stopped):
        client.get(QUERY)
    assert [req.url for req in fake.sent] == [QUERY]


def test_redirect_through_an_unbraked_host(
    client: Client, fake: FakeTransport, project: Path, clock: FakeClock
) -> None:
    free, end = "http://localhost/x", "https://archive.example/end"
    fake.answers |= {QUERY: moved(QUERY, free), free: moved(free, end), end: ok(end)}
    assert client.get(QUERY).url == end
    assert (logged(project), clock.slept) == ([QUERY, end], [2.0])


def test_cached_image_during_a_stop(client: Client, fake: FakeTransport, cache: ImageCache) -> None:
    refused = "https://imgx.example.cz/b.jpg"
    cache.store(IMAGE, JPG, None)
    fake.answers[refused] = ok(refused, status=429)
    with pytest.raises(Stopped):
        client.get(refused)
    assert client.get(IMAGE).from_cache
    assert len(fake.sent) == 1


def test_redirect_to_a_cached_image(client: Client, fake: FakeTransport, cache: ImageCache) -> None:
    cache.store(IMAGE, JPG, None)
    fake.answers[QUERY] = moved(QUERY, IMAGE)
    found = client.get(QUERY)
    assert (found.from_cache, found.url, len(fake.sent)) == (True, IMAGE, 1)


def test_redirect_checks_the_status_of_every_hop(client: Client, fake: FakeTransport, store: StateStore) -> None:
    other = "https://other.example/x"
    fake.answers |= {QUERY: moved(QUERY, other), other: ok(other, status=503)}
    with pytest.raises(Stopped):
        client.get(QUERY)
    assert saved(store, "other.example").stop and not saved(store, "archive.example").stop


def test_at_most_ten_redirects(client: Client, fake: FakeTransport) -> None:
    def url(n: int) -> str:
        return f"https://archive.example/{n}"

    fake.answers |= {url(n): moved(url(n), url(n + 1)) for n in range(12)}
    fake.answers[url(11)] = ok(url(11))
    assert client.get(url(1)).status == 200  # exactly ten
    fake.sent.clear()
    with pytest.raises(RodokmenError) as caught:
        client.get(url(0))
    assert (caught.value.code, len(fake.sent)) == ("network", 11)


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_of_get(client: Client, fake: FakeTransport, status: int) -> None:
    end = "https://archive.example/end"
    fake.answers |= {QUERY: moved(QUERY, end, status), end: ok(end)}
    assert client.get(QUERY).url == end


@pytest.mark.parametrize("status", [301, 302, 303])
def test_redirect_of_post_becomes_get(client: Client, fake: FakeTransport, status: int) -> None:
    end = "https://archive.example/end"
    fake.answers |= {QUERY: moved(QUERY, end, status), end: ok(end)}
    client.post_json(QUERY, {})
    sent = fake.sent[1]
    assert (sent.method, sent.body, sent.headers) == ("GET", None, (("User-Agent", "Mozilla/5.0 (rodokmen)"),))


@pytest.mark.parametrize("status", [307, 308])
def test_post_is_not_sent_elsewhere(client: Client, fake: FakeTransport, status: int) -> None:
    fake.answers[QUERY] = moved(QUERY, "https://archive.example/end", status)
    assert client.post_json(QUERY, {}).status == status
    assert len(fake.sent) == 1


def test_secrets_stay_on_their_host(client: Client, fake: FakeTransport) -> None:
    same, other = "https://archive.example/b", "https://other.example/c"
    fake.answers |= {QUERY: moved(QUERY, same), same: moved(same, other), other: ok(other)}
    secrets: Headers = (("cookie", "a=b"), ("Authorization", "x"))
    client.get(QUERY, headers=(*secrets, ("Referer", "r"), ("User-Agent", "u")))
    assert fake.sent[1].headers == (*secrets, ("Referer", "r"), ("User-Agent", "u"))
    assert fake.sent[2].headers == (("Referer", "r"), ("User-Agent", "u"))


@pytest.mark.parametrize(("start", "kept"), [("https", False), ("http", True)])
def test_secrets_are_not_sent_in_clear_text(client: Client, fake: FakeTransport, start: str, kept: bool) -> None:
    first, second = f"{start}://archive.example/a", "http://archive.example/b"
    fake.answers |= {first: moved(first, second), second: ok(second)}
    secrets: Headers = (("Cookie", "a=b"), ("Authorization", "x"))
    client.get(first, headers=(*secrets, ("User-Agent", "u")))
    assert fake.sent[1].headers == ((*secrets, ("User-Agent", "u")) if kept else (("User-Agent", "u"),))


def test_four_threads(client: Client, fake: FakeTransport, store: StateStore) -> None:
    urls = [f"https://imgx.example.cz/{n}.jpg" for n in range(40)]
    fake.answers |= {url: ok(url, JPG) for url in urls}
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(client.get, urls))
    assert [response.url for response in found] == urls
    assert saved(store, "imgx.example.cz").downloaded == 40


def test_four_threads_one_refusal(client: Client, fake: FakeTransport, store: StateStore) -> None:
    urls = [f"https://imgx.example.cz/{n}.jpg" for n in range(12)]
    refusals: dict[str, Answer] = {url: ok(url, status=429) for url in urls}
    fake.answers |= refusals
    stopped = 0
    with ThreadPoolExecutor(4) as pool:
        for job in [pool.submit(client.get, url) for url in urls]:
            with pytest.raises(Stopped):
                job.result()
            stopped += 1
    assert (stopped, len(saved(store, "imgx.example.cz").refusals)) == (12, 1)


def test_import_is_light() -> None:
    code = "import sys, rodokmen.net; print(sorted(m for m in sys.modules if m.startswith(('rodokmen.', 'pydantic'))))"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "['rodokmen.net']"


@pytest.mark.parametrize("module", ["client", "transport", "rules", "brake", "http"])
def test_every_module_imports_first(module: str) -> None:
    subprocess.run([sys.executable, "-c", f"import rodokmen.net.{module}"], check=True)
