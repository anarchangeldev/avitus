"""The one HTTP client of the application: ban, cache, log, brake, request and check of the answer, in this order."""

import json
import ssl
import string
import sys
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote, urldefrag, urlencode, urljoin

from pydantic import JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.net.brake import Brake
from rodokmen.net.cache import ImageCache, cache_limit, cache_root, content_type
from rodokmen.net.clock import Clock, SystemClock
from rodokmen.net.http import Fetcher, Headers, Request, Response, Transport
from rodokmen.net.netlog import log_network
from rodokmen.net.rules import Rules, SiteGroup, load_rules
from rodokmen.net.state import StateStore
from rodokmen.net.transport import UrllibTransport, check_headers, split_url
from rodokmen.project import load_project

__all__ = ["Client", "Fetcher", "Headers", "Request", "Response", "Transport", "UrllibTransport"]

_MAX_REDIRECTS = 10
_RETRY_PAUSE_S = 5


class Client:
    """Every request of the application goes through here. May be used by several threads at once."""

    def __init__(
        self, rules: Rules, brake: Brake, cache: ImageCache, transport: Transport, root: Path | None, clock: Clock
    ) -> None:
        self._rules = rules
        self._brake = brake
        self._cache = cache
        self._transport = transport
        self._root = root
        self._clock = clock

    @classmethod
    def default(cls, root: Path | None) -> "Client":
        """Client of the project at `root` (None = no project: packaged rules, no log) over the shared state."""
        project = None if root is None else load_project(root)
        rules, clock = load_rules(project), SystemClock()
        brake = Brake(rules, StateStore.default(), clock)
        return cls.with_brake(rules, brake, project.root if project else None, clock)

    @classmethod
    def with_brake(
        cls, rules: Rules, brake: Brake, root: Path | None, clock: Clock, transport: Transport | None = None
    ) -> "Client":
        """Client over a brake that is already open, with the shared image cache; None = the real network."""
        cache = ImageCache(cache_root(), cache_limit())
        return cls(rules, brake, cache, transport or UrllibTransport(rules), root, clock)

    def get(
        self,
        url: str,
        *,
        headers: Headers = (),
        image: bool | None = None,
        retries: int = 0,
        timeout_s: float | None = None,
    ) -> Response:
        """`image=None`: the rules decide by the address. An image may come from the cache and is not logged."""
        headers = self._checked(url, headers)
        request = Request(method="GET", url=url, headers=headers)
        return self._follow(self._with_timeouts(request, timeout_s), image, retries)

    def post_json(self, url: str, body: JsonValue, *, retries: int = 0, timeout_s: float | None = None) -> Response:
        return self._post(url, "application/json", json.dumps(body).encode(), (), retries, timeout_s)

    def post_form(self, url: str, fields: Mapping[str, str], *, headers: Headers = (), retries: int = 0) -> Response:
        """POST `fields` as application/x-www-form-urlencoded (UTF-8), braked and logged like any query."""
        return self._post(url, "application/x-www-form-urlencoded", urlencode(fields).encode(), headers, retries)

    def _post(
        self,
        url: str,
        content_type: str,
        body: bytes,
        headers: Headers,
        retries: int,
        timeout_s: float | None = None,
    ) -> Response:
        headers = self._checked(url, (("Content-Type", content_type), *headers))
        request = Request(method="POST", url=url, headers=headers, body=body)
        return self._follow(self._with_timeouts(request, timeout_s), None, retries)

    def _with_timeouts(self, req: Request, timeout_s: float | None) -> Request:
        limits = self._rules.group_for(req.url) or self._rules.limits()
        return evolve(req, timeout_s=timeout_s or limits.read_timeout_s, connect_timeout_s=limits.connect_timeout_s)

    def _checked(self, url: str, headers: Headers) -> Headers:
        """The headers with the default User-Agent. Checked with the address before anything else is done, even before
        a Request is made: its validation error would print the values."""
        if not any(name.lower() == "user-agent" for name, _ in headers):
            headers = (*headers, ("User-Agent", self._rules.user_agent))
        split_url(url)
        check_headers(headers)
        return headers

    def _follow(self, req: Request, image: bool | None, retries: int) -> Response:
        """Redirects are followed here and not in the transport: every hop has to pass the ban and the brake."""
        visited: set[tuple[str, str]] = set()
        for _ in range(_MAX_REDIRECTS + 1):
            visited.add((req.method, urldefrag(req.url).url))
            response = self._request(req, image, retries)
            following = _redirected(req, response)
            if following is None:
                return response
            if (following.method, urldefrag(following.url).url) in visited:
                raise RodokmenError("network", f"{split_url(req.url).hostname} přesměrovává v kruhu.")
            req = following
        raise RodokmenError(
            "network", f"Víc než {_MAX_REDIRECTS} přesměrování za sebou, naposledy na {split_url(req.url).hostname}."
        )

    def _request(self, req: Request, image: bool | None, retries: int) -> Response:
        parts = split_url(req.url)
        host = parts.hostname or ""
        if self._rules.check_ban(req.url) is not None:
            self._brake.wait(req.url)  # says why and raises Stopped
        group = self._rules.group_for(host)
        is_image = req.method == "GET" and (self._rules.is_image(req.url) if image is None else image)
        if group and is_image and (cached := self._from_cache(host, req.url)):
            return cached
        response = self._send(req, host, retries, braked=group is not None, image=is_image)
        if response.from_cache:
            return response
        path = f"{parts.path}?{parts.query}" if parts.query else parts.path
        body = response.body if _may_hold_ban_text(group, response) else None
        self._brake.check_response(host, response.status, image=is_image, body=body, path=path)
        return self._stored(host, response) if group and is_image else response

    def _send(self, req: Request, host: str, retries: int, *, braked: bool, image: bool) -> Response:
        """One request with its retries; each attempt is logged and braked, and counts as a failed connection."""
        attempt = 0
        while True:
            attempt += 1
            if braked and not image:
                log_network(self._root, req.url, self._clock)
            self._brake.wait(req.url, image=image)
            # a parallel worker may have downloaded the same image during the wait
            if braked and image and (cached := self._from_cache(host, req.url)):
                return cached
            try:
                return self._transport.send(req)
            except (ConnectionError, TimeoutError) as exc:
                self._brake.connection_failed(host, exc)
                if attempt > retries:
                    raise RodokmenError(
                        "network",
                        f"{host} neodpovídá ({type(exc).__name__}).",
                        "zkontroluj vlastní připojení a zkus to později; stav webů: rodokmen brake status",
                    ) from exc
            except ssl.SSLCertVerificationError as exc:
                raise RodokmenError(
                    "certificate",
                    f"{host}: certifikát serveru neprošel ověřením – kontrolu nevypínej, počkej nebo napiš archivu.",
                ) from exc
            except ssl.SSLError as exc:
                raise RodokmenError("network", f"S {host} se nejde zabezpečeně spojit ({exc}).") from exc
            # stdout belongs to the result; without this a silent portal looks like a frozen command
            print(f"{host} neodpovídá, zkouším znovu (pokus {attempt + 1} ze {retries + 1}).", file=sys.stderr)
            self._clock.sleep(_RETRY_PAUSE_S * attempt)

    def _from_cache(self, host: str, url: str) -> Response | None:
        path = self._cache.find(url)
        if path is None:
            return None
        try:
            body = path.read_bytes()
        except OSError:  # removed by a cleanup of another process in the meantime
            return None
        self._brake.count(host, len(body), from_disk=True)
        headers = (("Content-Type", content_type(path)), ("Content-Length", str(len(body))))
        return Response(status=200, headers=headers, body=body, url=url, from_cache=True, cache_path=path)

    def _stored(self, host: str, response: Response) -> Response:
        if response.status != 200 or response.header("Content-Encoding"):
            return response
        length = (response.header("Content-Length") or "").strip()
        path = self._cache.store(response.url, response.body, int(length) if length.isdecimal() else None)
        if path is None:
            return response
        self._brake.count(host, len(response.body), from_disk=False)
        return evolve(response, cache_path=path)


