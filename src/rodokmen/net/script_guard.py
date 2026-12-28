"""The brake for code the application does not control: `http.client` and subprocesses of `rodokmen brake run`.

The application itself uses `rodokmen.net.client.Client`; nothing here is active outside `rodokmen brake run`.
Children started through a shell (`shell=True`, `os.system`, `env curl`) find the braked curl and Python on PATH, and
a wget that refuses (net/runner.py). Not covered: a program started there by its absolute path or from an activated
virtual environment, `python -m` of another interpreter started by its path, processes of `multiprocessing` and
libraries with a network stack of their own.
"""

import http.client
import io
import os
import re
import socket
import ssl
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Concatenate, cast
from urllib.parse import urlsplit

from rodokmen.net.brake import Brake
from rodokmen.net.cache import ImageCache, content_type
from rodokmen.net.clock import Clock
from rodokmen.net.netlog import log_network
from rodokmen.net.rules import Rules
from rodokmen.net.shell_env import braked_environment
from rodokmen.net.transport import in_own_request, split_url
from rodokmen.net.wrap import rewrite_argv
from rodokmen.system import SYSTEM

_PENDING = "_rodokmen_pending"
_CONNECTING = "_rodokmen_connecting"
# not a bad certificate: the archive did answer then
_FAILED_CONNECTION = (ConnectionError, TimeoutError, ssl.SSLEOFError, ssl.SSLZeroReturnError)


@dataclass(frozen=True)
class Gate:
    """What every request outside the client has to pass."""

    rules: Rules
    brake: Brake
    root: Path | None  # the project whose log is written
    clock: Clock

    def enter(self, url: str, *, image: bool) -> None:
        """Ban, log and brake before a request, in the order of the client; nothing for a host that is not braked.

        Raises Stopped, or RodokmenError for an address the ban check could read differently than the server."""
        if self.rules.group_for(urlsplit(url).hostname or "") is None:
            return
        if self.rules.check_ban(url) is not None:
            self.brake.wait(url)  # says why and raises Stopped
        split_url(url)
        if not image:
            log_network(self.root, url, self.clock)
        self.brake.wait(url, image=image)


def install_script_guards(gate: Gate, cache: ImageCache) -> Callable[[], None]:
    """Send `http.client` and subprocesses of this process through the brake; returns a function that undoes it."""
    undo_http = _guard_http(gate, cache)
    undo_subprocesses = _guard_subprocesses()

    def undo() -> None:
        undo_subprocesses()
        undo_http()

    return undo


# --- http.client: covers urllib, requests and other libraries built on it ---


@dataclass(frozen=True)
class _Pending:
    """A braked request between `putrequest` and `getresponse`."""

    url: str
    host: str
    path: str
    image: bool
    cacheable: bool
    cached: http.client.HTTPResponse | None = None  # nothing is sent to the archive then


def _pending(conn: http.client.HTTPConnection) -> _Pending | None:
    found = vars(conn).get(_PENDING)
    return found if isinstance(found, _Pending) else None


def _guard_http(gate: Gate, cache: ImageCache) -> Callable[[], None]:
    connection = http.client.HTTPConnection
    secure = http.client.HTTPSConnection
    putrequest, getresponse = connection.putrequest, connection.getresponse

    def guarded_putrequest(
        conn: http.client.HTTPConnection,
        method: str,
        url: str,
        skip_host: bool = False,
        skip_accept_encoding: bool = False,
    ) -> None:
        vars(conn)[_PENDING] = None
        if not in_own_request():
            pending = vars(conn)[_PENDING] = _enter(gate, cache, conn, method, url)
            if pending is not None and pending.cached is not None:
                return
        putrequest(conn, method, url, skip_host, skip_accept_encoding)

    def guarded_connect[C: http.client.HTTPConnection](connect: Callable[[C], None]) -> Callable[[C], None]:
        def guarded(conn: C) -> None:
            # HTTPSConnection.connect calls the one of HTTPConnection: only the outer one counts
            if in_own_request() or vars(conn).get(_CONNECTING):
                return connect(conn)
            vars(conn)[_CONNECTING] = True
            try:
                return connect(conn)
            except _FAILED_CONNECTION as exc:
                gate.brake.connection_failed(_target_host(conn), exc)
                raise
            finally:
                vars(conn)[_CONNECTING] = False

        return guarded

    def guarded_getresponse(conn: http.client.HTTPConnection) -> http.client.HTTPResponse:
        pending = _pending(conn)
        vars(conn)[_PENDING] = None
        if pending is None:
            return getresponse(conn)
        if pending.cached is not None:
            gate.brake.count(pending.host, pending.cached.length or 0, from_disk=True)
            return pending.cached
        try:
            response = getresponse(conn)
            length = (response.getheader("Content-Length") or "").strip()
            storable = pending.cacheable and response.status == 200 and not response.getheader("Content-Encoding")
            page = _may_hold_ban_text(gate.rules, pending, response)
            body = _read_whole(response) if storable or page else None
        except _FAILED_CONNECTION as exc:  # connected, but the archive "hangs" or hung up
            gate.brake.connection_failed(pending.host, exc)
            raise
        text = body if page else None
        gate.brake.check_response(pending.host, response.status, image=pending.image, body=text, path=pending.path)
        if storable and body is not None:
            _store(gate, cache, pending, body, int(length) if length.isdecimal() else None)
        return response

    undo_secure = _replace(secure, {"connect": _unless_cached(guarded_connect(secure.connect))})
    undo_plain = _replace(
        connection,
        {
            "putrequest": guarded_putrequest,
            "putheader": _unless_cached(connection.putheader),
            "endheaders": _unless_cached(connection.endheaders),
            "send": _unless_cached(connection.send),
            "connect": _unless_cached(guarded_connect(connection.connect)),
            "getresponse": guarded_getresponse,
        },
    )

    def undo() -> None:
        undo_plain()
        undo_secure()

    return undo


