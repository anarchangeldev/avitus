import json
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pydantic import ValidationError

from rodokmen.model.base import evolve
from rodokmen.net.state import BrakeState, StateHandle, StateStore, reset_process_state, state_dir
from rodokmen.system import SYSTEM
from tests.old_flock import FLOCK
from tests.rights import deny

# The old brake (slusne.py: _cesta, _Zamek, _nacti, _uloz) with nothing but the standard library.
OLD_BRAKE = (
    FLOCK
    + """
import json, os, re, sys, threading, time

folder, group, action = sys.argv[1:4]
path = os.path.join(folder, re.sub(r"[^a-z0-9.-]", "_", group) + ".json")

def load():
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def store(data):
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\\n") as f:
        json.dump(data, f)
    os.replace(tmp, path)

if action == "try":
    with open(path + ".lock", "a+b") as lock:
        try:
            flock(lock, wait=False)
            print("free")
        except BlockingIOError:
            print("busy")
elif action == "hold":
    with open(path + ".lock", "a+b") as lock:
        flock(lock)
        print("locked", flush=True)
        time.sleep(0.3)
        store({"dalsi_dotaz": 42.0})
elif action == "count":
    for _ in range(int(sys.argv[4])):
        with open(path + ".lock", "a+b") as lock:
            flock(lock)
            st = load()
            st["stazeno"] = st.get("stazeno", 0) + 1
            store(st)
elif action == "wait":
    with open(path + ".lock", "a+b") as lock:
        flock(lock)
        st, now = load(), 1000.0
        stopped = st.get("stop", 0) > now
        slot = max(now, st.get("dalsi_dotaz", 0))
        st["dalsi_dotaz"] = slot + 2
        st.pop("stop", None)
        recent = [t for t in st.get("odmitnuti", []) if t > now - 86400]
        store(st)
        print(json.dumps({"stopped": stopped, "slot": slot, "recent": recent, "since": st.get("pocitano_od", "?")}))
"""
)


def _old(folder: Path, group: str, action: str, *args: str) -> subprocess.Popen[str]:
    command = [sys.executable, "-I", "-c", OLD_BRAKE, str(folder), group, action, *args]
    return subprocess.Popen(command, stdout=subprocess.PIPE, text=True)


def _old_output(folder: Path, group: str, action: str) -> str:
    with _old(folder, group, action) as proc:
        out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0
    return out.strip()


def _read(store: StateStore, key: str) -> BrakeState:
    with store.locked(key) as h:
        return h.state


def _in_threads[T](n: int, fn: Callable[[], T]) -> list[T]:
    with ThreadPoolExecutor(n) as pool:
        return [future.result() for future in [pool.submit(fn) for _ in range(n)]]


# --- format ---


def test_state_compatible_with_slusne(tmp_path: Path) -> None:
    (tmp_path / "archives.cz.json").write_text(
        '{"dalsi_dotaz": 100.0, "stop": 5000.0, "duvod": "HTTP 429", '
        '"kdy": "2026-12-20 10:00", "odmitnuti": [4000.0], "poradi": 1, "stazeno": 3, "neznamy": 1}'
    )
    store = StateStore(tmp_path)
    with store.locked("archives.cz") as h:
        assert h.state.stop == 5000.0 and h.state.refusals == (4000.0,)
        h.save(evolve(h.state, next_request=200.0))
    data = json.loads((tmp_path / "archives.cz.json").read_text())
    assert data["dalsi_dotaz"] == 200.0 and data["duvod"] == "HTTP 429" and "next_request" not in data
    assert data["stazeno"] == 3 and data["odmitnuti"] == [4000.0]


def test_only_keys_of_the_file_are_read(tmp_path: Path) -> None:
    (tmp_path / "a.cz.json").write_text('{"dalsi_dotaz": 100.0, "neznamy": [1], "next_image": 7.0}')
    assert _read(StateStore(tmp_path), "a.cz") == BrakeState(next_request=100.0)


def test_misspelled_field_raises() -> None:
    with pytest.raises(ValidationError):
        evolve(BrakeState(), next_requests=1.0)


