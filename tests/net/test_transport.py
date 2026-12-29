"""The real transport against a server on 127.0.0.1; nothing here leaves the machine."""

import errno
import hashlib
import socket
import ssl
import sys
import time
from collections.abc import Generator
from datetime import date
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.net import transport
from rodokmen.net.http import Request, Response
from rodokmen.net.rules import Access, Rules, SiteRule, load_rules
from rodokmen.net.transport import UrllibTransport, in_own_request, own_request
from tests.net.webserver import JPG, ArchiveServer, running

TLS = Path(__file__).parent / "fixtures" / "tls"


def rules(extra_ca: str | None = None) -> Rules:
    site = SiteRule(
        suffix="127.0.0.1", name="Test", access=Access.SCRIPT, extra_ca=extra_ca, checked=date(2026, 12, 22)
    )
    return Rules(free=(), image_pattern=r"\.jpg", sites=(site,), licences_403=())


@pytest.fixture
def server() -> Generator[ArchiveServer]:
    with running() as archive:
        yield archive


def send(url: str, timeout_s: float = 5) -> Response:
    return UrllibTransport(rules()).send(Request(method="GET", url=url, timeout_s=timeout_s))


def test_answers(server: ArchiveServer) -> None:
    found = send(server.url("/json"))
    assert (found.status, found.json_body(), found.url) == (200, {"name": "Š"}, server.url("/json"))
    assert found.header("content-type") == "application/json"
    assert send(server.url("/image.jpg")).body == JPG
    assert send(server.url("/no-length")).body == b"until the end"


def test_error_status_is_a_response(server: ArchiveServer) -> None:
    assert (send(server.url("/nothing")).status, send(server.url("/nothing")).body) == (404, b"missing")
    assert send(server.url("/429")).status == 429


def test_redirect_is_not_followed(server: ArchiveServer) -> None:
    found = send(server.url("/redirect"))
    assert (found.status, found.header("Location")) == (302, "/json")
    assert server.paths == ["/redirect"]


def test_post(server: ArchiveServer) -> None:
    UrllibTransport(rules()).send(Request(method="POST", url=server.url("/json"), body=b"{}"))
    assert server.posted == [b"{}"]


def test_short_body(server: ArchiveServer) -> None:
    with pytest.raises(ConnectionError):
        send(server.url("/short"))
    refused = send(server.url("/short-429"))
    assert (refused.status, refused.body) == (429, b"slow")


def test_timeouts(server: ArchiveServer) -> None:
    for path in ("/hang", "/hang-in-body"):
        with pytest.raises(TimeoutError):
            send(server.url(path), timeout_s=0.1)
    refused = send(server.url("/hang-in-429"), timeout_s=0.1)
    assert (refused.status, refused.body) == (429, b"part")


def test_connecting_has_its_own_limit(server: ArchiveServer) -> None:
    with socket.create_server(("127.0.0.1", 0)) as silent:  # takes the connection, never answers the TLS handshake
        url = f"https://127.0.0.1:{silent.getsockname()[1]}/"
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            UrllibTransport(rules()).send(Request(method="GET", url=url, timeout_s=30, connect_timeout_s=0.1))
        assert time.monotonic() - started < 5

    started = time.monotonic()
    with pytest.raises(TimeoutError):  # connected at once: the answer has the other limit
        url = server.url("/hang")
        UrllibTransport(rules()).send(Request(method="GET", url=url, timeout_s=0.5, connect_timeout_s=0.1))
    assert time.monotonic() - started >= 0.5


def test_chunked_body(server: ArchiveServer) -> None:
    assert send(server.url("/chunked")).body == b"first second"
    with pytest.raises(ConnectionError):
        send(server.url("/chunked-short"))


def test_closed_without_an_answer(server: ArchiveServer) -> None:
    with pytest.raises(ConnectionError):
        send(server.url("/no-answer"))


def test_refused() -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    with pytest.raises(ConnectionRefusedError):
        send(f"http://127.0.0.1:{port}/")


