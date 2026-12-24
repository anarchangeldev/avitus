"""How every command runs: its Output goes to stdout, an error becomes JSON (or text) and an exit code."""

import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import typer

from rodokmen.errors import ErrorPayload, RodokmenError
from rodokmen.output import Output, emit
from rodokmen.storage.busy import busy_as_locked

Author = Literal["claude", "user"]  # for `--by`
state = {"text": False}


def run_command(fn: Callable[[], Output], *, text: bool) -> int:
    try:
        with busy_as_locked():  # for the queries that read the index outside `Store.read`
            payload = fn()
        emit(payload, text=text)
        return payload.status_code()
    except SystemExit as stopped:
        from rodokmen.net.brake import Stopped  # loaded only once something has stopped

        if not isinstance(stopped, Stopped):  # an archive refuses or is closed to scripts
            raise
        emit(ErrorPayload(error="stopped", message=stopped.message, hint=stopped.hint), text=text)
        return 3
    except RodokmenError as err:
        emit(ErrorPayload.from_error(err), text=text)
        return 2
    except Exception as exc:  # last resort: JSON instead of a traceback on stdout
        traceback.print_exc(file=sys.stderr)
        emit(ErrorPayload(error="internal", message=f"Neočekávaná chyba: {type(exc).__name__}: {exc}"), text=text)
        return 1


def run(fn: Callable[[], Output]) -> None:
    code = run_command(fn, text=state["text"])
    if code:
        raise typer.Exit(code)


def cwd_if_any() -> Path | None:
    """None when the working folder is gone: a stop has to be written even so."""
    try:
        return Path.cwd()
    except FileNotFoundError:
        return None