def test_every_key_as_in_slusne() -> None:
    state = BrakeState(
        next_request=1.5,
        next_image=2.5,
        stop=3.5,
        reason="ručně",
        when="2026-12-20 10:00",
        refusals=(1.0, 2.0),
        order=2,
        from_cache=4,
        saved_mb=0.5,
        downloaded=5,
        downloaded_mb=1.25,
        counted_since="2026-12-01",
    )
    assert state.dump() == {
        "dalsi_dotaz": 1.5,
        "dalsi_obrazek": 2.5,
        "stop": 3.5,
        "duvod": "ručně",
        "kdy": "2026-12-20 10:00",
        "odmitnuti": [1.0, 2.0],
        "poradi": 2,
        "z_mezipameti": 4,
        "usetreno_mb": 0.5,
        "stazeno": 5,
        "stazeno_mb": 1.25,
        "pocitano_od": "2026-12-01",
    }
    assert BrakeState.model_validate(state.dump()) == state


def test_dump_leaves_out_missing_values(tmp_path: Path) -> None:
    with StateStore(tmp_path).locked("a.cz") as h:
        h.save(BrakeState(stop=5000.0))
        h.save(evolve(h.state, stop=None))
    text = (tmp_path / "a.cz.json").read_text()
    assert "null" not in text
    assert not {"stop", "duvod", "kdy", "poradi", "pocitano_od"} & set(json.loads(text))


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b'{"stop": 50',
        b"\xff\xfe",
        b"[1]",
        b"null",
        b'{"stop": "soon"}',
        b'{"dalsi_dotaz": NaN}',
        b'{"dalsi_dotaz": Infinity}',
        b'{"dalsi_dotaz": 1' + b"0" * 400 + b"}",
        b"[" * 200_000,
    ],
    ids=["empty", "half", "not-utf8", "list", "null", "bad-type", "nan", "infinity", "huge", "deep"],
)
def test_broken_file_counts_as_stopped_for_a_while(
    tmp_path: Path, content: bytes, request: pytest.FixtureRequest
) -> None:
    """Unless the file still says that there was no stop."""
    path = tmp_path / "a.cz.json"
    path.write_bytes(content)
    has_no_stop = request.node.callspec.id in ("nan", "infinity", "huge")
    with StateStore(tmp_path).locked("a.cz") as h:
        if has_no_stop:
            assert h.state == BrakeState()
        else:
            assert h.state.stop == path.stat().st_mtime + 8 * 3600 and "poškozený" in (h.state.reason or "")
        h.save(BrakeState(next_request=1.0))
    assert _read(StateStore(tmp_path), "a.cz").next_request == 1.0


@pytest.mark.parametrize("bad", ['"kdy": 5', '"stazeno": 1.5', '"dalsi_obrazek": NaN, "duvod": []'])
def test_bad_field_does_not_lose_the_others(tmp_path: Path, bad: str) -> None:
    (tmp_path / "a.cz.json").write_text(f'{{"stop": 5000.0, "dalsi_dotaz": 100.0, "odmitnuti": [4000.0], {bad}}}')
    expected = BrakeState(stop=5000.0, next_request=100.0, refusals=(4000.0,))
    assert _read(StateStore(tmp_path), "a.cz") == expected
    assert StateStore(tmp_path).read("a.cz") == expected


def test_unreadable_file_raises(tmp_path: Path) -> None:
    (tmp_path / "a.cz.json").mkdir()  # reading fails with OSError, for root too
    with pytest.raises(OSError):
        _read(StateStore(tmp_path), "a.cz")
    with pytest.raises(OSError):
        StateStore(tmp_path).read("a.cz")


def test_read_does_not_need_the_lock(tmp_path: Path) -> None:
    for store in (StateStore(tmp_path), StateStore(None)):
        assert store.read("a.cz") == BrakeState()
        with store.locked("a.cz") as h:
            h.save(BrakeState(downloaded=1))
        assert store.read("a.cz") == BrakeState(downloaded=1)
    with StateStore(tmp_path).locked("a.cz"):
        assert StateStore(tmp_path).read("a.cz").downloaded == 1


# --- shared with the old brake ---


def test_old_brake_respects_new_state(tmp_path: Path) -> None:
    with StateStore(tmp_path).locked("a.cz") as h:
        h.save(BrakeState(next_request=1500.0, stop=5000.0, refusals=(900.0,)))
    seen = json.loads(_old_output(tmp_path, "a.cz", "wait"))
    assert seen == {"stopped": True, "slot": 1500.0, "recent": [900.0], "since": "?"}
    state = _read(StateStore(tmp_path), "a.cz")
    assert state.next_request == 1502.0 and state.stop is None


def test_old_brake_reads_a_default_state(tmp_path: Path) -> None:
    with StateStore(tmp_path).locked("a.cz") as h:
        h.save(BrakeState())
    seen = json.loads(_old_output(tmp_path, "a.cz", "wait"))
    assert seen == {"stopped": False, "slot": 1000.0, "recent": [], "since": "?"}


