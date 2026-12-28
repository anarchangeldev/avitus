"""FakeFetcher: the network of an adapter test. No sleeping, no brake, no cache."""

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from pydantic import JsonValue

from rodokmen.net.http import Headers, Response

type Reply = bytes | str | int | Response | BaseException
"""A body with status 200, a bare HTTP status, a whole response (e.g. with `cache_path`), or an error to raise."""


@dataclass(frozen=True)
class Sent:
    method: str
    url: str
    headers: Headers = ()
    json: JsonValue = None
    image: bool | None = None
    retries: int = 0
    form: dict[str, str] | None = None
    timeout_s: float | None = None


@dataclass
class _Route:
    match: str | Callable[[Sent], bool]
    replies: list[Reply]

    def fits(self, sent: Sent) -> bool:
        return self.match == sent.url if isinstance(self.match, str) else self.match(sent)


class FakeFetcher:
    """Implements `Fetcher`. A request nobody prepared an answer for fails the test."""

    def __init__(self) -> None:
        self.sent: list[Sent] = []
        self._routes: list[_Route] = []
        self._lock = threading.Lock()  # tiles come from several threads

    def on(self, match: str | Callable[[Sent], bool], *replies: Reply) -> None:
        """Answer a URL (or requests the predicate accepts) with the replies in turn; the last one repeats.

        The first fitting route wins."""
        assert replies, "a route needs at least one reply"
        self._routes.append(_Route(match, list(replies)))

    @property
    def urls(self) -> list[str]:
        return [sent.url for sent in self.sent]

    def get(
        self,
        url: str,
        *,
        headers: Headers = (),
        image: bool | None = None,
        retries: int = 0,
        timeout_s: float | None = None,
    ) -> Response:
        return self._answer(Sent("GET", url, headers=headers, image=image, retries=retries))

    def post_json(self, url: str, body: JsonValue, *, retries: int = 0, timeout_s: float | None = None) -> Response:
        return self._answer(Sent("POST", url, json=body, retries=retries, timeout_s=timeout_s))

    def post_form(self, url: str, fields: Mapping[str, str], *, headers: Headers = (), retries: int = 0) -> Response:
        return self._answer(Sent("POST", url, headers=headers, form=dict(fields), retries=retries))

    def _answer(self, sent: Sent) -> Response:
        with self._lock:
            self.sent.append(sent)
            route = next((route for route in self._routes if route.fits(sent)), None)
            if route is None:
                raise AssertionError(f"unexpected request: {sent.method} {sent.url}")
            reply = route.replies.pop(0) if len(route.replies) > 1 else route.replies[0]
        match reply:
            case BaseException():
                raise reply
            case Response():
                return reply
            case int():
                return Response(status=reply, url=sent.url)
            case str():
                return Response(status=200, url=sent.url, body=reply.encode())
            case bytes():
                return Response(status=200, url=sent.url, body=reply)
