"""The converted family data for tests: always a copy, the original is only read. The copies are
deleted at the end, pytest would keep them. Skipped unless `RODOKMEN_REAL` names the project."""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Generator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rodokmen.cli import app
from rodokmen.project import Project, load_project
from tests.project import open_store

ENV = "RODOKMEN_REAL"
# read once at the start: `HOME` is redirected in tests
_NAMED = os.environ.get(ENV)
PROJECT = Path(_NAMED).expanduser().absolute() if _NAMED else None

type Command = Callable[..., str]


def _copy(source: Path, target: Path) -> None:
    """With the times of the files; on macOS a clone, twice as fast."""
    if sys.platform == "darwin":
        subprocess.run(["cp", "-cRp", str(source), str(target)], check=True)
    else:
        shutil.copytree(source, target)


def copied(source: Path, target: Path) -> Project:
    _copy(source, target)
    return load_project(target)


@pytest.fixture(scope="session")
def real_project(tmp_path_factory: pytest.TempPathFactory) -> Generator[Project]:
    """One copy for all tests that only read."""
    if PROJECT is None:
        pytest.skip(f"{ENV} není nastavená (složka projektu se skutečnými daty)")
    assert PROJECT.is_dir(), f"{ENV}: složka {PROJECT} není"
    target = tmp_path_factory.mktemp("real") / "project"
    try:
        _copy(PROJECT, target)
        shutil.rmtree(target / ".rodokmen", ignore_errors=True)
        project = load_project(target)
        with open_store(project):  # builds the index, so that no test pays for it
            pass
        yield project
    finally:
        shutil.rmtree(target, ignore_errors=True)


@pytest.fixture
def writable_project(real_project: Project, tmp_path: Path) -> Generator[Project]:
    """A copy of its own for a test that writes; the index comes along (it knows the files by size and time)."""
    target = tmp_path / "project"
    try:
        yield copied(real_project.root, target)
    finally:
        shutil.rmtree(target, ignore_errors=True)


@pytest.fixture
def command(monkeypatch: pytest.MonkeyPatch) -> Command:
    """Run one command in the project, in this process; its output is the JSON as printed."""

    def run(project: Project, *args: str, data: str | None = None) -> str:
        monkeypatch.chdir(project.root)
        result = CliRunner().invoke(app, list(args), input=data)
        assert result.exit_code == 0, result.output
        return result.stdout

    return run
