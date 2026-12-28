"""`http.client` and subprocesses of a script under `rodokmen brake run`, against a server on 127.0.0.1."""

import http.client
import json
import socket
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager, suppress
from datetime import date
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.net.brake import Brake, Stopped, reset_process_state
from rodokmen.net.cache import ImageCache
from rodokmen.net.client import Client, UrllibTransport
from rodokmen.net.clock import FakeClock
from rodokmen.net.rules import Access, Rules, SiteRule
from rodokmen.net.script_guard import Gate, install_script_guards
from rodokmen.net.state import BrakeState, StateStore
from rodokmen.project import init_project
from tests.net.webserver import JPG, ArchiveServer, running

START = 1_800_000_000.0


@pytest.fixture
def server() -> Generator[ArchiveServer]:
    with running() as archive:
        yield archive


@pytest.fixture
def gate(tmp_path: Path) -> Gate:
    site = SiteRule(
        suffix="127.0.0.1",
        name="Test",
        access=Access.SCRIPT,
        request_s=4,
        image_s=1,
        suffix_group=True,
        script_paths=r"/(?!banned)",
        message="Tady jen prohlížeč.",
        ban_text="slow",
        checked=date(2026, 12, 22),
    )
    rules = Rules(free=("localhost",), image_pattern=r"\.jpg", sites=(site,), licences_403=())
    clock = FakeClock(START)
    (tmp_path / "state").mkdir()
    init_project(tmp_path / "project", "Test")
    return Gate(rules, Brake(rules, StateStore(tmp_path / "state"), clock), tmp_path / "project", clock)


@pytest.fixture
def images(tmp_path: Path) -> ImageCache:
    return ImageCache(tmp_path / "images", 1024**3)


@pytest.fixture(autouse=True)
def guarded(gate: Gate, images: ImageCache) -> Generator[None]:
    undo = install_script_guards(gate, images)
    yield
    undo()


@pytest.fixture
def clock(gate: Gate) -> FakeClock:
    assert isinstance(gate.clock, FakeClock)
    return gate.clock


def state(tmp_path: Path) -> BrakeState:
    return BrakeState.model_validate(json.loads((tmp_path / "state" / "127.0.0.1.json").read_text(encoding="utf-8")))


def logged(gate: Gate) -> list[str]:
    assert gate.root is not None
    files = sorted((gate.root / "log").rglob("*.jsonl"))
    return [json.loads(line)["url"] for file in files for line in file.read_text(encoding="utf-8").splitlines()]


def read(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=5) as answer:
        return answer.read()


def test_urllib_is_braked_and_logged(server: ArchiveServer, clock: FakeClock, gate: Gate) -> None:
    assert b"name" in read(server.url("/json"))
    assert clock.slept == []
    read(server.url("/json"))
    assert clock.slept == [4]
    assert logged(gate) == [server.url("/json")] * 2


def test_every_redirect_is_braked(server: ArchiveServer, clock: FakeClock) -> None:
    assert b"name" in read(server.url("/redirect"))
    assert server.paths == ["/redirect", "/json"] and clock.slept == [4]


def test_free_host_is_left_alone(server: ArchiveServer, clock: FakeClock, gate: Gate, tmp_path: Path) -> None:
    for _ in range(3):
        read(server.url("/json").replace("127.0.0.1", "localhost"))
    assert clock.slept == [] and logged(gate) == [] and not list((tmp_path / "state").glob("*.json"))


def test_refusal_stops_the_site(server: ArchiveServer, tmp_path: Path) -> None:
    with pytest.raises(Stopped):
        read(server.url("/429"))
    assert state(tmp_path).reason == "HTTP 429"
    with pytest.raises(Stopped):
        read(server.url("/json"))
    assert server.paths == ["/429"]


def test_404_is_an_ordinary_answer(server: ArchiveServer) -> None:
    with pytest.raises(urllib.error.HTTPError):
        read(server.url("/missing"))
    read(server.url("/json"))


