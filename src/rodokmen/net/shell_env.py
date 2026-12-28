"""The environment in which a shell and its programs reach an archive only through the brake."""

import hashlib
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.net.state import state_dir
from rodokmen.net.wrap import BRAKE_COMMAND, WGET_REFUSED
from rodokmen.system import SYSTEM

REAL_CURL = "RODOKMEN_REAL_CURL"  # the curl on PATH inside a braked shell script is ours
SHELL_FOLDER = "shell-"  # `__main__` knows it too
_REFUSE_WGET = (
    sys.executable, "-I", "-X", "utf8", "-c",
    f"import sys; print({f'slusne: {WGET_REFUSED}'!a}, file=sys.stderr); sys.exit(2)",
)  # fmt: skip


def real_curl() -> str | None:
    """The curl the user would get, never our replacement, which would start itself for ever."""
    if known := os.environ.get(REAL_CURL):
        return known
    folders = os.environ.get("PATH", os.defpath).split(os.pathsep)
    return shutil.which("curl", path=os.pathsep.join(f for f in folders if not Path(f).name.startswith(SHELL_FOLDER)))


def braked_environment(env: Mapping[str | bytes, str | bytes]) -> dict[str, str]:
    """The environment a script gives its subprocess, with the replacements on its PATH again and with the state of
    the brake of this process, so that the stops hold there too."""
    own = {os.fsdecode(name): os.fsdecode(value) for name, value in env.items()}
    if shared := os.environ.get("RODOKMEN_BRAKE_STATE"):
        own.setdefault("RODOKMEN_BRAKE_STATE", shared)
    return {**own, **shell_environment(own.get("PATH", os.defpath))}


def shell_environment(path: str) -> dict[str, str]:
    """Variables of an environment in which `curl` and `python` started by their names are the braked ones and `wget`
    refuses; `path` is the PATH they are put in front of.

    They start the application by the full path of its interpreter, so none of them can start itself for ever.
    A replacement stays on the disk, beside the state of the brake: a job in the background may outlive the script,
    and with a removed replacement it would find the real curl. The folder is named by its content, so installations
    of the application do not overwrite each other's."""
    root = state_dir()
    if root is None:
        raise RodokmenError(
            "brake_state",
            "Náhradu za curl není kam zapsat, skript by šel mimo brzdu, a proto se nespustil.",
            "povol zápis do ~/.cache/rodokmen_slusne",
        )
    replacements: dict[str, bytes] = {}
    for name, (command, alone) in _stand_ins().items():
        replacements |= SYSTEM.launchers(name, command, alone)
    digest = hashlib.sha256(b"".join(replacements.values())).hexdigest()
    folder = root.absolute() / (SHELL_FOLDER + digest[:12])
    # read by every non-interactive bash, also a nested one: puts the replacements back to the front of PATH
    start = f'PATH={shlex.quote(SYSTEM.shell_path(folder))}:"$PATH"; export PATH\n'
    folder.mkdir(exist_ok=True)
    for name, content in replacements.items():
        _put(folder / name, content, 0o755)
    _put(folder / "env.sh", start.encode(), 0o644)
    environment = {
        "PATH": f"{folder}{os.pathsep}{path}",
        "BASH_ENV": SYSTEM.shell_path(folder / "env.sh"),
    }
    real = real_curl()
    return {**environment, REAL_CURL: real} if real else environment


def stand_in(name: str, args: Sequence[str]) -> int:
    """What the application does when it was started as a copy named `name` in the folder of the replacements."""
    command, alone = _stand_ins()[name.lower().removesuffix(".exe")]
    return subprocess.call([*command, *(args or ([alone] if alone else []))])


def _stand_ins() -> dict[str, tuple[Sequence[str], str]]:
    """What starts instead of a program of that name, and its argument when there is none."""
    # without arguments Python reads its code from stdin; "--" keeps --help for Python
    python = [*BRAKE_COMMAND, "run", "--"], "-"
    return {
        "curl": ([*BRAKE_COMMAND, "curl"], ""),
        "wget": (_REFUSE_WGET, ""),
        **dict.fromkeys(SYSTEM.python_names, python),
    }


def _put(path: Path, content: bytes, mode: int) -> None:
    """Atomic: a script that runs meanwhile must not find half of it."""
    if path.is_file() and path.read_bytes() == content:
        return  # it may be running, and then Windows would not let it be replaced
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(content)
        tmp.chmod(mode)
        SYSTEM.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
