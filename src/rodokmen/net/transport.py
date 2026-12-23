"""The real transport: urllib without proxies, redirects and any other scheme than http and https.

It does not brake, cache or log anything; only `rodokmen.net.client.Client` may use it.
"""

import http.client
import re
import ssl
import threading
import urllib.error
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager
from importlib import resources
from urllib.parse import SplitResult, unquote, urlsplit

from rodokmen.errors import RodokmenError
from rodokmen.net.http import Headers, Request, Response
from rodokmen.net.rules import Rules

_PIECE = 64 * 1024

_thread = threading.local()


@contextmanager
def own_request() -> Generator[None]:
    """Mark the current thread as sending a request the client has already braked.

    A patch of `http.client` (`rodokmen brake run`) asks `in_own_request()` and lets such a request through,
    otherwise it would be braked twice."""
    before = in_own_request()
    _thread.own = True
    try:
        yield
    finally:
        _thread.own = before


def in_own_request() -> bool:
    return getattr(_thread, "own", False)


def split_url(url: str) -> SplitResult:
    """Parts of an address that may be sent; anything malformed is refused with RodokmenError("usage").

    Strict, because the ban check, the brake and urllib have to see the same host and path in every address. The error
    never repeats the address: it may hold a password or a token."""
    parts = _parse(url)
    if isinstance(parts, str):
        raise RodokmenError(
            "usage",
            f"Adresu nejde stáhnout: {parts}.",
            "zadej celou adresu http(s)://web/…, bez jména a hesla; diakritiku a mezery zakóduj (%C5%A1, %20)",
        )
    return parts


def _parse(url: str) -> SplitResult | str:
    """The parts, or the reason why the address is malformed."""
    if "\\" in url or not all("!" <= char <= "~" for char in url):
        return "obsahuje mezeru, řídicí znak, zpětné lomítko nebo znak s diakritikou"
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises for a bad one
        (parts.hostname or "").encode("idna")  # raises for an empty or too long label, as the connection would
    except ValueError:
        return "má neplatný název webu nebo port"
    if parts.scheme not in ("http", "https"):
        return "nezačíná http:// ani https://"
    if "@" in parts.netloc:
        return "obsahuje jméno nebo heslo"
    if not parts.hostname or "%" in parts.netloc:
        return "nemá platný název webu"
    if {".", ".."} & set(re.split(r"[/\\]", unquote(parts.path))):
        # a server may resolve /allowed/../banned, which the ban check reads as allowed
        return "cesta obsahuje „.“ nebo „..“"
    return parts


def check_headers(headers: Headers) -> None:
    """Refuse a header http.client would not send. The error names it, but never repeats its value (a cookie…)."""
    for number, (name, value) in enumerate(headers, start=1):
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
            raise RodokmenError(
                "usage", f"{number}. hlavička nemá platný název.", "název jsou jen písmena, číslice a -"
            )
        if not re.fullmatch(r"[\t\x20-\x7e\x80-\xff]*", value):
            raise RodokmenError(
                "usage",
                f"Hlavička {name} obsahuje řídicí znak, konec řádku nebo znak mimo Latin-1.",
                "zkontroluj její hodnotu, třeba konec řádku na konci",
            )


def chain_link(name: str) -> str:
    """PEM of a certificate from `net/certs/`."""
    return resources.files("rodokmen.net").joinpath("certs", name).read_text(encoding="ascii")


class UrllibTransport:
    """Transport over urllib. An HTTP error status is a Response, a redirect too."""

    def __init__(self, rules: Rules) -> None:
        self._rules = rules
        self._openers: dict[str | None, urllib.request.OpenerDirector] = {}
        self._lock = threading.Lock()

    def send(self, req: Request) -> Response:
        """Raise ConnectionError or TimeoutError when the server broke the connection, ssl.SSLError for a refused
        certificate, and RodokmenError("network") for what the archive cannot be blamed for (DNS, no network…)."""
        host = split_url(req.url).hostname or ""
        check_headers(req.headers)
        request = urllib.request.Request(req.url, data=req.body, headers=dict(req.headers), method=req.method)
        with own_request():
            try:
                with self._opener(host).open(request, timeout=req.timeout_s) as answer:
                    return Response(
                        status=answer.status, headers=tuple(answer.headers.items()), body=_body(answer), url=req.url
                    )
            except (OSError, http.client.HTTPException) as exc:
                raise _reason(exc, host) from exc

    def _opener(self, host: str) -> urllib.request.OpenerDirector:
        group = self._rules.group_for(host)
        extra_ca = group.rule.extra_ca if group and group.rule else None
        with self._lock:
            if extra_ca not in self._openers:
                self._openers[extra_ca] = _build_opener(extra_ca)
            return self._openers[extra_ca]


def _build_opener(extra_ca: str | None) -> urllib.request.OpenerDirector:
    """Only two handlers: `build_opener` would add proxies from the environment, redirects, file:, ftp: and data:."""
    context = ssl.create_default_context()
    if extra_ca is not None:
        # The server does not send the intermediate certificate. It is added only as a link of the chain: without
        # PARTIAL_CHAIN it does not become a trust anchor and the check still has to end at a system root.
        context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
        context.load_verify_locations(cadata=chain_link(extra_ca))
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler(context=context))
    return opener


def _body(answer: http.client.HTTPResponse) -> bytes:
    """The whole body. Of a refusal or a redirect only what came: its status must reach the brake in any case."""
    pieces: list[bytes] = []
    problem: Exception | None = None
    try:
        while piece := answer.read1(_PIECE):  # by pieces: `read` would lose what came before a timeout
            pieces.append(piece)
        if answer.length:  # still missing from Content-Length
            problem = ConnectionError(f"přenos skončil, chybí {answer.length} bajtů")
    except http.client.HTTPException as exc:  # broken chunked encoding
        problem = ConnectionError(f"přenos skončil předčasně ({type(exc).__name__})")
    except OSError as exc:
        problem = exc
    if problem is not None and answer.status < 300:
        raise problem
    return b"".join(pieces)


def _reason(exc: OSError | http.client.HTTPException, host: str) -> Exception:
    """What really happened, without the URLError around it."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, ConnectionError | TimeoutError | ssl.SSLCertVerificationError):
        return reason
    if isinstance(reason, ssl.SSLEOFError | ssl.SSLZeroReturnError):  # closed during the TLS handshake
        return ConnectionResetError(str(reason))
    if isinstance(reason, ssl.SSLError):
        return reason
    return RodokmenError(
        "network", f"K {host} se nejde připojit: {reason or type(exc).__name__}.", "zkontroluj adresu a připojení"
    )
