"""A web server on 127.0.0.1 with the ways an archive can answer, or fail to."""

import threading
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ssl import SSLContext

JPG = b"\xff\xd8\xff\xe0" + b"picture" * 20 + b"\xff\xd9"


class ArchiveServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.release = threading.Event()  # lets the hanging answers go
        self.paths: list[str] = []
        self.posted: list[bytes] = []

    def url(self, path: str, scheme: str = "http") -> str:
        return f"{scheme}://127.0.0.1:{self.server_port}{path}"

    def handle_error(self, request: object, client_address: object) -> None:
        pass  # a client that gave up is a part of the tests


class _Handler(BaseHTTPRequestHandler):
    @property
    def _archive(self) -> ArchiveServer:
        assert isinstance(self.server, ArchiveServer)
        return self.server

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        self._archive.posted.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.do_GET()

    def do_GET(self) -> None:
        self._archive.paths.append(self.path)
        match self.path:
            case "/json":
                self._answer(200, b'{"name": "\xc5\xa0"}', "application/json")
            case "/html":
                self._answer(200, b"<p>fine</p>", "text/html")
            case "/html-ban":
                self._answer(200, b"<p>slow down</p>", "text/html")
            case "/html-chunked":
                self._chunked(b"6\r\nfirst \r\n0\r\n\r\n", b"Content-Type: text/html\r\n")
            case "/image.jpg":
                self._answer(200, JPG, "image/jpeg")
            case "/no-length":
                self._answer(200, b"until the end", length=None)
            case "/short":
                self._answer(200, b"part", length=100)
            case "/short-429":
                self._answer(429, b"slow", length=100)
            case "/429":
                self._answer(429, b"slow down")
            case "/redirect":
                self._answer(302, b"", location="/json")
            case "/hang":
                self._archive.release.wait(10)
            case "/hang-in-body" | "/hang-in-body.jpg":
                self._answer(200, b"part", length=100)
                self._archive.release.wait(10)
            case "/hang-in-429":
                self._answer(429, b"part", length=100)
                self._archive.release.wait(10)
            case "/chunked":
                self._chunked(b"6\r\nfirst \r\n6\r\nsecond\r\n0\r\n\r\n")
            case "/chunked-short":
                self._chunked(b"6\r\nfirst \r\n6\r\nsec")
            case "/no-answer":
                pass
            case "/garbage":
                self.wfile.write(b"this is not HTTP\r\n\r\n")
            case _:
                self._answer(404, b"missing")

    def _chunked(self, raw: bytes, headers: bytes = b"") -> None:
        self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n" + headers + b"\r\n" + raw)

    def _answer(
        self, status: int, body: bytes, kind: str = "text/plain", *, length: int | None = -1, location: str = ""
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if length is not None:
            self.send_header("Content-Length", str(len(body) if length < 0 else length))
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()


@contextmanager
def running(tls: SSLContext | None = None) -> Generator[ArchiveServer]:
    with ArchiveServer() as server:
        if tls is not None:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.release.set()
            server.shutdown()
            thread.join()
