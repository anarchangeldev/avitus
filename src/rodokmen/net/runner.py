"""Processes of the manual ways to an archive: one curl, a shell script and a Python script, all through the brake.

The output belongs to the program that runs, so messages go only to stderr. The functions return its exit code."""

import contextlib
import os
import re
import runpy
import signal
import subprocess
import sys
import threading
import traceback
from collections.abc import Sequence
from pathlib import Path
from types import FrameType, ModuleType
from urllib.parse import urlsplit

from rodokmen.errors import RodokmenError
from rodokmen.net.curl import about_curl, curl_arguments, parse_curl, split_stderr
from rodokmen.net.script_guard import Gate
from rodokmen.net.shell_env import real_curl, shell_environment
from rodokmen.net.wrap import brakes_itself, python_code
from rodokmen.system import SYSTEM

# switches after which Python only says something about itself, or refuses them
_ABOUT_PYTHON = re.compile(r"-[bBdEiIOPqRsSuvx]*[Vh?]+|--.*")
_NO_CONNECTION = (7, 28, 35, 52, 56)  # not connected, timeout, TLS handshake, empty answer, connection broken


def run_curl(args: Sequence[str], gate: Gate) -> int:
    about = about_curl(args)
    if about is not None:
        curl = _find_curl()
        return 1 if curl is None else _run([curl[0], *about])[0]
    command = parse_curl(args)
    curl = _find_curl()
    if curl is None:
        return 1
    real, knows_stderr = curl
    if not knows_stderr:
        print(
            f"slusne: {real} není curl 7.63 nebo novější, brzda proto nepozná, že archiv odmítl. "
            "Při odpovědi 403, 429 nebo 503 přestaň a spusť rodokmen brake stop WEB.",
            file=sys.stderr,
        )
    gate.enter(command.url, image=gate.rules.is_image(command.url))
    arguments = curl_arguments(command, gate.rules.user_agent, knows_stderr=knows_stderr)
    # curl takes a second Ctrl+C from the terminal as the first one; without forwarding, one sent only to us is lost
    code, stderr = _run([real, *arguments], read_stderr=True, forward_interrupt=True)
    said = split_stderr(stderr)
    sys.stderr.write(said.text)
    for answer in said.answers:
        if answer.redirect:
            print(f"slusne: HTTP {answer.status}, cílová adresa přesměrování: {answer.redirect}", file=sys.stderr)
        if answer.status:
            parts = urlsplit(answer.url)
            path = f"{parts.path}?{parts.query}" if parts.query else parts.path
            image = gate.rules.is_image(answer.url)
            complete = code not in _NO_CONNECTION
            gate.brake.check_response(
                parts.hostname or "", answer.status, image=image, body=None, path=path, complete=complete
            )
    if code in _NO_CONNECTION:
        gate.brake.connection_failed(urlsplit(command.url).hostname or "", ConnectionError(f"curl kód {code}"))
    return code


def _find_curl() -> tuple[str, bool] | None:
    """The real curl and whether it knows %{stderr} (since 7.63); without a working one says why."""
    curl = real_curl()
    problem = " – není nainstalovaný"
    if curl:
        try:
            version = subprocess.run([curl, "--version"], capture_output=True, text=True, check=False).stdout
            found = re.match(r"curl (\d+)\.(\d+)", version)
            return curl, found is not None and (int(found[1]), int(found[2])) >= (7, 63)
        except OSError as exc:
            problem = f" ({curl}: {exc})"
    print(f"slusne: curl nejde spustit{problem}.", file=sys.stderr)
    return None


def run_bash(args: Sequence[str]) -> int:
    """Run bash with a `curl` and a `python` that lead back to `rodokmen brake`, and a `wget` that refuses."""
    # A group of its own, so that a signal reaches everything the script started. Not in a terminal: such a group
    # could not read the keyboard.
    own_group = not (sys.__stdin__ and sys.__stdin__.isatty())
    environment = {**os.environ, **shell_environment(os.environ.get("PATH", os.defpath))}
    return _run([SYSTEM.find_bash(), *args], env=environment, own_group=own_group)[0]


