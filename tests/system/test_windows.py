"""The stand-ins for curl and Python in a shell of Windows; nothing here reaches the network."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from rodokmen.net.shell_env import WGET_REFUSED, shell_environment, stand_in

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="about Windows")


def _shell(command: str) -> subprocess.CompletedProcess[str]:
    env = os.environ | shell_environment(os.environ["PATH"])
    return subprocess.run(command, shell=True, env=env, capture_output=True, text=True, encoding="utf-8", check=False)


def test_stand_in_passes_arguments_and_the_exit_code(capfd: pytest.CaptureFixture[str]) -> None:
    assert stand_in("WGET.EXE", ["https://archiv.invalid/"]) == 2
    assert WGET_REFUSED in capfd.readouterr().err
    assert stand_in("python", ["-c", "import sys; print(sys.argv); sys.exit(4)", "š"]) == 4
    assert capfd.readouterr().out.splitlines() == ["['-c', 'š']"]


@windows_only
@pytest.mark.parametrize("name", ["wget", "wget.exe"])
def test_shell_finds_the_stand_in_with_and_without_the_suffix(name: str) -> None:
    done = _shell(f"{name} https://archiv.invalid/")
    assert done.returncode == 2 and WGET_REFUSED in done.stderr


@windows_only
@pytest.mark.parametrize("name", ["curl", "curl.exe", "wget.exe", "python.exe", "python3.exe", "py.exe"])
def test_powershell_and_cmd_look_in_our_folder_first(name: str) -> None:
    for command in (f"where {name}", f'powershell -NoProfile -c "(Get-Command {name} -Type Application)[0].Source"'):
        found = Path(_shell(command).stdout.splitlines()[0])
        assert found.parent.name.startswith("shell-"), command


@windows_only
def test_python_of_a_shell_runs_through_the_brake() -> None:
    done = _shell('python.exe -c "import subprocess; print(subprocess.Popen.__init__.__name__)"')
    assert done.stdout.strip() == "guarded", done.stderr
