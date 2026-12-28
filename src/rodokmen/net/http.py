"""HTTP request and response as values, and the two seams of the network layer: Transport and Fetcher."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Protocol

from pydantic import JsonValue

from rodokmen.model.base import Frozen

Headers = tuple[tuple[str, str], ...]


class Request(Frozen):
    method: Literal["GET", "POST"]
    url: str
    headers: Headers = ()
    body: bytes | None = None
    timeout_s: float = 90  # the longest silence during the answer
    connect_timeout_s: float = 90


class Response(Frozen):
    status: int
    headers: Headers = ()
    body: bytes = b""
    url: str
    from_cache: bool = False
    cache_path: Path | None = None

    def header(self, name: str) -> str | None:
        """The first header of that name, whatever its case."""
        return next((value for key, value in self.headers if key.lower() == name.lower()), None)

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json_body(self) -> JsonValue:
        value: JsonValue = json.loads(self.body)
        return value


class Transport(Protocol):
    """Sends one request and never follows a redirect. A broken connection raises ConnectionError, TimeoutError or
    ssl.SSLError; an HTTP error status is an ordinary Response."""

    def send(self, req: Request) -> Response: ...


class Fetcher(Protocol):
    """What an archive adapter needs from the network; `rodokmen.net.client.Client` implements it.

    An HTTP error status is an ordinary Response. A connection that fails even after `retries` is
    RodokmenError("network"), a certificate that does not verify RodokmenError("certificate"); the raw errors of the
    Transport never get here. A stop of the brake is a SystemExit, so `except Exception` does not swallow it."""

    # `timeout_s`: for a query known to be quicker or slower than the rules of its archive say

    def get(
        self,
        url: str,
        *,
        headers: Headers = (),
        image: bool | None = None,
        retries: int = 0,
        timeout_s: float | None = None,
    ) -> Response: ...

    def post_json(self, url: str, body: JsonValue, *, retries: int = 0, timeout_s: float | None = None) -> Response: ...

    def post_form(self, url: str, fields: Mapping[str, str], *, headers: Headers = (), retries: int = 0) -> Response:
        """POST `fields` as application/x-www-form-urlencoded (UTF-8), braked and logged like any query."""
        ...
