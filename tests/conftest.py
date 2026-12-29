import contextlib
import functools
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Generator
from pathlib import Path

import pytest
import typer.testing
from typer.testing import CliRunner, Result

import rodokmen.net
from rodokmen.cli import app
from rodokmen.net import brake, cache, netlog, state
from rodokmen.research.current import SEARCH_ENV, SESSION_ENV
from rodokmen.storage import index
from rodokmen.system import SYSTEM
from rodokmen.system.base import System
from tests.project import Finished

if sys.platform == "win32":
    REAL_HOME = Path.home()
else:
    import pwd

    REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)  # HOME may lead elsewhere

# Compiled tests are kept even where Python is told not to: each of the workers translated all of them for 5 seconds.
sys.dont_write_bytecode = False
sys.pycache_prefix = str(Path(__file__).parents[1] / ".pytest_cache" / "pyc")

_NO_RIGHT_TO_LINK = 1314

_REAL_BROWSER_CACHES = tuple(
    str(REAL_HOME / base / name)
    for base, names in (
        ("Library/Caches", ("Google", "Microsoft Edge", "BraveSoftware", "Chromium")),
        (".cache", ("google-chrome", "microsoft-edge", "BraveSoftware", "chromium")),
    )
    for name in names
)


def _guard_browser_caches(event: str, args: tuple[object, ...]) -> None:
    """Fail loudly, whatever the code under test catches, before the real browser cache is listed or read."""
    if event in ("open", "os.scandir", "os.listdir") and args:
        path = str(args[0])  # may also be a descriptor
        if path.startswith(_REAL_BROWSER_CACHES):
            raise AssertionError(f"a test reaches the real browser cache: {path}")


sys.addaudithook(_guard_browser_caches)


_connect = index._connect  # pyright: ignore[reportPrivateUsage]


def _connect_without_waiting(path: Path, timeout_s: float) -> sqlite3.Connection:
    conn = _connect(path, timeout_s)
    with contextlib.suppress(sqlite3.DatabaseError):  # not an index at all: the code under test has to find that out
        conn.execute("pragma synchronous = off")
    return conn


# The runner put all the commands together again for every single call; the application does it once.
typer.testing._get_command = functools.cache(typer.testing._get_command)  # pyright: ignore


def _reset_process() -> None:
    state.reset_process_state()
    brake.reset_process_state()
    netlog.reset_process_state()
    cache.reset_store_count()
    rodokmen.net.reset_process_state()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(call: pytest.CallInfo[None]) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Windows gives the right to make symbolic links only to an administrator or in the developer mode."""
    report = yield
    if call.excinfo is not None and getattr(call.excinfo.value, "winerror", None) == _NO_RIGHT_TO_LINK:
        report.outcome = "skipped"
        report.longrepr = (__file__, 0, "Skipped: no right to make symbolic links")
    return report


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """With `-n` the sample website is built by one worker, not by each; tests that build a website go first,
    they take the longest."""
    for item in items:
        if "built_site" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.xdist_group("built_site"))
    items.sort(key=lambda item: item.get_closest_marker("web") is None)


_env: Path | None = None


def _empty_env(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder with an empty `home` and `tmp`: the one of the test before, unless that test left something there."""
    global _env
    if _env is None or [p.name for p in _env.rglob("*")] not in (["home", "tmp"], ["tmp", "home"]):
        if _env is not None:
            shutil.rmtree(_env, ignore_errors=True)
        _env = tmp_path_factory.mktemp("env")
        for folder in ("home", "tmp"):
            (_env / folder).mkdir()
    return _env


@pytest.fixture(autouse=True)
def isolated(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    """No test, nor a process it starts, may reach the real state of the brake or the real image cache,
    nor inherit the current search of the session that runs the tests."""
    base = _empty_env(tmp_path_factory)
    for home in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(home, str(base / "home"))
    for tmp in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(tmp, str(base / "tmp"))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(base / "tmp"))
    for name in ("RODOKMEN_BRAKE_STATE", "RODOKMEN_SNIMKY", "RODOKMEN_SNIMKY_GB", SEARCH_ENV, SESSION_ENV):
        monkeypatch.delenv(name, raising=False)
    # A test needs no protection from a power cut: thousands of waits for the drive were most of the time of the suite.
    monkeypatch.setattr(type(SYSTEM), "full_sync", System.full_sync)
    monkeypatch.setattr(os, "fsync", os.fstat)  # still refuses a closed descriptor
    monkeypatch.setattr(index, "_connect", _connect_without_waiting)
    _reset_process()
    yield
    _reset_process()


@pytest.fixture(scope="session", autouse=True)
def finished_projects(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Where `make_project` keeps what it clones."""
    Finished.folder = tmp_path_factory.mktemp("projects")


@pytest.fixture
def cli() -> Callable[[list[str]], Result]:
    runner = CliRunner()

    def run(args: list[str]) -> Result:
        return runner.invoke(app, args)

    return run
