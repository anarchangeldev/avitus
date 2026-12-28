"""Simulated crashes, shared by the storage and migration tests."""

import os
from pathlib import Path

import pytest

from rodokmen.storage import journal
from rodokmen.storage.journal import JOURNAL


def crash_on_replace(monkeypatch: pytest.MonkeyPatch, after: int) -> None:
    """`os.replace` of a data file raises SystemExit once `after` of them went through; the journal's own
    rename passes (the crash is meant to land between the renames of the operations)."""
    real = os.replace
    done = 0

    def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        nonlocal done
        if Path(dst).as_posix().endswith(JOURNAL):
            real(src, dst)
            return
        if done >= after:
            raise SystemExit("crash")
        done += 1
        real(src, dst)

    monkeypatch.setattr(journal.os, "replace", replace)
