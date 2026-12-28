"""The full sync of macOS: `os.fsync` leaves the data in the cache of the drive."""

import errno
import os
import sys

import pytest

if sys.platform == "win32":
    pytest.skip("needs fcntl", allow_module_level=True)

import fcntl

from rodokmen.system.mac import MacSystem

FULL = 51  # F_FULLFSYNC


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.undo()  # the tests otherwise run without the full sync
    seen: list[str] = []

    def plain(_fd: int) -> None:
        seen.append("plain")

    monkeypatch.setattr(os, "fsync", plain)
    return seen


def _drive(monkeypatch: pytest.MonkeyPatch, seen: list[str], error: int | None = None) -> None:
    def call(_fd: int, command: int) -> int:
        assert command == FULL
        if error is not None:
            raise OSError(error, "no")
        seen.append("full")
        return 0

    monkeypatch.setattr(fcntl, "fcntl", call)


def test_the_drive_is_asked(calls: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _drive(monkeypatch, calls)
    MacSystem().full_sync(1)
    assert calls == ["full"]


@pytest.mark.parametrize("code", [errno.ENOTSUP, errno.EINVAL, errno.ENOTTY])
def test_plain_sync_when_the_file_system_refuses(calls: list[str], monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    _drive(monkeypatch, calls, code)
    MacSystem().full_sync(1)
    assert calls == ["plain"]


def test_a_failed_full_sync_is_an_error(calls: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _drive(monkeypatch, calls, errno.EIO)
    with pytest.raises(OSError):
        MacSystem().full_sync(1)
    assert calls == []
