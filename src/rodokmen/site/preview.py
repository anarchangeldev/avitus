"""The finished website on this computer (plan 6, task 18): its files and an imitation of the login service.

The imitation answers as the interface says (points 2, 2a and 3) and forgets everything at the end. It listens only
on 127.0.0.1 and answers only to that name, so no page of another website can read the living through it."""

import json
import mimetypes
import re
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Final, NamedTuple, cast, override
from urllib.parse import unquote

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.site.model import Edition
from rodokmen.site.release import (
    ACCOUNTS,
    CONFIDENTIAL,
    CONFIDENTIAL_FILES,
    DEFAULT_PERSON,
    MEDIA_NAME,
    PERSONAL,
    ReleaseDir,
)
from rodokmen.system import SYSTEM

HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 4322
_MAX_BODY: Final = 31 * 1024 * 1024
_JSON: Final = "application/json; charset=utf-8"
_HTML: Final = "text/html; charset=utf-8"
_CSP: Final = (  # the same as on the server (interface 5), so that what it forbids fails here too
    "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'wasm-unsafe-eval'; "
    "connect-src 'self' https://tiles.openfreemap.org https://tiles.mapterhorn.com https://ags.cuzk.gov.cz; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)
_SERVER_PAGES: Final = re.compile(r"/(?:prihlaseni|registrace|ceka|vstup|ucet|sprava|ucet-web)/")
_SECRET: Final = re.compile(rf"(?:osoba/os-[0-9]{{4,}}/)?|{CONFIDENTIAL_FILES}/{MEDIA_NAME.pattern}")
_OF_FULL: Final = frozenset(f"/api/{name}" for name in ("osoby", "prispevky", "otazky", "odpoved", "zprava", "soubor"))
_OF_FILE: Final = ("question", "caption", "name", "about")  # what comes with a file in the headers


class Viewer(NamedTuple):
    """Who looks at the preview."""

    level: Edition
    person: str | None = None
    admin: bool = False
    confidential: bool = False


class Reply(NamedTuple):
    status: int
    body: bytes = b""
    kind: str = _JSON


class Site:
    """Answers to addresses; without the network, so that tests can ask it directly."""

    def __init__(self, release: ReleaseDir, viewer: Viewer, *, service: bool = True) -> None:
        self._release = release
        self._viewer = viewer
        self._service = service
        self._claim: str | None = None
        self._sent: list[dict[str, object]] = []
        rows = json.loads((release.path / PERSONAL / ACCOUNTS).read_text(encoding="utf-8"))
        self._confidential = viewer.level is Edition.VSE and (viewer.confidential or viewer.admin)
        self._accounts = cast(list[dict[str, str | None]], rows)
        if viewer.person is not None and self._account(viewer.person) is None:
            raise RodokmenError(
                "unknown_person",
                f"{viewer.person} není žijící osoba z tohoto vydání.",
                "vyber osobu, která žije, nebo vynech --as",
            )

    def _account(self, id: object) -> dict[str, str | None] | None:
        return next((a for a in self._accounts if a["id"] == id), None)

    def answer(self, method: str, target: str, headers: Mapping[str, str], body: bytes) -> Reply:
        path = unquote(target.split("?")[0].split("#")[0])
        if path.startswith("/api/"):
            return self._api(method, path, headers, body)
        if method != "GET":
            return _error(405, "method_not_allowed", "Tohle tu nejde.")
        if _SERVER_PAGES.match(path):
            text = "<!doctype html><meta charset=utf-8><p>Tuhle stránku má server, v náhledu není. <a href=/>Úvod</a>"
            return Reply(200, text.encode(), _HTML)
        if path.startswith("/media/"):
            return self._picture(path.removeprefix("/media/"))
        if path.startswith(f"/{CONFIDENTIAL}/"):
            return self._secret(path.removeprefix(f"/{CONFIDENTIAL}/"))
        return self._file(path)

    def _secret(self, name: str) -> Reply:
        """Whoever may not see it gets the same answer whether the page is there or not."""
        if not self._confidential:
            return _forbidden()
        path = self._release.confidential / name / ("index.html" if name.endswith("/") or not name else "")
        if not _SECRET.fullmatch(name) or not path.is_file():
            return self._missing()
        return Reply(200, path.read_bytes(), _kind(path))

    def _picture(self, name: str) -> Reply:
        path = self._release.media / name
        if self._viewer.level is Edition.PREHLED or not MEDIA_NAME.fullmatch(name) or not path.is_file():
            return self._missing()
        return Reply(200, path.read_bytes(), _kind(path))

    def _file(self, path: str) -> Reply:
        folder = self._release.edition(self._viewer.level).resolve()
        file = (folder / path.lstrip("/")).resolve()
        if file.is_relative_to(folder) and file.is_dir():
            file = file / "index.html"
        if not file.is_relative_to(folder) or not file.is_file():
            return self._missing()
        return Reply(200, file.read_bytes(), _kind(file))

    def _missing(self) -> Reply:
        return Reply(404, (self._release.edition(self._viewer.level) / "404.html").read_bytes(), _HTML)

    # ------------------------------------------------------------ the service

    def _api(self, method: str, path: str, headers: Mapping[str, str], body: bytes) -> Reply:
        if not self._service:
            return _error(502, "unavailable", "Web má teď přestávku. Zkus to za chvíli.")
        if method == "POST" and headers.get("X-Rodokmen") != "1":
            return _bad()
        full = self._viewer.level is Edition.VSE
        if path in _OF_FULL:
            return self._of_full(method, path, headers, body) if full else _forbidden()
        match method, path:
            case "GET", "/api/ja":
                return _json(self._me())
            case "GET", "/api/ja/osobni":
                return self._personal()
            case "POST", "/api/ja/osoba":
                return self._choose(_fields(body), full=full)
            case "POST", "/api/ja/kdo-jsem":
                return self._describe(_fields(body))
            case _:
                return _error(404, "not_found", "Tohle tu není.")

    def _me(self) -> dict[str, object]:
        viewer = self._viewer
        account = self._account(viewer.person)
        return {
            "name": account["name"] if account is not None else "Zkušební účet",
            "salutation": None,
            "level": viewer.level.value,
            "admin": viewer.admin,
            "confidential": self._confidential,
            "contribute_about": True,
            "pending": 2 if viewer.admin else 0,
            "previous_visit": None,
            "has_person": viewer.person is not None,
            "person": viewer.person if viewer.level is Edition.VSE else None,
            "claim": self._claim,
        }

    def _personal(self) -> Reply:
        folder = self._release.personal(self._viewer.level)
        for name in (self._viewer.person, DEFAULT_PERSON):
            if name is not None and (folder / f"{name}.json").is_file():
                return Reply(200, (folder / f"{name}.json").read_bytes())
        return Reply(204)

    def _choose(self, fields: dict[str, object], *, full: bool) -> Reply:
        if "person" not in fields:
            return _bad()
        person = fields["person"]
        if person is not None:
            if not full:
                return _forbidden()
            if not isinstance(person, str):
                return _bad()
            if self._account(person) is None:
                return _error(400, "unknown_person", "Tuhle osobu v rodokmenu neznám.")
            if self._viewer.person not in (None, person):
                return _error(409, "has_person", "Už máš v rodokmenu svou kartu.")
            self._claim = None
        self._viewer = self._viewer._replace(person=person)
        return _json({"person": person})

    def _describe(self, fields: dict[str, object]) -> Reply:
        text = fields.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 200:
            return _bad()
        if self._viewer.person is not None:
            return _error(409, "has_person", "Už máš v rodokmenu svou kartu.")
        self._claim = text.strip()
        return Reply(204)

    def _of_full(self, method: str, path: str, headers: Mapping[str, str], body: bytes) -> Reply:
        match method, path:
            case "GET", "/api/osoby":
                return _json([a for a in self._accounts if a["id"] != self._viewer.person])
            case "GET", "/api/prispevky":
                return _json([_as_sent(s) for s in reversed(self._sent)])
            case "GET", "/api/otazky":
                done = {str(s["question"]) for s in self._sent if s["question"] and not s["not_relevant"]}
                return _json({"answered": sorted(done)})
            case "POST", "/api/odpoved":
                fields = _fields(body)
                return self._store("answer", fields) if isinstance(fields.get("question"), str) else _bad()
            case "POST", "/api/zprava":
                fields = _fields(body)
                text = fields.get("text")
                return self._store("message", fields) if text and isinstance(text, str) else _bad()
            case "POST", "/api/soubor":
                named = {k: unquote(headers.get(f"X-Rodokmen-{k.capitalize()}") or "") for k in _OF_FILE}
                return self._store("file", {**named, "question": named["question"] or None})
            case _:
                return _error(405, "method_not_allowed", "Tohle tu nejde.")

    def _store(self, kind: str, fields: Mapping[str, object]) -> Reply:
        about = fields.get("about")
        if about and self._account(about) is None:
            return _error(400, "unknown_person", "Tuhle osobu v rodokmenu neznám.")
        id = f"nahled-{len(self._sent) + 1}"
        said = {name: fields.get(name) or "" for name in ("text", "caption", "name")}
        self._sent.append(
            {
                "id": id,
                "at": clock.now().isoformat(timespec="seconds"),
                "kind": kind,
                "question": fields.get("question"),
                **said,
                "not_relevant": fields.get("not_relevant") is True,
                "confidential": bool(about),
            }
        )
        return _json({"id": id}, 201)


def _as_sent(sent: Mapping[str, object]) -> dict[str, object]:
    """What the sender gets back; of a confidential one only that it was sent."""
    if sent["confidential"]:
        return {
            **{k: sent[k] for k in ("id", "at", "kind")},
            "question": None,
            "text": "",
            "caption": "",
            "name": "",
            "confidential": True,
        }
    return {k: v for k, v in sent.items() if k != "not_relevant"}


class _Server(ThreadingHTTPServer):
    allow_reuse_address = SYSTEM.reuses_ports
    request_queue_size = 128  # a page asks for many files at once; the default 5 refuses some of them


def serve(site: Site, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """A server that waits for `serve_forever`; `port` 0 takes a free one."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self._answer(b"")

        def do_POST(self) -> None:
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or int(length) > _MAX_BODY:
                self._send(_error(413, "too_large", "Tohle je moc velké, nejde to poslat."))
                return
            self._answer(self.rfile.read(int(length)))

        def _answer(self, body: bytes) -> None:
            here = {f"{name}:{cast(tuple[str, int], self.server.server_address)[1]}" for name in (HOST, "localhost")}
            if self.headers.get("Host") not in here:
                self._send(Reply(421))
                return
            self._send(site.answer(self.command, self.path, dict(self.headers.items()), body))

        def _send(self, reply: Reply) -> None:
            self.close_connection = True
            self.send_response(reply.status)
            if reply.status != 204:
                self.send_header("Content-Type", reply.kind)
                self.send_header("Content-Length", str(len(reply.body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", _CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
            self.end_headers()
            self.wfile.write(reply.body)

        @override
        def log_message(self, format: str, *args: object) -> None:
            pass

    try:
        return _Server((HOST, port), Handler)
    except OSError as exc:
        raise RodokmenError("port_taken", f"Port {port} je obsazený.", "zvol jiný přes --port") from exc


def _kind(path: Path) -> str:
    known = {".js": "text/javascript", ".webp": "image/webp", ".wasm": "application/wasm"}
    kind = known.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"{kind}; charset=utf-8" if kind.startswith("text/") or kind == "application/json" else kind


def _fields(body: bytes) -> dict[str, object]:
    """Of a JSON object; empty for anything else."""
    try:
        value: object = json.loads(body)
    except ValueError:
        return {}
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _json(value: object, status: int = 200) -> Reply:
    return Reply(status, json.dumps(value, ensure_ascii=False).encode())


def _error(status: int, code: str, message: str) -> Reply:
    return _json({"error": code, "message": message}, status)


def _bad() -> Reply:
    return _error(400, "bad_request", "Tomuhle požadavku nerozumím.")


def _forbidden() -> Reply:
    return _error(403, "forbidden", "Na tohle nemáš přístup.")
