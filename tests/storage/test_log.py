import fcntl
import gzip
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.enums import SearchResult
from rodokmen.model.log import NetworkLog, SearchEndLog
from rodokmen.storage import log as log_module
from rodokmen.storage.log import append_log, read_log


def test_append_log_one_line_per_entry(tmp_path: Path) -> None:
    at = datetime(2026, 12, 19, 23, 30, tzinfo=UTC)  # v Praze už 20. 12.
    p = append_log(tmp_path, NetworkLog(event="network", at=at, url="https://example.org/a"))
    assert str(p) == "log/2026-12-20.jsonl"
    append_log(tmp_path, SearchEndLog(event="search_end", at=at, result=SearchResult.FOUND))
    assert len((tmp_path / p).read_text().splitlines()) == 2
    assert [e.event for e in read_log(tmp_path)] == ["network", "search_end"]


def test_read_log_orders_files_by_date(tmp_path: Path) -> None:
    late = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
    early = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    append_log(tmp_path, NetworkLog(event="network", at=late, url="https://example.org/late"))
    append_log(tmp_path, NetworkLog(event="network", at=early, url="https://example.org/early"))
    urls = [e.url for e in read_log(tmp_path) if isinstance(e, NetworkLog)]
    assert urls == ["https://example.org/early", "https://example.org/late"]


def test_a_packed_month_is_read_before_the_days_after_it(tmp_path: Path) -> None:
    for month, day in ((11, 3), (11, 28), (12, 1)):
        at = datetime(2026, month, day, 10, tzinfo=UTC)
        append_log(tmp_path, NetworkLog(event="network", at=at, url=f"https://example.org/{month}-{day}"))
    before = list(read_log(tmp_path))
    days = sorted((tmp_path / "log").glob("2026-11-*.jsonl"))
    (tmp_path / "log" / "2026-11.jsonl.gz").write_bytes(gzip.compress(b"".join(d.read_bytes() for d in days)))
    for d in days:
        d.unlink()
    assert list(read_log(tmp_path)) == before and len(before) == 3


@pytest.mark.parametrize("data", [b"not gzip", gzip.compress(b"{}", mtime=0)[:-6]], ids=["other", "cut"])
def test_a_broken_packed_month_names_the_file(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "log").mkdir()
    (tmp_path / "log" / "2026-11.jsonl.gz").write_bytes(data)
    with pytest.raises(RodokmenError) as exc:
        list(read_log(tmp_path))
    assert exc.value.code == "log_invalid" and "2026-11.jsonl.gz" in exc.value.message


def test_read_log_empty(tmp_path: Path) -> None:
    assert list(read_log(tmp_path)) == []


def test_bad_line_reports_file_and_line(tmp_path: Path) -> None:
    at = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    p = append_log(tmp_path, NetworkLog(event="network", at=at, url="https://example.org/a"))
    with (tmp_path / p).open("a", encoding="utf-8") as f:
        f.write("not json\n")
    with pytest.raises(RodokmenError) as exc:
        list(read_log(tmp_path))
    assert exc.value.code == "log_invalid"
    assert f"{p}:2" in exc.value.message


def test_truncated_last_line_is_ignored(tmp_path: Path) -> None:
    """A crash in the middle of `append_log` leaves a line without its newline: the event was never logged."""
    at = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    p = append_log(tmp_path, NetworkLog(event="network", at=at, url="https://example.org/a"))
    with (tmp_path / p).open("ab") as f:
        f.write(b'{"event":"network","at":"2026-12')
    assert [e.event for e in read_log(tmp_path)] == ["network"]


def test_complete_last_line_without_newline_is_read(tmp_path: Path) -> None:
    """Only the newline is missing (edited by hand, a write cut one byte short): the event was logged."""
    at = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    p = append_log(tmp_path, NetworkLog(event="network", at=at, url="https://example.org/a"))
    data = (tmp_path / p).read_bytes()
    (tmp_path / p).write_bytes(data + data.rstrip(b"\n"))
    assert len(list(read_log(tmp_path))) == 2


def test_append_keeps_a_complete_last_line_without_newline(tmp_path: Path) -> None:
    at = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    entry = NetworkLog(event="network", at=at, url="https://example.org/a")
    path = tmp_path / append_log(tmp_path, entry)
    line = path.read_bytes()
    path.write_bytes(line + line.rstrip(b"\n"))
    append_log(tmp_path, entry)
    assert path.read_bytes() == line * 3


def test_append_log_single_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Concurrent writers rely on one `write` of the whole line on an `O_APPEND` descriptor (no interleaving)."""
    real_open, real_write = os.open, os.write
    flags_of: dict[int, int] = {}
    writes: list[tuple[int, bytes]] = []

    def spy_open(path: Path, flags: int, mode: int = 0o777) -> int:
        fd = real_open(path, flags, mode)
        flags_of[fd] = flags
        return fd

    def spy_write(fd: int, data: bytes) -> int:
        writes.append((fd, data))
        return real_write(fd, data)

    with monkeypatch.context() as m:
        m.setattr(log_module.os, "open", spy_open)
        m.setattr(log_module.os, "write", spy_write)
        url = "https://example.org/" + "a" * 100_000  # longer than any write buffer
        p = append_log(tmp_path, NetworkLog(event="network", at=datetime(2026, 12, 19, tzinfo=UTC), url=url))

    [(fd, data)] = writes
    assert flags_of[fd] & os.O_APPEND
    assert data == (tmp_path / p).read_bytes() and data.endswith(b"\n")


def test_append_log_checks_short_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def short_write(fd: int, data: bytes) -> int:
        return len(data) - 1

    monkeypatch.setattr(log_module.os, "write", short_write)
    with pytest.raises(OSError):
        append_log(tmp_path, NetworkLog(event="network", at=datetime(2026, 12, 19, tzinfo=UTC), url="https://e.org"))


def test_append_after_truncated_line(tmp_path: Path) -> None:
    """The new entry must not stick to the rest of an append that never finished."""
    at = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    path = tmp_path / append_log(tmp_path, NetworkLog(event="network", at=at, url="https://example.org/a"))
    with path.open("ab") as f:
        f.write(b'{"event":"net')
    append_log(tmp_path, NetworkLog(event="network", at=at, url="https://example.org/b"))
    urls = [e.url for e in read_log(tmp_path) if isinstance(e, NetworkLog)]
    assert urls == ["https://example.org/a", "https://example.org/b"]
    assert b'{"event":"net{' not in path.read_bytes()


def test_append_after_only_a_truncated_line(tmp_path: Path) -> None:
    path = tmp_path / "log/2026-12-20.jsonl"
    path.parent.mkdir()
    path.write_bytes(b'{"event":"net')
    at = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    append_log(tmp_path, NetworkLog(event="network", at=at, url="https://example.org/a"))
    assert len(list(read_log(tmp_path))) == 1


def test_append_waits_for_the_line_in_progress(tmp_path: Path) -> None:
    """Another process in the middle of its append holds the file: its half line is not cut off."""
    at = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
    entry = NetworkLog(event="network", at=at, url="https://example.org/a")
    path = tmp_path / append_log(tmp_path, entry)
    line = path.read_bytes()
    with path.open("ab", buffering=0) as f, ThreadPoolExecutor(1) as pool:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(line[:10])
        appended = pool.submit(append_log, tmp_path, entry)
        with pytest.raises(TimeoutError):
            appended.result(timeout=0.2)
        f.write(line[10:])
        fcntl.flock(f, fcntl.LOCK_UN)
        appended.result(timeout=5)
    assert path.read_bytes() == line * 3
