"""What every system has to do the same; runs on the one that is here."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from rodokmen.locks import BEYOND, lock, locked, open_folder, unlock
from rodokmen.system import SYSTEM

_HOLDER = """
import sys
from rodokmen.locks import lock
file = open(sys.argv[1], "ab")
lock(file.fileno(), at=int(sys.argv[2]))
print("held", flush=True)
sys.stdin.read()
"""


@pytest.mark.parametrize("at", [0, BEYOND])
def test_a_lock_holds_against_another_process_and_ends_with_it(tmp_path: Path, at: int) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"text")
    command = [sys.executable, "-c", _HOLDER, str(path), str(at)]
    holder = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert holder.stdout is not None and holder.stdout.readline().strip() == b"held"
    with path.open("ab") as file:
        with pytest.raises(BlockingIOError):
            lock(file.fileno(), timeout_s=0.1, at=at)
        holder.kill()
        holder.communicate()
        with locked(file.fileno(), at=at):
            pass


def test_a_file_locked_past_its_end_can_be_read_and_written(tmp_path: Path) -> None:
    path = tmp_path / "file"
    with path.open("ab", buffering=0) as file, locked(file.fileno(), at=BEYOND):
        file.write(b"line\n")
        assert path.read_bytes() == b"line\n"


def test_two_open_files_of_one_process_stand_against_each_other(tmp_path: Path) -> None:
    with (tmp_path / "f").open("ab") as one, (tmp_path / "f").open("ab") as two:
        lock(one.fileno())
        with pytest.raises(BlockingIOError):
            lock(two.fileno(), timeout_s=0)
        unlock(one.fileno())
        lock(two.fileno(), timeout_s=0)


def test_a_folder_can_be_locked_and_nothing_stays_in_it(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    one, two = open_folder(folder), open_folder(folder)
    lock(one)
    with pytest.raises(BlockingIOError):
        lock(two, timeout_s=0)
    unlock(one)
    assert not list(folder.iterdir())


def test_a_link_moves_to_another_folder(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / "all" / name).mkdir(parents=True)
        (tmp_path / "all" / name / "file").write_text(name, encoding="utf-8")
        SYSTEM.point(tmp_path / "link", Path("all") / name)
        assert (tmp_path / "link" / "file").read_text(encoding="utf-8") == name
        assert (tmp_path / "link").resolve() == (tmp_path / "all" / name).resolve()
    assert (tmp_path / "all" / "a" / "file").is_file()
    assert {p.name for p in tmp_path.iterdir()} == {"all", "link"}


def test_the_end_of_a_group_takes_what_the_program_started(tmp_path: Path) -> None:
    beat = tmp_path / "beat"
    child = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('x')\n    time.sleep(0.02)"
    parent = f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {child!r}])"
    process = subprocess.Popen([sys.executable, "-c", parent], start_new_session=True, creationflags=SYSTEM.new_group)
    deadline = time.monotonic() + 20
    while not beat.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    SYSTEM.end_group(process)
    time.sleep(0.2)
    size = beat.stat().st_size
    time.sleep(0.3)
    assert beat.stat().st_size == size