def run_python(args: Sequence[str]) -> int:
    """Run a script, `-c CODE`, `-m MODULE` or `-` (stdin) as `__main__` of this process; its own exit passes through.

    `args` are those of Python: its own switches before the code are left out, only -I is obeyed.
    The caller has installed the guards. They stay until the end of the process: threads and atexit functions of the
    script may still send something."""
    code, isolated = python_code(args)
    if brakes_itself(code) if code else any(_ABOUT_PYTHON.fullmatch(arg) for arg in args):
        return _run([sys.executable, *args])[0]
    first, *rest = code or ["-"]
    device = first.startswith("/dev/")  # stdin or <(…), which can be read only once
    if first in ("-c", "-m") and not rest:
        missing = "kód" if first == "-c" else "název modulu"
        raise RodokmenError("usage", f"Za {first} chybí {missing}.", "rodokmen brake run -c 'KÓD', nebo -m MODUL")
    runnable = Path(first).is_file() or (Path(first) / "__main__.py").is_file()
    if first not in ("-", "-c", "-m") and not device and not runnable:
        raise RodokmenError(
            "usage",
            f"Skript {first} neexistuje.",
            "rodokmen brake run SKRIPT.py, nebo - (kód ze vstupu), nebo -c 'KÓD', nebo -m MODUL",
        )
    os.environ.update(shell_environment(os.environ.get("PATH", os.defpath)))  # for shell=True, os.system and the like
    if not isolated:
        _extend_path(first)
    try:
        if first == "-":
            _run_code(sys.stdin.buffer.read().decode("utf-8-sig"), "<stdin>", ["-", *rest])
        elif first == "-c":
            _run_code(rest[0], "<string>", ["-c", *rest[1:]])
        elif first == "-m":
            sys.argv = rest
            runpy.run_module(rest[0], run_name="__main__", alter_sys=True)
        elif device:
            _run_code(Path(first).read_bytes().decode("utf-8-sig"), first, [first, *rest])
        else:
            sys.argv = [first, *rest]
            runpy.run_path(first, run_name="__main__")
    except Exception:
        traceback.print_exc()
        return 1
    return 0


def _extend_path(first: str) -> None:
    """Import from where Python would; the application itself was started without it (-I)."""
    match first:
        case "-" | "-c":
            start = ""
        case "-m":
            start = str(Path.cwd())
        case _ if Path(first).is_dir():
            start = str(Path(first).resolve())
        case _:
            start = str(Path(first).resolve().parent)
    sys.path[:0] = [start, *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]


def _run_code(code: str, name: str, argv: list[str]) -> None:
    sys.argv = argv
    main = sys.modules["__main__"] = ModuleType("__main__")  # pickle and the like look things up there
    exec(compile(code, name, "exec"), vars(main))


def _run(
    command: Sequence[str],
    *,
    env: dict[str, str] | None = None,
    read_stderr: bool = False,
    own_group: bool = False,
    forward_interrupt: bool = False,
) -> tuple[int, bytes]:
    """Run a program to its end and pass on the signals that would otherwise end only us; its exit code and stderr."""
    process: subprocess.Popen[bytes] | None = None
    early: list[int] = []  # came before the program started

    def forward(signum: int, _frame: FrameType | None) -> None:
        with contextlib.suppress(ProcessLookupError):  # it has just ended
            if process is None:
                early.append(signum)
            elif own_group or signum != signal.SIGINT or forward_interrupt:  # Ctrl+C reaches the program by itself
                SYSTEM.send(process, signum, group=own_group)

    before = {}
    if threading.current_thread() is threading.main_thread():
        handlers = {number: signal.getsignal(number) for number in SYSTEM.ending_signals}
        before = {number: handler for number, handler in handlers.items() if handler not in (None, signal.SIG_IGN)}
    try:
        for number in before:
            signal.signal(number, forward)
        process = subprocess.Popen(
            command,
            env=env,
            stderr=subprocess.PIPE if read_stderr else None,
            process_group=0 if own_group else None,
            creationflags=SYSTEM.new_group if own_group else 0,
        )
        for number in early:
            forward(number, None)
        stderr = process.communicate()[1]
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    code = process.returncode
    return code if code >= 0 else 128 - code, stderr or b""  # a program killed by a signal ends as in a shell