def test_garbage_is_not_a_broken_connection(server: ArchiveServer) -> None:
    with pytest.raises(RodokmenError) as caught:
        send(server.url("/garbage"))
    assert caught.value.code == "network"


@pytest.mark.parametrize(
    "error", [socket.gaierror(socket.EAI_NONAME, "unknown"), OSError(errno.ENETUNREACH, "unreachable")]
)
def test_our_own_network_is_not_the_archives_fault(error: OSError, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(socket, "create_connection", fail)
    with pytest.raises(RodokmenError) as caught:
        send("http://archive.example/")
    assert caught.value.code == "network"


@pytest.mark.parametrize("url", ["file:///etc/hosts", "ftp://127.0.0.1/a", "data:text/plain,a", "/etc/hosts"])
def test_only_http(url: str) -> None:
    with pytest.raises(RodokmenError) as caught:
        send(url)
    assert caught.value.code == "usage"


def test_proxy_environment_is_ignored(server: ArchiveServer, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert send(server.url("/json")).status == 200


def test_marks_its_own_request(server: ArchiveServer, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []
    connect = socket.create_connection

    def spy(address: tuple[str, int], timeout: float, source: tuple[str, int] | None) -> socket.socket:
        seen.append(in_own_request())
        return connect(address, timeout, source)

    monkeypatch.setattr(socket, "create_connection", spy)
    send(server.url("/json"))
    assert seen == [True]
    assert not in_own_request()
    with own_request():
        send(server.url("/json"))
        assert in_own_request()  # a nested mark does not remove the outer one


@pytest.fixture
def tls_server() -> Generator[ArchiveServer]:
    """Sends only its own certificate, without the intermediate one - as Porta fontium does."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(TLS / "server.pem")
    with running(context) as archive:
        yield archive


def tls_send(server: ArchiveServer, extra_ca: str | None) -> Response:
    return UrllibTransport(rules(extra_ca)).send(Request(method="GET", url=server.url("/json", "https"), timeout_s=5))


def fixture_link(name: str) -> str:
    return (TLS / name).read_text(encoding="ascii")


def test_missing_link_is_added_only_where_the_rule_says(
    tls_server: ArchiveServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(TLS / "root.pem"))
    monkeypatch.setattr(transport, "chain_link", fixture_link)
    assert tls_send(tls_server, "intermediate.pem").status == 200
    with pytest.raises(ssl.SSLCertVerificationError):
        tls_send(tls_server, None)


def test_link_is_not_an_anchor(tls_server: ArchiveServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport, "chain_link", fixture_link)  # the test root is not trusted here
    with pytest.raises(ssl.SSLCertVerificationError):
        tls_send(tls_server, "intermediate.pem")


def test_root_only_the_system_knows(tls_server: ArchiveServer, monkeypatch: pytest.MonkeyPatch) -> None:
    """Asked for only at a site with a missing link."""
    monkeypatch.setattr(transport, "chain_link", fixture_link)
    monkeypatch.setattr(transport, "system_roots", lambda: fixture_link("root.pem"))
    assert tls_send(tls_server, "intermediate.pem").status == 200
    with pytest.raises(ssl.SSLCertVerificationError):
        tls_send(tls_server, None)


@pytest.mark.skipif(sys.platform != "darwin", reason="klíčenka je jen na macOS")
def test_system_roots_of_macos() -> None:
    assert "BEGIN CERTIFICATE" in transport.system_roots()


def test_packaged_certificates() -> None:
    names = {site.extra_ca for site in load_rules(None).sites if site.extra_ca}
    assert names == {"geant_tls_rsa_1.pem"}
    der = ssl.PEM_cert_to_DER_cert(transport.chain_link("geant_tls_rsa_1.pem"))
    digest = hashlib.sha256(der).hexdigest()
    assert digest.startswith("5b678dc4") and digest.endswith("a5fb8c79")  # as documented in portafontium.py
