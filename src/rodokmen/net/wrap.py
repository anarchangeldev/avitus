"""Subprocesses of a script rewritten to go through the brake (pure functions, nothing is started)."""

import os
import re
import sys
from collections.abc import Sequence
from typing import NamedTuple

from rodokmen.errors import RodokmenError

# -I: a module of the same name in the user's working directory (json.py) must not be run
BRAKE_COMMAND = (sys.executable, "-I", "-X", "utf8", "-m", "rodokmen", "brake")
WGET_REFUSED = "wget přes brzdu nejde, použij curl."
_SELF_BRAKED = ("slusne.py", "rodokmen")

# a switch of Python with a value, also at the end of a joined group ("-Ic CODE") or with the value glued to it
_PYTHON_VALUE_SWITCH = re.compile(r"-[bBdEhiIOPqRsSuvVx]*([cmWX])(.*)", re.S)


def rewrite_argv(argv: Sequence[str | bytes | os.PathLike[str]]) -> list[str]:
    """The same subprocess through the brake; anything but curl, a shell script and Python code stays as it is.

    wget would go around the brake and raises RodokmenError("usage")."""
    args = [os.fsdecode(arg) for arg in argv]
    if not args:
        return args
    name = os.path.basename(args[0]).lower().removesuffix(".exe")
    if name == "curl":
        return [*BRAKE_COMMAND, "curl", *args[1:]]
    if name == "wget":
        raise RodokmenError("usage", WGET_REFUSED, "rodokmen brake curl [PŘEPÍNAČE] https://…")
    if name in ("bash", "sh") and len(args) > 1:
        return [*BRAKE_COMMAND, "bash", *args[1:]]
    if re.fullmatch(r"python[\d.]*|py", name):
        code = python_code(args[1:]).code
        if code and code[0] != "-m" and not brakes_itself(code):
            return [*BRAKE_COMMAND, "run", *code]
    return args


class PythonCode(NamedTuple):
    code: list[str]  # the script, `-c CODE`, `-m MODULE` or `-` with its arguments; empty = Python without code
    isolated: bool  # -I: nothing is imported from the working directory


def brakes_itself(code: Sequence[str]) -> bool:
    """Whether the code is the application or the old brake, which must not be braked twice."""
    if code[0] == "-m":
        return code[1:2] != [] and code[1].split(".")[0] in _SELF_BRAKED
    # a folder of that name is somebody's code, such as a project called rodokmen
    return os.path.basename(code[0]) in _SELF_BRAKED and not os.path.isdir(code[0])


def python_code(args: Sequence[str]) -> PythonCode:
    """What the arguments of Python run, without its own switches before it."""
    rest = list(args)
    isolated = False
    while rest:
        arg = rest.pop(0)
        if arg == "-" or not arg.startswith("-"):
            return PythonCode([arg, *rest], isolated)
        switch = _PYTHON_VALUE_SWITCH.match(arg)
        if not arg.startswith("--"):
            isolated = isolated or "I" in (arg[: switch.start(1)] if switch else arg)
        if switch is None:
            continue
        value = [switch[2]] if switch[2] else rest[:1]
        if not switch[2]:
            rest = rest[1:]
        if switch[1] in "cm":
            return PythonCode([f"-{switch[1]}", *value, *rest], isolated)
    return PythonCode([], isolated)