def test_banned_path_is_not_asked(server: ArchiveServer, gate: Gate, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(Stopped):
        read(server.url("/banned/x"))
    assert "Tady jen prohlížeč." in capsys.readouterr().err
    with pytest.raises(RodokmenError):  # the server could read it as /banned
        read(server.url("/json/../banned"))
    assert server.paths == [] and logged(gate) == []


def test_absolute_address_for_a_proxy_is_judged_by_its_own_host(server: ArchiveServer, clock: FakeClock) -> None:
    conn = http.client.HTTPConnection("localhost", server.server_port, timeout=5)
    with pytest.raises(Stopped):
        conn.request("GET", "http://127.0.0.1/banned")
    conn.request("GET", "/json?next=http://127.0.0.1/banned")  # only a parameter
    assert conn.getresponse().status == 404
    conn.close()


def test_image_comes_from_the_cache_next_time(
    server: ArchiveServer, clock: FakeClock, gate: Gate, tmp_path: Path
) -> None:
    assert read(server.url("/image.jpg")) == JPG
    with urllib.request.urlopen(server.url("/image.jpg"), timeout=5) as answer:
        assert answer.status == 200 and answer.headers["Content-Type"] == "image/jpeg"
        assert answer.headers["Content-Length"] == str(len(JPG)) and answer.read() == JPG
    assert server.paths == ["/image.jpg"] and clock.slept == [] and logged(gate) == []
    assert (state(tmp_path).downloaded, state(tmp_path).from_cache) == (1, 1)


def test_one_connection_for_several_requests(server: ArchiveServer, clock: FakeClock) -> None:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    for path, body in (("/image.jpg", JPG), ("/image.jpg", JPG), ("/chunked", b"first second")):
        conn.request("GET", path, headers={"X-Test": "1"})
        assert conn.getresponse().read() == body
    conn.close()
    assert server.paths == ["/image.jpg", "/chunked"]


def test_page_checked_for_a_ban_text_is_returned_whole(server: ArchiveServer, tmp_path: Path) -> None:
    assert read(server.url("/html")) == b"<p>fine</p>"
    with urllib.request.urlopen(server.url("/html-chunked"), timeout=5) as answer:
        assert "Transfer-Encoding" not in answer.headers and answer.headers["Content-Length"] == "6"
        assert answer.read() == b"first "
    with pytest.raises(Stopped):
        read(server.url("/html-ban"))
    assert state(tmp_path).reason == "stránka hlásí zablokování"


@pytest.mark.parametrize("path", ["/no-answer", "/hang"])
def test_three_failures_stop_the_site(server: ArchiveServer, tmp_path: Path, path: str) -> None:
    for _ in range(2):
        with pytest.raises(OSError):
            urllib.request.urlopen(server.url(path), timeout=0.05)
    with pytest.raises(Stopped):
        urllib.request.urlopen(server.url(path), timeout=0.05)
    assert "3 nepovedená spojení" in (state(tmp_path).reason or "")


def test_failures_of_separate_scripts_add_up(server: ArchiveServer) -> None:
    for _ in range(2):
        with pytest.raises(OSError):
            read(server.url("/no-answer"))
        reset_process_state()  # the next script is a new process
    with pytest.raises(Stopped):
        read(server.url("/no-answer"))


def test_image_broken_after_its_headers_is_a_failure(server: ArchiveServer) -> None:
    for _ in range(2):
        with pytest.raises(OSError):
            urllib.request.urlopen(server.url("/hang-in-body.jpg"), timeout=0.05)
    with pytest.raises(Stopped):
        urllib.request.urlopen(server.url("/hang-in-body.jpg"), timeout=0.05)


def test_refused_connection_counts_too(tmp_path: Path) -> None:
    with running() as closed:
        url = closed.url("/json")
    for _ in range(2):
        with pytest.raises(OSError):
            read(url)
    with pytest.raises(Stopped):
        read(url)


@contextmanager
def closing_server() -> Generator[tuple[int, list[int]]]:
    """Accepts and closes at once: TLS breaks during the handshake. Gives the port and the accepted connections."""
    accepted: list[int] = []
    with socket.create_server(("127.0.0.1", 0)) as listener:

        def serve() -> None:
            with suppress(OSError):
                while True:
                    conn, _ = listener.accept()
                    accepted.append(1)
                    conn.recv(1)
                    conn.close()

        threading.Thread(target=serve, daemon=True).start()
        yield listener.getsockname()[1], accepted


def test_broken_tls_handshake_counts_once_per_attempt(tmp_path: Path) -> None:
    with closing_server() as (port, accepted):
        for _ in range(2):
            with pytest.raises(OSError):
                read(f"https://127.0.0.1:{port}/json")
        with pytest.raises(Stopped):
            read(f"https://127.0.0.1:{port}/json")
        assert len(accepted) == 3
    assert "3 nepovedená spojení" in (state(tmp_path).reason or "")


def test_refused_connection_over_tls_counts_once(tmp_path: Path) -> None:
    with running() as closed:
        url = closed.url("/json", "https")
    for _ in range(2):
        with pytest.raises(OSError):
            read(url)
    with pytest.raises(Stopped):
        read(url)


def test_bad_certificate_is_not_a_failed_connection(tmp_path: Path) -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(Path(__file__).parent / "fixtures" / "tls" / "server.pem")
    with running(context) as server:
        for _ in range(4):
            with pytest.raises(urllib.error.URLError):
                read(server.url("/json", "https"))
    assert state(tmp_path).stop is None


def test_client_is_not_braked_twice(server: ArchiveServer, gate: Gate, images: ImageCache, clock: FakeClock) -> None:
    client = Client(gate.rules, gate.brake, images, UrllibTransport(gate.rules), gate.root, clock)
    assert client.get(server.url("/json")).status == 200
    assert clock.slept == [] and logged(gate) == [server.url("/json")]
    client.get(server.url("/json"))
    assert clock.slept == [4]


def test_undo_restores_everything(gate: Gate, images: ImageCache) -> None:
    names = ("putrequest", "putheader", "endheaders", "send", "connect", "getresponse")
    before = [vars(http.client.HTTPConnection)[name] for name in names] + [vars(subprocess.Popen)["__init__"]]
    install_script_guards(gate, images)()
    after = [vars(http.client.HTTPConnection)[name] for name in names] + [vars(subprocess.Popen)["__init__"]]
    assert before == after


# --- subprocesses; the brake inside them is replaced by a fake, so that nothing can reach the network ---


@pytest.fixture
def echo(monkeypatch: pytest.MonkeyPatch) -> None:
    code = "import sys; print(*sys.argv[1:], sep='|')"
    monkeypatch.setattr("rodokmen.net.wrap.BRAKE_COMMAND", (sys.executable, "-c", code))


@pytest.mark.usefixtures("echo")
def test_subprocesses_go_through_the_brake() -> None:
    def out(args: list[str], *, executable: str | None = None) -> str:
        return subprocess.run(args, executable=executable, capture_output=True, text=True, check=True).stdout.strip()

    assert out(["curl", "-s", "http://archiv.invalid/"]) == "curl|-s|http://archiv.invalid/"
    assert out(["bash", "-c", "echo real"]) == "bash|-c|echo real"
    assert out([sys.executable, "-I", "x.py", "a"]) == "run|x.py|a"
    assert out(["name", "-c", "echo real"], executable="/bin/bash") == "bash|-c|echo real"
    assert out(["cmd", "/c", "echo real"] if sys.platform == "win32" else ["echo", "real"]) == "real"
    assert subprocess.check_output("echo real", shell=True, text=True) == "real\n"


@pytest.mark.parametrize(
    "env",
    [{}, {"PATH": "/usr/bin:/bin"}, {b"PATH": b"/usr/bin:/bin"}],
    ids=["no-path", "own-path", "bytes"],
)
def test_subprocess_with_its_own_environment_gets_the_braked_curl(
    env: dict[str, str] | dict[bytes, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "shared"))
    reset_process_state()
    ask = 'command -v curl; echo "$RODOKMEN_BRAKE_STATE"'
    if sys.platform == "win32":
        ask = "(for %i in (curl.exe) do @echo %~$PATH:i)& echo %RODOKMEN_BRAKE_STATE%"
    curl, stav = subprocess.check_output(ask, shell=True, text=True, env=env).splitlines()
    assert Path(curl).parent.parent == tmp_path / "shared" and Path(curl).parent.name.startswith("shell-")
    assert stav == str(tmp_path / "shared")
