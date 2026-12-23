"""Subprocesses of a script rewritten to go through the brake."""

import subprocess
import sys
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.net.wrap import python_code, rewrite_argv

MZA = "https://www.mza.cz/actapublica/matrika/hledani"
BRAKE = [sys.executable, "-I", "-X", "utf8", "-m", "rodokmen", "brake"]


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["curl", "-s", MZA], [*BRAKE, "curl", "-s", MZA]),
        (["/usr/bin/curl", MZA], [*BRAKE, "curl", MZA]),
        ([Path("/usr/bin/curl"), MZA.encode()], [*BRAKE, "curl", MZA]),
        (["bash", "x.sh", "a"], [*BRAKE, "bash", "x.sh", "a"]),
        (["/bin/sh", "-c", "curl x"], [*BRAKE, "bash", "-c", "curl x"]),
        (["python3", "x.py", "-v"], [*BRAKE, "run", "x.py", "-v"]),
        (["/opt/bin/python3.13", "-I", "-X", "utf8", "x.py", "a"], [*BRAKE, "run", "x.py", "a"]),
        (["python", "-u", "-c", "print()", "a"], [*BRAKE, "run", "-c", "print()", "a"]),
        (["python", "-"], [*BRAKE, "run", "-"]),
        (["python3", "-Ic", "print()", "a"], [*BRAKE, "run", "-c", "print()", "a"]),
        (["python3", "-cprint()", "a"], [*BRAKE, "run", "-c", "print()", "a"]),
        (["python3", "-Xutf8", "-IW", "ignore", "x.py"], [*BRAKE, "run", "x.py"]),
    ],
)
def test_rewrite_argv(argv: list[str | bytes | Path], expected: list[str]) -> None:
    assert rewrite_argv(argv) == expected


@pytest.mark.parametrize("program", ["wget", "/opt/bin/wget", "WGET"])
def test_wget_is_refused(program: str) -> None:
    with pytest.raises(RodokmenError) as caught:
        rewrite_argv([program, "-q", MZA])
    assert caught.value.code == "usage" and "použij curl" in caught.value.message


@pytest.mark.parametrize(
    ("args", "code", "isolated"),
    [
        (["x.py", "-v"], ["x.py", "-v"], False),
        (["-u", "-X", "utf8", "-c", "print()", "a"], ["-c", "print()", "a"], False),
        (["-"], ["-"], False),
        (["-m", "json.tool", "-h"], ["-m", "json.tool", "-h"], False),
        (["-Im", "json.tool"], ["-m", "json.tool"], True),
        (["-W", "I", "x.py", "-I"], ["x.py", "-I"], False),
        (["-I", "x.py"], ["x.py"], True),
        (["-u"], [], False),
        (["-c"], ["-c"], False),
    ],
)
def test_python_code(args: list[str], code: list[str], isolated: bool) -> None:
    assert python_code(args) == (code, isolated)


def test_rewritten_command_ignores_modules_in_the_working_directory(tmp_path: Path) -> None:
    (tmp_path / "json.py").write_text("raise SystemExit('planted')\n", encoding="utf-8")
    prefix = rewrite_argv(["curl"])[:-2]  # without "brake", "curl"
    assert "-I" in prefix
    done = subprocess.run([*prefix, "version"], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0 and "planted" not in done.stderr


@pytest.mark.parametrize(
    "argv",
    [
        ["ls", "-l"],
        ["bash"],
        ["python3"],
        ["python3", "--version"],
        ["python3", "-m", "pip", "list"],
        ["python3", "-mhttp.server", "8000"],
        ["python3", "-Im", "pytest", "x.py"],
        ["python3", "-I", "tools/slusne.py", "curl", MZA],  # brakes itself
        ["python3", "/venv/bin/rodokmen", "brake", "curl", MZA],
        ["rodokmen", "brake", "curl", MZA],
        [*BRAKE, "curl", MZA],  # so a rewritten command is not rewritten again
    ],
)
def test_rewrite_leaves_others(argv: list[str]) -> None:
    assert rewrite_argv(argv) == argv