def _may_hold_ban_text(group: SiteGroup | None, response: Response) -> bool:
    has_text = group is not None and group.rule is not None and group.rule.ban_text is not None
    return has_text and response.status == 200 and "html" in (response.header("Content-Type") or "").lower()


def _redirected(req: Request, response: Response) -> Request | None:
    """The request to follow, by the rules of urllib; None = this is the answer."""
    location = response.header("Location")
    keeps_method = response.status in (307, 308)
    if location is None or response.status not in (301, 302, 303, 307, 308) or (keeps_method and req.method != "GET"):
        return None
    before = split_url(req.url)
    # http.client decodes headers as latin-1: this gives back the bytes the server sent, quoted
    quoted = quote(location, safe=string.punctuation, encoding="latin-1", errors="replace")
    try:
        url = urljoin(req.url, quoted)
        after = split_url(url)
    except (RodokmenError, ValueError):  # ValueError: urljoin with a bad IPv6 address
        url = after = None
    if url is None or after is None:  # raised outside `except`, so that no chained error can repeat the address
        raise RodokmenError("network", f"{before.hostname} přesměrovává na adresu, kterou nejde použít.")
    dropped: set[str] = set()
    if req.method == "POST":
        dropped |= {"content-type", "content-length"}
    if after.hostname != before.hostname or (before.scheme, after.scheme) == ("https", "http"):
        dropped |= {"cookie", "authorization"}
    headers = tuple((name, value) for name, value in req.headers if name.lower() not in dropped)
    return evolve(req, method="GET", url=url, headers=headers, body=None)
