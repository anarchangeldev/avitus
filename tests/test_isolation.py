"""The autouse fixture `isolated`: nothing in the tests may touch the caches the family's research runs on."""

import os
import pwd
import subprocess
import sys
from pathlib import Path

import pytest

from rodokmen.archives.browser import default_cache_folders
from rodokmen.net.cache import cache_root
from rodokmen.net.state import state_dir

REAL_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)


def test_state_and_cache_away_from_the_real_home() -> None:
    folder = state_dir()
    assert folder is not None
    assert not folder.is_relative_to(REAL_HOME / ".cache")
    assert not cache_root().is_relative_to(REAL_HOME / ".cache")


def test_child_process_is_isolated_too() -> None:
    code = "import tempfile; from rodokmen.net.state import state_dir; print(state_dir()); print(tempfile.gettempdir())"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.splitlines()
    assert out == [str(state_dir()), os.environ["TMPDIR"]]


def test_real_browser_cache_is_guarded() -> None:
    assert default_cache_folders() == ()  # the home of the tests is empty
    with pytest.raises(AssertionError, match="real browser cache"):
        default_cache_folders(REAL_HOME)
    with pytest.raises(AssertionError, match="real browser cache"):
        (REAL_HOME / "Library/Caches/Google/Chrome/Default/Cache/Cache_Data/x_0").open("rb")
