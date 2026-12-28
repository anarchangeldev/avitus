import json
import re
import sys
import time
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.cli_run import run_command
from rodokmen.commands.brake import (
    run_brake_release,
    run_brake_status,
    run_brake_stop,
    run_brake_unblock,
    run_brake_wait,
)
from rodokmen.commands.cache import run_cache_status
from rodokmen.errors import RodokmenError
from rodokmen.net.clock import FakeClock
from rodokmen.net.state import BrakeState, StateStore
from rodokmen.output import Output
from rodokmen.research.current import SESSION_ENV
from tests.rights import deny

START = datetime(2026, 12, 20, 10, 0, tzinfo=UTC).timestamp()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(START)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "state"
    path.mkdir()
    return path


@pytest.fixture
def store(folder: Path) -> StateStore:
    return StateStore(folder)


@pytest.fixture
def outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A working folder with no project at or above it."""
    path = tmp_path / "outside"
    path.mkdir()
    monkeypatch.chdir(path)
    return path


def project(path: Path, extra: str = "") -> Path:
    path.mkdir(exist_ok=True)
    (path / "rodokmen.toml").write_text(f'data_format = 1\nname = "Test"\n{extra}', encoding="utf-8")
    return path


def logged_urls(root: Path) -> list[str]:
    return [
        json.loads(line)["url"]
        for file in sorted((root / "log").rglob("*.jsonl"))
        for line in file.read_text(encoding="utf-8").splitlines()
    ]


def run(fn: Callable[[], Output], capsys: pytest.CaptureFixture[str], *, text: bool = False) -> tuple[int, str]:
    code = run_command(fn, text=text)
    return code, capsys.readouterr().out


def keys(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.glob("*.json"))


# --- status ---


def test_status_without_stops(
    outside: Path, store: StateStore, clock: FakeClock, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(lambda: run_brake_status(outside, clock=clock, store=store), capsys, text=True)
    lines = out.splitlines()
    assert code == 0
    assert lines[0].startswith("Limity: dotaz 1 za 2 s, obrázek 1 za 0.1 s, stránka v prohlížeči 1 za 10 s; zvlášť: ")
    assert "mza.cz 4/4 s (prohlížeč 15 s)" in lines[0] and "archives.cz 4/0.3 s," in lines[0]
    assert "familysearch.org" not in lines[0]
    assert lines[1].startswith("Skripty nepovolují: ") and "soapraha.cz" in lines[1]
    assert lines[1].endswith("(jen prohlížeč; u MZA skriptem hledání knih, viz rodokmen brake --help)")
    assert lines[2] == "Prohlížeč: hook není zapnutý, před každou stránkou archivu volej rodokmen brake wait WEB."
    assert lines[3] == f"Stav: {folder}"
    assert lines[4:] == ["  žádný web není zastavený"]


def test_status_lists_stops_refusals_and_images(
    outside: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    with store.locked("mza.cz") as h:
        h.save(BrakeState(stop=START + 1800, reason="HTTP 429", when="2026-12-20 10:00", refusals=(START,), order=1))
    with store.locked("portafontium.eu") as h:
        h.save(BrakeState(refusals=(START - 60,), downloaded=1, downloaded_mb=12, counted_since="2026-12-02"))
    with store.locked("ndk.cz") as h:
        h.save(BrakeState(from_cache=3, saved_mb=2.5, downloaded=1, downloaded_mb=1, counted_since="2026-12-01"))

    _, out = run(lambda: run_brake_status(outside, clock=clock, store=store), capsys, text=True)

    assert out.splitlines()[4:] == [
        "  ZASTAVENO mza.cz do 10:30 – HTTP 429 (od 2026-12-20 10:00, 1. odmítnutí za 24 h)",
        "  portafontium.eu: odmítnutí za 24 h 1 (poslední 09:59), další stopka by trvala 2 h",
        "Mezipaměť obrázků (rodokmen cache status), počítáno od 2026-12-01:",
        "  ndk.cz: z archivu 1× (1.0 MB), z disku 3× (2.5 MB) – ušetřeno 75 % stažení",
        "  portafontium.eu: z archivu 1× (12 MB), z disku 0× (0.0 MB) – ušetřeno 0 % stažení",
        "  celkem: z archivu 2× (13 MB), z disku 3× (2.5 MB) – ušetřeno 60 % stažení",
    ]


def test_status_names_an_unreadable_state(
    outside: Path, store: StateStore, clock: FakeClock, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "mza.cz.json").mkdir()
    code, out = run(lambda: run_brake_status(outside, clock=clock, store=store), capsys, text=True)
    assert code == 0
    [line] = out.splitlines()[4:]  # the reason is in the words of the system
    assert re.fullmatch(r"  NEJDE PŘEČÍST mza\.cz \(.+\) – web může být zastavený", line)
    assert run_command(partial(run_cache_status, outside, clock=clock, store=store), text=True) == 0
    assert "NEJDE PŘEČÍST mza.cz" in capsys.readouterr().err


def test_commands_obey_a_stop_they_can_only_read(
    cli: Callable[[list[str]], Result], outside: Path, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (folder / "ndk.cz.json").write_text(json.dumps({"stop": time.time() + 60, "duvod": "HTTP 429"}), encoding="utf-8")
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(folder))
    deny(folder, 0o500)
    try:
        waited = cli(["brake", "wait", "ndk.cz"])
        status = cli(["brake", "status"])
    finally:
        folder.chmod(0o700)
    assert waited.exit_code == 3 and "HTTP 429" in json.loads(waited.stdout)["message"]
    assert [site["site"] for site in json.loads(status.stdout)["stopped"]] == ["ndk.cz"]
    assert (waited.stderr + status.stderr).count("nejde zapisovat") == 1


def test_status_json_is_the_brake_status(cli: Callable[[list[str]], Result], outside: Path) -> None:
    r = cli(["brake", "status"])
    data = json.loads(r.stdout)
    assert r.exit_code == 0
    assert data["stopped"] == [] and data["request_s"] == 2 and data["state_dir"].endswith("rodokmen_slusne")


def test_status_shows_a_browser_limit_of_its_own(
    tmp_path: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path / "p", '[archives."ndk.cz"]\nbrowser_s = 30.0\n')
    _, out = run(partial(run_brake_status, root, clock=clock, store=store), capsys, text=True)
    assert "ndk.cz 2/0.1 s (prohlížeč 30 s)" in out.splitlines()[0]


@pytest.mark.parametrize(("extra", "state"), [({}, "unsafe"), ({"onFailure": "block"}, "on")])
def test_status_tells_whether_the_browser_hook_is_on(
    tmp_path: Path, store: StateStore, clock: FakeClock, extra: dict[str, str], state: str
) -> None:
    root = project(tmp_path / "p")
    hook = {"type": "command", "command": "rodokmen brake guard --browser", "timeout": 60} | extra
    (root / ".claude").mkdir()
    settings = {"hooks": {"PreToolUse": [{"matcher": "x", "hooks": [hook]}]}}
    (root / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    assert run_brake_status(root, clock=clock, store=store).browser_hook == state


def test_status_tells_what_the_project_set(
    tmp_path: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path / "p", '[brake]\nbrowser_s = 6\n[archives."ndk.cz"]\nstops_s = [1800, 3600, 14400]\n')
    _, out = run(partial(run_brake_status, root, clock=clock, store=store), capsys, text=True)
    lines = out.splitlines()
    assert "stránka v prohlížeči 1 za 6 s" in lines[0]
    assert lines[1] == "Z rodokmen.toml: společně browser_s 6; ndk.cz stops_s 1800/3600/14400. Ostatní z aplikace."
    assert lines[2].startswith("Místo společné hodnoty platí vlastní nebo nejnižší povolená: ")
    assert "archives.cz browser_s 10" in lines[2] and "mza.cz browser_s 15" in lines[2] and "ndk.cz" not in lines[2]


# --- stop and unblock ---


def test_stop_ends_with_code_3_and_writes_the_state(
    outside: Path, store: StateStore, clock: FakeClock, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(
        lambda: run_brake_stop(outside, "ebadatelna.soapraha.cz", ["HTTP", "403"], clock=clock, store=store), capsys
    )
    assert code == 3 and json.loads(out)["error"] == "stopped"
    assert keys(folder) == ["ebadatelna.soapraha.cz.json"]
    with store.locked("ebadatelna.soapraha.cz") as h:
        assert h.state.reason == "ručně: HTTP 403" and h.state.stop == START + 1800


@pytest.mark.parametrize(
    "address",
    [
        "www.mza.cz",
        "WWW.MZA.CZ.",
        "www.mza.cz:443/x",
        "www.mza.cz/actapublica?a=//b",
        "https://www.mza.cz:443/x",
        "//www.mza.cz/x",
        "http:/www.mza.cz",
        "  www.mza.cz  ",
    ],
)
def test_every_form_of_an_address_stops_the_group(
    address: str,
    outside: Path,
    store: StateStore,
    clock: FakeClock,
    folder: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, _ = run(lambda: run_brake_stop(outside, address, [], clock=clock, store=store), capsys)
    assert code == 3 and keys(folder) == ["mza.cz.json"]
    with store.locked("mza.cz") as h:
        assert h.state.reason == "ručně: archiv odmítl prohlížeč"


@pytest.mark.parametrize("address", ["", "   ", "/x", "https://", "mza", "a b.cz", "www.mza.cz:abc", "[::1", "a..cz"])
def test_nonsense_is_refused(
    address: str,
    outside: Path,
    store: StateStore,
    clock: FakeClock,
    folder: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for fn in (
        lambda: run_brake_stop(outside, address, [], clock=clock, store=store),
        lambda: run_brake_wait(outside, address, clock=clock, store=store),
        lambda: run_brake_unblock(outside, address, clock=clock, store=store),
    ):
        code, out = run(fn, capsys)
        assert code == 2 and json.loads(out)["error"] == "usage"
    assert keys(folder) == []


def test_stop_names_the_hosts_it_does_not_cover(
    outside: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    def said(web: str) -> str:
        assert run_command(partial(run_brake_stop, outside, web, [], clock=clock, store=store), text=False) == 3
        out, err = capsys.readouterr()
        assert json.loads(out)["error"] == "stopped"
        return err

    err = said("matricula-online.eu")
    assert "platí jen pro matricula-online.eu" in err
    for host in ("data.matricula-online.eu", "img.data.matricula-online.eu"):
        assert f"rodokmen brake stop {host}\n" in err
    err = said("https://img.data.matricula-online.eu/x")
    assert "rodokmen brake stop data.matricula-online.eu\n" in err
    assert "brake stop img." not in err and "brake stop matricula" not in err  # itself, and one already stopped
    assert "platí jen pro" not in said("www.mza.cz")  # one stop for all its hosts
    with store.locked("www.ndk.cz") as h:
        h.save(BrakeState(downloaded=1))
    assert "rodokmen brake stop www.ndk.cz\n" in said("kramerius.ndk.cz")  # known only from the state
    assert "platí jen pro" not in said("neznamy.example.org")


def test_second_stop_keeps_the_first(
    outside: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    run(lambda: run_brake_stop(outside, "mza.cz", ["první"], clock=clock, store=store), capsys)
    clock.advance(60)
    code, _ = run(lambda: run_brake_stop(outside, "mza.cz", ["druhé"], clock=clock, store=store), capsys)
    assert code == 3
    with store.locked("mza.cz") as h:
        assert h.state.reason == "ručně: první" and h.state.stop == START + 1800


@pytest.mark.parametrize("address", ["localhost", "http://127.0.0.1:8000/x", "[::1]"])
def test_stop_of_an_unbraked_host(
    address: str, outside: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(lambda: run_brake_stop(outside, address, [], clock=clock, store=store), capsys)
    assert code == 2 and json.loads(out)["error"] == "not_braked"


def test_unblock(outside: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]) -> None:
    for site in ("mza.cz", "ndk.cz"):
        run(partial(run_brake_stop, outside, site, [], clock=clock, store=store), capsys)

    code, out = run(lambda: run_brake_unblock(outside, "https://www.mza.cz/x", clock=clock, store=store), capsys)
    assert code == 0 and json.loads(out) == {"unblocked": ["mza.cz"]}
    _, out = run(lambda: run_brake_unblock(outside, None, clock=clock, store=store), capsys, text=True)
    assert out == "odblokováno: ndk.cz\n"
    _, out = run(lambda: run_brake_unblock(outside, None, clock=clock, store=store), capsys, text=True)
    assert out == "nic k odblokování\n"


def test_unblock_takes_the_name_status_shows(
    outside: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    with store.locked("mza") as h:  # the old brake accepts any host, also one this command would refuse
        h.save(BrakeState(stop=START + 1800))
    _, out = run(lambda: run_brake_unblock(outside, "mza", clock=clock, store=store), capsys)
    assert json.loads(out) == {"unblocked": ["mza"]}


# --- wait ---


@pytest.mark.parametrize(("host", "site", "spacing"), [("ndk.cz", "ndk.cz", 10), ("www.mza.cz", "mza.cz", 15)])
def test_wait_spaces_browser_pages(
    host: str,
    site: str,
    spacing: float,
    outside: Path,
    store: StateStore,
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    waited: list[object] = []
    for _ in range(2):
        code, out = run(lambda: run_brake_wait(outside, host, clock=clock, store=store), capsys)
        assert code == 0
        waited.append(json.loads(out))
    assert waited == [{"site": site, "waited_s": 0}, {"site": site, "waited_s": spacing}]
    assert clock.slept == [spacing]


def test_wait_for_za_opava_takes_browser_s_of_the_rule(
    tmp_path: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path / "p", '[archives."archives.cz"]\nbrowser_s = 25.0\n')
    for _ in range(2):
        run(lambda: run_brake_wait(root, "digi.archives.cz", clock=clock, store=store), capsys)
    assert clock.slept == [25]


def test_wait_logs_the_address(
    tmp_path: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path / "p")
    for address in ("Digi.Archives.cz", "digi.archives.cz/da/x?a=1", "http://digi.archives.cz/y", "localhost"):
        run(partial(run_brake_wait, root, address, clock=clock, store=store), capsys)
    assert logged_urls(root) == [
        "https://digi.archives.cz/",
        "https://digi.archives.cz/da/x?a=1",
        "http://digi.archives.cz/y",
    ]


def test_wait_for_an_unbraked_host_returns_at_once(
    outside: Path, store: StateStore, clock: FakeClock, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for _ in range(2):
        code, out = run(lambda: run_brake_wait(outside, "http://localhost:8000", clock=clock, store=store), capsys)
        assert code == 0 and json.loads(out) == {"site": "localhost", "waited_s": 0}
    assert clock.slept == [] and keys(folder) == []


def test_wait_on_a_stopped_site(
    tmp_path: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path / "p")
    run(lambda: run_brake_stop(root, "ndk.cz", [], clock=clock, store=store), capsys)
    code, out = run(lambda: run_brake_wait(root, "ndk.cz", clock=clock, store=store), capsys)
    assert code == 3 and json.loads(out)["error"] == "stopped"
    assert clock.slept == [] and logged_urls(root) == []


class Reader:
    """Opens pages of one archive in the browser, as sessions of Claude Code do."""

    def __init__(self, root: Path, store: StateStore, clock: FakeClock, patch: pytest.MonkeyPatch) -> None:
        self._root, self._store, self._clock, self._patch = root, store, clock, patch

    def page(self, session: str | None, web: str = "ndk.cz") -> str:
        """`ok`, or the code of the error."""
        return self._as(session, lambda: run_brake_wait(self._root, web, clock=self._clock, store=self._store))

    def release(self, session: str | None, web: str = "ndk.cz") -> str:
        return self._as(session, lambda: run_brake_release(self._root, web, clock=self._clock, store=self._store))

    def _as(self, session: str | None, command: Callable[[], Output]) -> str:
        if session is None:
            self._patch.delenv(SESSION_ENV, raising=False)
        else:
            self._patch.setenv(SESSION_ENV, session)
        try:
            command()
        except RodokmenError as exc:
            self.message = f"{exc.message} {exc.hint}"
            return exc.code
        return "ok"


@pytest.fixture
def reader(outside: Path, store: StateStore, clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> Reader:
    return Reader(outside, store, clock, monkeypatch)


def test_an_archive_is_read_by_one_session(reader: Reader, clock: FakeClock) -> None:
    assert reader.page("anna-1234567") == "ok"
    before = clock.now()
    assert reader.page("jana-1234567") == "being_read"
    assert "anna-123" in reader.message and "10:00" in reader.message and "10:20" in reader.message
    assert clock.now() == before  # refused at once, without a slot
    assert reader.page("jana-1234567", "www.mza.cz") == "ok"  # another archive is free


def test_every_page_holds_the_archive_again(reader: Reader, clock: FakeClock) -> None:
    for _ in range(4):
        assert reader.page("anna") == "ok"
        clock.sleep(900)
        assert reader.page("jana") == "being_read"
    clock.sleep(400)
    assert reader.page("jana") == "ok"
    assert reader.page("anna") == "being_read"  # and the first one gets to know it


def test_a_released_archive_is_free_at_once(reader: Reader) -> None:
    reader.page("anna")
    assert reader.release("jana") == "ok"  # not hers, nothing happens
    assert reader.page("jana") == "being_read"
    assert reader.release("anna") == "ok"
    assert reader.page("jana") == "ok"


def test_a_person_in_the_terminal_reads_as_before(reader: Reader) -> None:
    assert reader.page(None) == "ok"
    assert reader.page("anna") == "ok"
    assert reader.page(None) == "ok"


def test_a_refused_page_is_not_counted_for_the_day(reader: Reader, store: StateStore) -> None:
    reader.page("anna", "www.mza.cz")
    reader.page("jana", "www.mza.cz")
    assert store.views("mza.cz", "2026-12-20") == 1


def test_wait_refuses_a_forbidden_site(
    tmp_path: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path / "p")
    code, out = run(lambda: run_brake_wait(root, "actapublica.eu", clock=clock, store=store), capsys)
    assert code == 3 and json.loads(out)["error"] == "stopped" and logged_urls(root) == []


BROKEN_CONFIGS: dict[str, Callable[[Path], object]] = {
    "invalid_toml": lambda config: config.write_text("nonsense = ", encoding="utf-8"),
    "other_data_format": lambda config: config.write_text('data_format = 2\nname = "Test"\n', encoding="utf-8"),
    "looser_than_packaged": lambda config: config.write_text(
        'data_format = 1\nname = "Test"\n[archives."mza.cz"]\nrequest_s = 1.0\n', encoding="utf-8"
    ),
    "not_utf8": lambda config: config.write_bytes(b'data_format = 1\nname = "\xe8"\n'),
    "unreadable": deny,
}


@pytest.fixture(params=list(BROKEN_CONFIGS))
def broken(request: pytest.FixtureRequest, tmp_path: Path) -> Generator[Path]:
    root = project(tmp_path / "p")
    config = root / "rodokmen.toml"
    BROKEN_CONFIGS[request.param](config)
    yield root
    config.chmod(0o644)


WARNING = "vlastní nastavení webů z projektu se neberou v úvahu"


def test_stop_is_written_despite_a_broken_config(
    broken: Path, store: StateStore, clock: FakeClock, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run_command(partial(run_brake_stop, broken, "www.mza.cz", [], clock=clock, store=store), text=False)
    out, err = capsys.readouterr()
    assert code == 3 and json.loads(out)["error"] == "stopped"
    assert keys(folder) == ["mza.cz.json"]
    assert WARNING in err


@pytest.mark.parametrize("command", [run_brake_status, run_cache_status])
def test_status_works_despite_a_broken_config(
    command: Callable[..., Output],
    broken: Path,
    store: StateStore,
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = run_command(partial(command, broken, clock=clock, store=store), text=False)
    out, err = capsys.readouterr()
    assert code == 0 and "error" not in json.loads(out)
    assert WARNING in err


@pytest.mark.parametrize(
    "command",
    [partial(run_brake_wait, web="mza.cz"), partial(run_brake_unblock, web=None)],
    ids=["wait", "unblock"],
)
def test_wait_and_unblock_fail_on_a_broken_config(
    command: Callable[..., Output],
    broken: Path,
    store: StateStore,
    clock: FakeClock,
    folder: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out = run(partial(command, broken, clock=clock, store=store), capsys)
    assert code != 0 and "error" in json.loads(out)
    assert keys(folder) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows deletes no folder that somebody works in")
def test_stop_in_a_deleted_working_folder(
    cli: Callable[[list[str]], Result], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    r = cli(["brake", "stop", "ndk.cz"])
    assert r.exit_code == 3 and json.loads(r.stdout)["error"] == "stopped"
    assert cli(["brake", "status"]).exit_code == 0
    assert cli(["cache", "status"]).exit_code == 0


@pytest.mark.parametrize(
    ("address", "url"),
    [
        ("user:secret@ndk.cz/x", "https://ndk.cz/x"),
        ("https://user:secret@NDK.cz./x?a=1#p2", "https://ndk.cz/x?a=1#p2"),
        ("ndk.cz:8443/x", "https://ndk.cz:8443/x"),
        ("HTTP://ndk.cz:8080", "http://ndk.cz:8080/"),
        ("ndk.cz/a b?q=c d", "https://ndk.cz/a%20b?q=c%20d"),
        ("https://ndk.cz/a%20b c", "https://ndk.cz/a%20b%20c"),
        ("[2001:db8::1]:8080/x", "https://[2001:db8::1]:8080/x"),
    ],
)
def test_logged_address(
    address: str, url: str, tmp_path: Path, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path / "p")
    code, _ = run(partial(run_brake_wait, root, address, clock=clock, store=store), capsys)
    assert code == 0 and logged_urls(root) == [url]


# --- cache ---


def test_cache_status(
    outside: Path,
    tmp_path: Path,
    store: StateStore,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    images = tmp_path / "images"
    (images / "web").mkdir(parents=True)
    (images / "web" / "a.jpg").write_bytes(b"x" * (1024**2))
    monkeypatch.setenv("RODOKMEN_SNIMKY", str(images))
    with store.locked("ndk.cz") as h:
        h.save(BrakeState(from_cache=1, saved_mb=1, downloaded=1, downloaded_mb=1, counted_since="2026-12-01"))

    _, out = run(lambda: run_cache_status(outside, clock=clock, store=store), capsys, text=True)
    assert out.splitlines() == [
        f"{images}: 1 souborů, 1 MB z 5 GB (nejdéle nepoužité se nad limitem mažou samy)",
        "Mezipaměť obrázků (rodokmen cache status), počítáno od 2026-12-01:",
        "  ndk.cz: z archivu 1× (1.0 MB), z disku 1× (1.0 MB) – ušetřeno 50 % stažení",
    ]
    _, out = run(lambda: run_cache_status(outside, clock=clock, store=store), capsys)
    data = json.loads(out)
    assert (data["root"], data["files"], data["bytes"], data["limit"]) == (images.as_posix(), 1, 1024**2, 5 * 1024**3)
    assert [s["site"] for s in data["sites"]] == ["ndk.cz"]


# --- wiring ---


def test_commands_from_the_command_line(cli: Callable[[list[str]], Result], outside: Path) -> None:
    stopped = cli(["brake", "stop", "ndk.cz", "HTTP", "403"])
    assert stopped.exit_code == 3 and json.loads(stopped.stdout)["error"] == "stopped"
    assert "ručně: HTTP 403" in json.loads(stopped.stdout)["message"]
    assert json.loads(cli(["brake", "unblock", "ndk.cz"]).stdout) == {"unblocked": ["ndk.cz"]}
    assert json.loads(cli(["brake", "unblock"]).stdout) == {"unblocked": []}
    assert json.loads(cli(["brake", "wait", "localhost"]).stdout) == {"site": "localhost", "waited_s": 0}
    assert json.loads(cli(["cache", "status"]).stdout)["files"] == 0