def _enter(
    gate: Gate, cache: ImageCache, conn: http.client.HTTPConnection, method: str, target: str
) -> _Pending | None:
    """Let the request through the gate; None = its host is not braked."""
    url = _full_url(conn, target)
    parts = urlsplit(url)
    host = parts.hostname or ""
    if gate.rules.group_for(host) is None:
        return None
    path = f"{parts.path}?{parts.query}" if parts.query else parts.path
    image = method == "GET" and gate.rules.is_image(url)
    # an answer from the cache only for plain connections: subclasses (urllib3) work with the socket themselves
    if image and type(conn) in (http.client.HTTPConnection, http.client.HTTPSConnection):
        cached = None if gate.rules.check_ban(url) else _cached_response(cache, url)
        if cached is not None:
            return _Pending(url=url, host=host, path=path, image=True, cacheable=False, cached=cached)
    gate.enter(url, image=image)
    return _Pending(url=url, host=host, path=path, image=image, cacheable=image)


def _target_host(conn: http.client.HTTPConnection) -> str:
    tunnel = vars(conn).get("_tunnel_host")  # through a proxy
    return tunnel if isinstance(tunnel, str) else conn.host


def _full_url(conn: http.client.HTTPConnection, target: str) -> str:
    if re.match(r"https?://", target, re.I):  # a request for a proxy
        return target
    scheme, default = ("https", 443) if isinstance(conn, http.client.HTTPSConnection) else ("http", 80)
    tunnel_port = vars(conn).get("_tunnel_port")
    port = tunnel_port if isinstance(tunnel_port, int) else conn.port
    host = _target_host(conn).strip("[]")
    netloc = f"[{host}]" if ":" in host else host
    if port != default:
        netloc += f":{port}"
    return f"{scheme}://{netloc}{target if target.startswith('/') else '/' + target}"


def _may_hold_ban_text(rules: Rules, pending: _Pending, response: http.client.HTTPResponse) -> bool:
    group = rules.group_for(pending.host)
    has_text = group is not None and group.rule is not None and group.rule.ban_text is not None
    return has_text and response.status == 200 and "html" in (response.getheader("Content-Type") or "").lower()


def _read_whole(response: http.client.HTTPResponse) -> bytes:
    """Read the body and put it back, so that the script gets it whole."""
    body = response.read()
    response.fp = io.BufferedReader(io.BytesIO(body))
    response.length = len(body)
    if response.chunked:  # the body is no longer in chunks, and urllib3 decides by the header
        response.chunked = False
        del response.headers["Transfer-Encoding"]
        response.headers["Content-Length"] = str(len(body))
    return body


def _store(gate: Gate, cache: ImageCache, pending: _Pending, body: bytes, length: int | None) -> None:
    if cache.store(pending.url, body, length) is not None:
        gate.brake.count(pending.host, len(body), from_disk=False)


class _Memory:
    """What HTTPResponse needs of a socket."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def makefile(self, mode: str) -> io.BufferedReader:
        return io.BufferedReader(io.BytesIO(self._data))


def _cached_response(cache: ImageCache, url: str) -> http.client.HTTPResponse | None:
    path = cache.find(url)
    if path is None:
        return None
    try:
        body = path.read_bytes()
    except OSError:  # removed by a cleanup of another process in the meantime
        return None
    head = f"HTTP/1.1 200 OK\r\nContent-Type: {content_type(path)}\r\nContent-Length: {len(body)}\r\n\r\n"
    response = http.client.HTTPResponse(cast(socket.socket, _Memory(head.encode() + body)), method="GET")
    response.begin()
    return response


def _unless_cached[C: http.client.HTTPConnection, **P](
    method: Callable[Concatenate[C, P], None],
) -> Callable[Concatenate[C, P], None]:
    """The method does nothing while the answer comes from the cache."""

    def guarded(conn: C, /, *args: P.args, **kwargs: P.kwargs) -> None:
        pending = _pending(conn)
        if pending is None or pending.cached is None:
            method(conn, *args, **kwargs)

    return guarded


# --- subprocesses: they do not inherit the change of http.client ---


def _guard_subprocesses() -> Callable[[], None]:
    original: Callable[..., None] = vars(subprocess.Popen)["__init__"]

    def guarded(process: object, args: object, *rest: object, **options: object) -> None:
        env = options.get("env")
        if isinstance(env, Mapping):  # it would lose the replacements and find the real curl
            options["env"] = braked_environment(cast(Mapping[str | bytes, str | bytes], env))
        if isinstance(args, str) and not options.get("shell"):
            args = SYSTEM.argv(args)
        if isinstance(args, list | tuple) and args and not options.get("shell"):
            argv = list(cast(Sequence[str | bytes | os.PathLike[str]], args))
            program = options.get("executable")
            if isinstance(program, str | bytes | os.PathLike):
                argv[0] = cast(str | bytes | os.PathLike[str], program)
            rewritten = rewrite_argv(argv)
            if rewritten != [os.fsdecode(arg) for arg in argv]:
                args = rewritten
                options.pop("executable", None)
        original(process, args, *rest, **options)

    return _replace(subprocess.Popen, {"__init__": guarded})


def _replace(owner: type, methods: Mapping[str, object]) -> Callable[[], None]:
    before = {name: vars(owner)[name] for name in methods}

    def put(values: Mapping[str, object]) -> None:
        for name, value in values.items():
            setattr(owner, name, value)

    put(methods)
    return lambda: put(before)
