"""Append-only log: one JSON line per event in log/<YYYY-MM-DD>.jsonl (typy.md 5.4)."""

import fcntl
import os
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.log import LogEntry

LOG_DIR = "log"
_ZONE = ZoneInfo("Europe/Prague")
_ENTRY: TypeAdapter[LogEntry] = TypeAdapter(LogEntry)


def append_log(root: Path, entry: LogEntry) -> PurePosixPath:
    """Append one line with a single `write` on an `O_APPEND` descriptor; returns the relative path.

    The new entry must not stick to a last line without its newline: a complete entry gets the newline, the rest of
    an append that never finished is cut off (`read_log` follows the same rule). The file is locked (`flock`), so
    nobody's line in progress is cut."""
    rel = PurePosixPath(LOG_DIR, f"{entry.at.astimezone(_ZONE).date().isoformat()}.jsonl")
    line = _ENTRY.dump_json(entry, exclude_defaults=True) + b"\n"
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # released by close
        line = _end_last_line(fd) + line
        written = os.write(fd, line)
        if written != len(line):  # the rest is not retried: a second write could interleave with another one
            raise OSError(f"{rel}: zapsáno jen {written} z {len(line)} bajtů")
    finally:
        os.close(fd)
    return rel


def _end_last_line(fd: int) -> bytes:
    """What to write before a new line: the newline a complete last entry lacks. An unfinished one is cut off."""
    size = os.fstat(fd).st_size
    if not size or os.pread(fd, 1, size - 1) == b"\n":
        return b""
    data = os.pread(fd, size, 0)
    start = data.rfind(b"\n") + 1
    if _is_entry(data[start:]):
        return b"\n"
    os.ftruncate(fd, start)
    return b""


def _is_entry(line: bytes) -> bool:
    try:
        _ENTRY.validate_json(line)
    except ValidationError:
        return False
    return True


def read_log(root: Path) -> Iterator[LogEntry]:
    """Entries in date order. A last line without its newline counts when it is a complete entry; otherwise it is an
    `append_log` that never finished and is skipped."""
    folder = root / LOG_DIR
    if not folder.is_dir():
        return
    for file in sorted(folder.glob("*.jsonl")):
        with file.open("rb") as f:
            for number, line in enumerate(f, start=1):
                if not line.endswith(b"\n") and not _is_entry(line):
                    break
                try:
                    yield _ENTRY.validate_json(line)
                except ValidationError as exc:
                    where = f"{LOG_DIR}/{file.name}:{number}"
                    raise RodokmenError(
                        "log_invalid", f"{where} není platný záznam deníku: {exc}", f"oprav {where}"
                    ) from exc
