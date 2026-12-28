from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from rodokmen.model.ids import SearchId
from rodokmen.model.log import LogEntry, NetworkLog
from rodokmen.net import netlog
from rodokmen.net.clock import FakeClock
from rodokmen.research.current import CURRENT_PATH, SEARCH_ENV, set_current_search
from rodokmen.storage.log import read_log
from tests.rights import deny

URL = "https://archive.example/record?id=1"
# 2026-12-31 23:30 UTC, in Prague already the next day
NEW_YEAR_EVE = datetime.fromisoformat("2026-12-31T23:30:00+00:00").timestamp()


@pytest.fixture(autouse=True)
def fresh_process() -> Generator[None]:
    netlog.reset_process_state()
    yield
    netlog.reset_process_state()


def entries(root: Path) -> list[LogEntry]:
    return list(read_log(root))


def test_logs_with_current_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_current_search(tmp_path, SearchId("hl-0007"))
    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))
    monkeypatch.setenv(SEARCH_ENV, "hl-0008")
    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))

    [from_file, from_env] = entries(tmp_path)
    assert isinstance(from_file, NetworkLog)
    assert (from_file.url, from_file.search) == (URL, SearchId("hl-0007"))
    assert from_env.search == SearchId("hl-0008")
    assert from_file.at == datetime.fromisoformat("2027-01-01T00:30:00+01:00")
    assert from_file.at.utcoffset() == timedelta(hours=1)
    assert (tmp_path / "log" / "2027-01-01.jsonl").is_file()


def test_logs_without_a_search(tmp_path: Path) -> None:
    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))

    [entry] = entries(tmp_path)
    assert entry.search is None


def test_no_project_no_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)

    netlog.log_network(None, URL, FakeClock(NEW_YEAR_EVE))

    assert list(tmp_path.iterdir()) == []
    assert capsys.readouterr() == ("", "")


def test_log_error_does_not_raise(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "log"
    folder.mkdir()
    deny(folder, 0o500)
    try:
        netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))
        netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))
    finally:
        folder.chmod(0o700)

    out, err = capsys.readouterr()
    assert out == ""
    assert err == "Deník síťových dotazů se nepodařilo zapsat (Permission denied), stahování pokračuje.\n"
    assert entries(tmp_path) == []


def test_odd_url_does_not_raise(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    netlog.log_network(tmp_path, "ftp://archive.example/a b", FakeClock(NEW_YEAR_EVE))

    assert capsys.readouterr().err.count("\n") == 1
    assert entries(tmp_path) == []


def test_damaged_current_search_still_logs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".rodokmen").mkdir()
    (tmp_path / CURRENT_PATH).write_text("junk\nsecond line\n")

    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))
    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))

    assert [e.search for e in entries(tmp_path)] == [None, None]
    err = capsys.readouterr().err
    assert err.startswith(f"Aktuální hledání se nepodařilo zjistit ({CURRENT_PATH}: ")
    assert err.endswith(f"Rada: smaž {CURRENT_PATH}\n") and err.count("\n") == 1


def test_each_kind_of_problem_is_printed_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / ".rodokmen").mkdir()
    (tmp_path / CURRENT_PATH).write_text("junk\n")
    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))
    (tmp_path / "log").rename(tmp_path / "old")
    (tmp_path / "log").write_text("a file where the folder should be")
    for _ in range(2):
        netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))

    search, log = capsys.readouterr().err.splitlines()
    assert search.startswith("Aktuální hledání") and log.startswith("Deník síťových dotazů")


def test_damaged_search_variable_still_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(SEARCH_ENV, "junk")

    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))

    [entry] = entries(tmp_path)
    assert entry.search is None
    assert SEARCH_ENV in capsys.readouterr().err


def test_unreadable_current_search_still_logs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / CURRENT_PATH).mkdir(parents=True)

    netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))

    [entry] = entries(tmp_path)
    assert entry.search is None
    assert capsys.readouterr().err.count("\n") == 1


def test_system_exit_is_not_swallowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def stop(root: Path) -> SearchId:
        raise SystemExit(3)

    monkeypatch.setattr(netlog, "current_search", stop)

    with pytest.raises(SystemExit):
        netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))


def test_error_printed_once_across_threads(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "log").write_text("a file where the folder should be")

    def log(_: int) -> None:
        netlog.log_network(tmp_path, URL, FakeClock(NEW_YEAR_EVE))

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(log, range(40)))

    assert capsys.readouterr().err.count("\n") == 1
