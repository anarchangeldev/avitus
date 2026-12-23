"""The client with the real transport, brake, state and cache against a server on 127.0.0.1."""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest

import rodokmen.net
from rodokmen.net.brake import Brake, Stopped
from rodokmen.net.cache import ImageCache
from rodokmen.net.client import Client, UrllibTransport
from rodokmen.net.clock import SystemClock
from rodokmen.net.rules import Access, Rules, SiteRule
from rodokmen.net.state import StateStore
from rodokmen.project import init_project
from tests.net.webserver import JPG, ArchiveServer, running


@pytest.fixture
def server() -> Generator[ArchiveServer]:
    with running() as archive:
        yield archive


@pytest.fixture
def client(tmp_path: Path) -> Client:
    site = SiteRule(
        suffix="127.0.0.1",
        name="Test",
        access=Access.SCRIPT,
        request_s=0.05,
        image_s=0.05,
        checked=date(2026, 12, 22),
    )
    rules = Rules(free=(), image_pattern=r"\.jpg", sites=(site,), licences_403=())
    clock = SystemClock()
    (tmp_path / "state").mkdir()
    brake = Brake(rules, StateStore(tmp_path / "state"), clock)
    return Client(rules, brake, ImageCache(tmp_path / "images", 1024**3), UrllibTransport(rules), None, clock)


def test_answers(client: Client, server: ArchiveServer) -> None:
    assert client.get(server.url("/json")).json_body() == {"name": "Š"}
    assert client.get(server.url("/nothing")).status == 404
    assert client.get(server.url("/no-length")).body == b"until the end"
    assert client.post_json(server.url("/json"), [1]).status == 200
    assert server.posted == [b"[1]"]


def test_redirect(client: Client, server: ArchiveServer) -> None:
    assert client.get(server.url("/redirect")).url == server.url("/json")
    assert server.paths == ["/redirect", "/json"]


def test_image_is_downloaded_once(client: Client, server: ArchiveServer) -> None:
    first, second = client.get(server.url("/image.jpg")), client.get(server.url("/image.jpg"))
    assert (first.body, second.body, second.from_cache) == (JPG, JPG, True)
    assert server.paths == ["/image.jpg"]


@pytest.mark.parametrize("path", ["/429", "/short-429"])
def test_429_is_written_to_the_state(client: Client, server: ArchiveServer, tmp_path: Path, path: str) -> None:
    with pytest.raises(Stopped):
        client.get(server.url(path))
    with pytest.raises(Stopped):
        client.get(server.url("/json"))
    assert server.paths == [path]
    [file] = (tmp_path / "state").glob("*.json")
    assert '"duvod": "HTTP 429"' in file.read_text(encoding="utf-8")


def test_short_bodies_stop_the_site(client: Client, server: ArchiveServer) -> None:
    for _ in range(2):
        with pytest.raises(Exception, match="neodpovídá"):
            client.get(server.url("/short"))
    with pytest.raises(Stopped):
        client.get(server.url("/short"))


def test_module_functions(server: ArchiveServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert rodokmen.net.get(server.url("/json"), timeout_s=5).status == 200
    assert rodokmen.net.post_json(server.url("/json"), {}).status == 200
    assert server.posted == [b"{}"]


def test_one_default_client_per_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(rodokmen.net.default_client) for _ in range(8)]
        outside = {id(job.result()) for job in jobs}
    assert len(outside) == 1
    init_project(tmp_path / "project", "Test")
    monkeypatch.chdir(tmp_path / "project")
    inside = rodokmen.net.default_client()
    assert id(inside) not in outside
    monkeypatch.chdir(tmp_path / "project" / "data")
    assert rodokmen.net.default_client() is inside
