import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

import rodokmen
from rodokmen.cli_run import run_command
from rodokmen.errors import RodokmenError
from rodokmen.output import Output
from tests.factories import person
from tests.project import make_project


def test_version_as_other_programs_have_it(cli: Callable[[list[str]], Result]) -> None:
    r = cli(["--version"])
    assert (r.exit_code, r.stdout) == (0, f"avitus {rodokmen.__version__}\n")


def test_version_is_json(cli: Callable[[list[str]], Result]) -> None:
    r = cli(["version"])
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {"name": "rodokmen", "version": rodokmen.__version__}


def test_text_flag(cli: Callable[[list[str]], Result]) -> None:
    r = cli(["--text", "version"])
    assert r.exit_code == 0
    assert "rodokmen" in r.stdout
    assert not r.stdout.lstrip().startswith("{")


def _raise_expected() -> Output:
    raise RodokmenError("x_code", "zpráva", "rada")


def _raise_unexpected() -> Output:
    raise ZeroDivisionError("division by zero")


def test_expected_error_is_json_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_command(_raise_expected, text=False)
    assert code == 2
    assert json.loads(capsys.readouterr().out) == {"error": "x_code", "message": "zpráva", "hint": "rada"}


def test_unexpected_error_is_json_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_command(_raise_unexpected, text=False)
    captured = capsys.readouterr()
    assert code == 1
    assert json.loads(captured.out)["error"] == "internal"
    assert "Traceback" in captured.err


class _Failing(Output):
    def status_code(self) -> int:
        return 3


def test_success_exit_code_comes_from_output(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_command(_Failing, text=False) == 3
    assert json.loads(capsys.readouterr().out) == {}
    assert Output().status_code() == 0


def test_python_dash_m() -> None:
    r = subprocess.run([sys.executable, "-m", "rodokmen", "version"], capture_output=True, text=True, check=False)
    assert r.returncode == 0 and json.loads(r.stdout)["name"] == "rodokmen"


def test_cli_person_show(cli: Callable[[list[str]], Result], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_project(tmp_path, person("os-0001"))
    monkeypatch.chdir(tmp_path)
    r = cli(["person", "show", "os-0001"])
    assert r.exit_code == 0 and json.loads(r.stdout)["person"]["id"] == "os-0001"
    r = cli(["--text", "person", "show", "os-0001", "--detail"])
    assert r.exit_code == 0 and r.stdout.startswith("os-0001 ")


@pytest.mark.parametrize(("id", "error"), [("os-9999", "not_found"), ("Jan", "bad_id"), ("vy-000001", "bad_id")])
def test_cli_person_show_unknown(
    cli: Callable[[list[str]], Result], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, id: str, error: str
) -> None:
    make_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    r = cli(["person", "show", id])
    assert r.exit_code == 2
    data = json.loads(r.stdout)
    assert data["error"] == error and "person find" in data["hint"]
