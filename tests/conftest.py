import fcntl
import os
import pwd
import sys
import tempfile
from collections.abc import Callable, Generator
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

import rodokmen.net
from rodokmen.cli import app
from rodokmen.net import brake, cache, netlog, state
from rodokmen.research.current import SEARCH_ENV

_REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
_REAL_BROWSER_CACHES = tuple(
    str(_REAL_HOME / base / name)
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


def _reset_process() -> None:
    state.reset_process_state()
    brake.reset_process_state()
    netlog.reset_process_state()
    cache.reset_store_count()
    rodokmen.net.reset_process_state()


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """With `-n` the sample website is built by one worker, not by each; tests that build a website go first,
    they take the longest."""
    for item in items:
        if "built_site" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.xdist_group("built_site"))
    items.sort(key=lambda item: item.get_closest_marker("web") is None)


@pytest.fixture(autouse=True)
def isolated(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    """No test, nor a process it starts, may reach the real state of the brake or the real image cache,
    nor inherit the current search of the session that runs the tests."""
    base = tmp_path_factory.mktemp("env")
    for folder in ("home", "tmp"):
        (base / folder).mkdir()
    monkeypatch.setenv("HOME", str(base / "home"))
    monkeypatch.setenv("TMPDIR", str(base / "tmp"))
    monkeypatch.setattr(tempfile, "tempdir", str(base / "tmp"))
    for name in ("RODOKMEN_BRAKE_STATE", "RODOKMEN_SNIMKY", "RODOKMEN_SNIMKY_GB", SEARCH_ENV):
        monkeypatch.delenv(name, raising=False)
    # A test needs no protection from a power cut: thousands of waits for the drive were most of the time of the suite.
    monkeypatch.delattr(fcntl, "F_FULLFSYNC", raising=False)
    monkeypatch.setattr(os, "fsync", os.fstat)  # still refuses a closed descriptor
    _reset_process()
    yield
    _reset_process()


@pytest.fixture
def cli() -> Callable[[list[str]], Result]:
    runner = CliRunner()

    def run(args: list[str]) -> Result:
        return runner.invoke(app, args)

    return run