def test_lock_shared_with_slusne(tmp_path: Path) -> None:
    with _old(tmp_path, "a.cz", "hold") as proc:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "locked"
        # the holder writes just before it lets go: seeing its value means locked() waited
        assert _read(StateStore(tmp_path), "a.cz").next_request == 42.0


def test_old_brake_waits_for_new_lock(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    with store.locked("a.cz"):
        assert _old_output(tmp_path, "a.cz", "try") == "busy"
        assert _old_output(tmp_path, "b.cz", "try") == "free"
    assert _old_output(tmp_path, "a.cz", "try") == "free"
    with pytest.raises(KeyError), store.locked("a.cz"):
        raise KeyError
    assert _old_output(tmp_path, "a.cz", "try") == "free"


def test_same_file_name_as_slusne(tmp_path: Path) -> None:
    key = "fd00::1/Ž x_y-z.cz"
    with StateStore(tmp_path).locked(key) as h:
        h.save(BrakeState(next_request=1500.0))
    assert (tmp_path / "fd00__1___x_y-z.cz.json").exists()
    assert (tmp_path / "fd00__1___x_y-z.cz.json.lock").exists()
    assert json.loads(_old_output(tmp_path, key, "wait"))["slot"] == 1500.0


def _count(store: StateStore, times: int) -> None:
    for _ in range(times):
        with store.locked("a.cz") as h:
            h.save(evolve(h.state, downloaded=h.state.downloaded + 1))


def test_no_update_lost_between_both_brakes(tmp_path: Path) -> None:
    procs = [_old(tmp_path, "a.cz", "count", "50") for _ in range(2)]
    _in_threads(4, lambda: _count(StateStore(tmp_path), 50))  # a store of its own in every thread
    for proc in procs:
        with proc:
            assert proc.wait(10) == 0
    assert _read(StateStore(tmp_path), "a.cz").downloaded == 300


# --- handle ---


def test_save_only_inside_the_block(tmp_path: Path) -> None:
    kept: list[StateHandle] = []
    with StateStore(tmp_path).locked("a.cz") as h:
        kept.append(h)
        h.save(BrakeState(downloaded=1))
        assert h.state.downloaded == 1
    with pytest.raises(RuntimeError):
        kept[0].save(BrakeState(downloaded=2))
    assert _read(StateStore(tmp_path), "a.cz").downloaded == 1


def test_nothing_written_without_save(tmp_path: Path) -> None:
    assert _read(StateStore(tmp_path), "a.cz") == BrakeState()
    assert not (tmp_path / "a.cz.json").exists()


def test_atomic_write(tmp_path: Path) -> None:
    store, path, done = StateStore(tmp_path), tmp_path / "a.cz.json", threading.Event()
    with store.locked("a.cz") as h:
        h.save(BrakeState(reason="0"))

    def read_without_lock() -> int:
        reads = 0
        while not done.is_set():
            json.loads(SYSTEM.read(path))
            reads += 1
        return reads

    with ThreadPoolExecutor(1) as pool:
        reader = pool.submit(read_without_lock)
        try:
            for n in range(200):
                with store.locked("a.cz") as h:
                    h.save(BrakeState(reason=str(n) * 5000))
        finally:
            done.set()
        assert reader.result() > 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.cz.json", "a.cz.json.lock"]


def test_failed_write_keeps_the_old_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = StateStore(tmp_path)
    with store.locked("a.cz") as h:
        h.save(BrakeState(downloaded=1))

    def fail(*_: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as m, store.locked("a.cz") as h:
        m.setattr(os, "replace", fail)
        with pytest.raises(OSError, match="disk full"):
            h.save(BrakeState(downloaded=2))
        assert h.state.downloaded == 1
    assert _read(store, "a.cz").downloaded == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_keys(tmp_path: Path) -> None:
    store = StateStore(tmp_path)
    for key in ("b.cz", "a.cz"):
        with store.locked(key) as h:
            h.save(BrakeState())
    _read(store, "only-lock.cz")
    assert store.keys() == ["a.cz", "b.cz"]


# --- without a folder ---


def test_memory_shared_by_all_stores() -> None:
    with StateStore(None).locked("a.cz") as h:
        h.save(BrakeState(next_request=7.0))
    assert _read(StateStore(None), "a.cz").next_request == 7.0
    assert StateStore(None).keys() == ["a.cz"]
    reset_process_state()
    assert StateStore(None).keys() == []


def test_memory_locked_between_threads() -> None:
    _in_threads(4, lambda: _count(StateStore(None), 200))
    assert _read(StateStore(None), "a.cz").downloaded == 800


# --- state_dir ---


def test_state_dir_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "x/state"))
    assert state_dir() == tmp_path / "x/state"
    assert list((tmp_path / "x/state").iterdir()) == []  # the write probe is gone


