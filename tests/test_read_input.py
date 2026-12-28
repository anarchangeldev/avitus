"""Input of `write`, `edit` and `families`: a shell that gives none must not keep them waiting for ever."""

import os
import sys
from collections.abc import Iterator

import pytest

from rodokmen.commands import edit
from rodokmen.errors import RodokmenError

if sys.platform == "win32":
    pytest.skip("a socket is no standard input there", allow_module_level=True)


def _is_socket(mode: int) -> bool:
    return mode >= 0


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """The other end of the standard input, which looks like a socket."""
    ours, theirs = os.pipe()
    with open(ours, encoding="utf-8") as stdin:
        monkeypatch.setattr("sys.stdin", stdin)
        monkeypatch.setattr("rodokmen.commands.edit.stat.S_ISSOCK", _is_socket)
        monkeypatch.setattr(edit, "_WAIT_S", 0.05)
        yield theirs


def test_silent_input_is_refused(writer: int) -> None:
    with pytest.raises(RodokmenError) as err:
        edit.read_input("-")
    os.close(writer)
    assert err.value.code == "no_input"


def test_what_comes_is_read(writer: int) -> None:
    os.write(writer, b"{}")
    os.close(writer)
    assert edit.read_input("-") == b"{}"