def test_state_dir_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", "")  # empty = not set, as in slusne.py
    assert state_dir() == Path(os.environ["HOME"]) / ".cache/rodokmen_slusne"


def test_state_dir_decided_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "first"))
    assert state_dir() == tmp_path / "first"
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "second"))
    assert state_dir() == tmp_path / "first"
    reset_process_state()
    assert state_dir() == tmp_path / "second"


def _not_a_folder(tmp_path: Path) -> Path:
    """A path nobody can create a folder at, not even root: its parent is a file."""
    (tmp_path / "file").touch()
    return tmp_path / "file/state"


def test_fallback_to_temp_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(_not_a_folder(tmp_path)))
    fallback = Path(tempfile.gettempdir()) / "rodokmen_slusne"
    assert _in_threads(8, state_dir) == [fallback] * 8
    assert capsys.readouterr().err == (
        f"slusne: do {tmp_path / 'file/state'} nejde zapisovat, stav brzdy je v {fallback} – limity nejsou společné "
        "s ostatními procesy, platí jen jejich stopky. Spouštěj proto stahování po jednom.\n"
    )


@pytest.fixture
def read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path]:
    """The preferred folder with a stop of another process, where this one may only read."""
    folder = tmp_path / "shared"
    folder.mkdir()
    (folder / "a.cz.json").write_text('{"stop": 5000.0, "duvod": "HTTP 429"}', encoding="utf-8")
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(folder))
    deny(folder, 0o500)
    yield folder
    folder.chmod(0o700)


@pytest.mark.parametrize("memory", [False, True])
def test_shared_state_is_read_from_the_preferred_folder(
    read_only: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory: bool
) -> None:
    if memory:
        monkeypatch.setattr(tempfile, "tempdir", str(_not_a_folder(tmp_path)))
    store = StateStore.default()
    assert (store.folder is None) == memory and store.folder != read_only
    assert store.read_shared("a.cz").stop == 5000.0 and store.shared_keys() == ["a.cz"]
    assert _read(store, "a.cz") == BrakeState()  # its own state is a different one
    assert store.read_shared("b.cz") == BrakeState()


def test_no_other_state_with_a_writable_preferred_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "state"))
    store = StateStore.default()
    with store.locked("a.cz") as h:
        h.save(BrakeState(stop=5000.0))
    assert store.read_shared("a.cz") == BrakeState() and store.shared_keys() == []


def test_shared_state_that_cannot_be_read_is_empty(tmp_path: Path) -> None:
    (tmp_path / "a.cz.json").mkdir()
    for shared in (tmp_path, _not_a_folder(tmp_path)):
        assert StateStore(None, shared).read_shared("a.cz") == BrakeState()


def test_fallback_to_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    blocked = _not_a_folder(tmp_path)
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(blocked))
    monkeypatch.setattr(tempfile, "tempdir", str(blocked))
    assert _in_threads(8, state_dir) == [None] * 8
    assert capsys.readouterr().err == (
        f"slusne: do {blocked} ani do dočasné složky nejde zapisovat – brzda platí jen pro tento proces, "
        "ne pro ostatní. Spouštěj proto stahování po jednom.\n"
    )


def test_fallback_to_memory_without_any_temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_temp() -> str:
        raise FileNotFoundError("no usable temporary directory")

    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(_not_a_folder(tmp_path)))
    monkeypatch.setattr(tempfile, "gettempdir", no_temp)
    assert state_dir() is None


def test_the_folder_of_the_original_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows it keeps the state in the local data of the user; without the skill there is nothing to share."""
    monkeypatch.setattr(type(SYSTEM), "local_data", lambda self: tmp_path)  # pyright: ignore
    assert StateStore.default().skill is None
    (tmp_path / "rodokmen_slusne").mkdir()
    found = StateStore.default().skill
    assert found is not None and found.folder == tmp_path / "rodokmen_slusne"
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "rodokmen_slusne"))
    reset_process_state()
    assert StateStore.default().skill is None
