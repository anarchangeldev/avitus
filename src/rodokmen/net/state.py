"""State of the brake, shared with the old `tools/slusne.py`: same folder, file names, JSON keys and locks.

Both brakes run over the same files at once, so nothing here may change on its own: a slot or a stop written by one
of them has to hold for the other. On Windows the old one has a folder of its own, see `StateStore.skill`."""

import contextlib
import json
import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path

from pydantic import ConfigDict, JsonValue, ValidationError

from rodokmen.locks import locked
from rodokmen.model.base import Frozen, evolve
from rodokmen.system import SYSTEM

_FOLDER = "rodokmen_slusne"
_DAMAGED = "poškozený soubor stavu, mohl držet stopku"
_FAILURES = ".failures"
_VIEWS = ".views"
_READER = ".reader"
_TABS = ".tabs"
_TABS_EXPIRE_S = 2 * 86400
_DAMAGED_STOP_S = 8 * 3600  # the longest stop of the brake: what a damaged file may have held


# Keys in the file. A table and not Field(alias=...): with that pyright wants the Czech names in the constructor.
_KEYS = {
    "next_request": "dalsi_dotaz",
    "next_image": "dalsi_obrazek",
    "stop": "stop",
    "reason": "duvod",
    "when": "kdy",
    "refusals": "odmitnuti",
    "order": "poradi",
    "from_cache": "z_mezipameti",
    "saved_mb": "usetreno_mb",
    "downloaded": "stazeno",
    "downloaded_mb": "stazeno_mb",
    "counted_since": "pocitano_od",
}
_FILE_KEYS = frozenset(_KEYS.values())


class BrakeState(Frozen):
    """State of one site group. Aliases are the keys in the file."""

    # populate_by_name: evolve() validates a dump by field names
    model_config = ConfigDict(populate_by_name=True, alias_generator=_KEYS.__getitem__, allow_inf_nan=False)

    next_request: float = 0
    next_image: float = 0
    stop: float | None = None
    reason: str | None = None
    when: str | None = None
    refusals: tuple[float, ...] = ()
    order: int | None = None
    from_cache: int = 0
    saved_mb: float = 0
    downloaded: int = 0
    downloaded_mb: float = 0
    counted_since: str | None = None

    def dump(self) -> dict[str, object]:
        """Content of the file; a missing value is left out, because slusne.py reads by `st.get(key, default)`."""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


# Shared by the whole process, as in slusne.py: the chosen folder (empty = not decided yet), the state used when there
# is no folder, and the lock between threads (flock works between open files; one lock also covers the memory).
_folder_lock = threading.Lock()
_folder: list[Path | None] = []
_memory: dict[str, BrakeState] = {}
_views: dict[str, tuple[str, int]] = {}  # day and count, when there is no folder
_threads = threading.Lock()


def state_dir() -> Path | None:
    """Folder of the state, decided once per process; None = no folder is writable, the state stays in memory."""
    with _folder_lock:
        if not _folder:
            _folder.append(_choose_folder())
        return _folder[0]


def preferred_dir() -> Path:
    return Path(os.environ.get("RODOKMEN_BRAKE_STATE") or Path.home() / ".cache" / _FOLDER)


def _skill_dir() -> Path | None:
    """The folder of the old brake, where it is another one and the old brake has run."""
    local = SYSTEM.local_data()
    folder = local / _FOLDER if local else None
    return folder if folder is not None and folder != preferred_dir() and folder.is_dir() else None


def peek_state_dir() -> Path | None:
    """The folder state_dir() would choose, found without creating it (to only look)."""
    return _first_folder(_could_write)


def reset_process_state() -> None:
    """For tests: forget the chosen folder and the state kept in memory."""
    with _folder_lock:
        _folder.clear()
    with _threads:
        _memory.clear()
        _views.clear()


def _choose_folder() -> Path | None:
    folder, preferred = _first_folder(_writable), preferred_dir()
    if folder == preferred:
        return folder
    if folder is not None:
        print(
            f"slusne: do {preferred} nejde zapisovat, stav brzdy je v {folder} – limity nejsou společné s ostatními "
            "procesy, platí jen jejich stopky. Spouštěj proto stahování po jednom.",
            file=sys.stderr,
        )
        return folder
    print(
        f"slusne: do {preferred} ani do dočasné složky nejde zapisovat – brzda platí jen pro tento proces, "
        "ne pro ostatní. Spouštěj proto stahování po jednom.",
        file=sys.stderr,
    )
    return None


def _first_folder(usable: Callable[[Path], bool]) -> Path | None:
    """The preferred folder, else the one in the temp folder, else None."""
    preferred = preferred_dir()
    if usable(preferred):
        return preferred
    with contextlib.suppress(OSError):  # gettempdir() itself fails when no temp folder is usable
        fallback = Path(tempfile.gettempdir()) / _FOLDER
        if usable(fallback):
            return fallback
    return None


def _writable(folder: Path) -> bool:
    """Try a real write: a sandbox may refuse it even where the permissions look fine."""
    probe = folder / f".zkouska_{os.getpid()}_{threading.get_ident()}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe.touch()
        probe.unlink()
    except OSError:
        return False
    return True


def _could_write(folder: Path) -> bool:
    """_writable() for an existing folder; for a missing one, whether it could be created."""
    try:
        if folder.exists():
            return folder.is_dir() and _writable(folder)
        # a dangling symlink counts as present: nothing can be created at or below it
        parent = next(p for p in (folder, *folder.parents) if p.exists() or p.is_symlink())
        return parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)
    except OSError:
        return False


class StateHandle:
    """State of one key while its lock is held; `save` after the end of the block raises."""

    def __init__(self, state: BrakeState, write: Callable[[BrakeState], None]) -> None:
        self._state = state
        self._write = write
        self._open = True

    @property
    def state(self) -> BrakeState:
        return self._state

    def save(self, state: BrakeState) -> None:
        if not self._open:
            raise RuntimeError("StateHandle.save() outside its locked() block")
        self._write(state)
        self._state = state

    def close(self) -> None:
        self._open = False


class StateStore:
    """One JSON file per key in `folder`; without a folder the memory of the process.

    `shared`: the folder of the other processes, when this one cannot write there. It is only read, for their stops.
    `skill`: the folder of the old brake, when it has another one. The stops hold in both, the pace in each alone."""

    def __init__(self, folder: Path | None, shared: Path | None = None, skill: Path | None = None) -> None:
        self.folder = folder
        self.shared = shared if shared != folder else None
        self.skill = StateStore(skill) if skill else None

    @classmethod
    def default(cls) -> "StateStore":
        """The state all processes on this computer share, as far as this one may write it."""
        return cls(state_dir(), preferred_dir(), _skill_dir())

    @contextlib.contextmanager
    def locked(self, key: str) -> Generator[StateHandle]:
        """Hold the lock of `key` against other threads and processes, the old brake included.

        Do not wait or nest another `locked` inside: one lock serves all threads of the process."""
        name = _file_name(key)
        if self.folder is None:
            with (
                _threads,
                _handle(_memory.get(name, BrakeState()), lambda state: _memory.update({name: state})) as handle,
            ):
                yield handle
            return
        path = self.folder / f"{name}.json"
        with _file_lock(self.folder, name), _handle(_load(path), lambda state: _store(path, state)) as handle:
            yield handle

    # Failed connections in a row, counted across processes: many make one request and end. Not in the state, whose
    # format slusne.py shares, and under a name that neither brake lists as a state.

    def add_failure(self, key: str, now: float, expires_s: float) -> int:
        """Count one more failure and return how many there are, without those older than `expires_s`."""
        if self.folder is None:
            return 1
        name = _file_name(key)
        path = self.folder / f"{name}{_FAILURES}"
        with _file_lock(self.folder, name):
            count, last = _load_failures(path)
            count = count + 1 if abs(now - last) < expires_s else 1
            _replace_file(path, {"count": count, "last": now})
        return count

    def forget_failures(self, key: str | None) -> None:
        """Start the count of `key` (None = of all) again."""
        if self.folder is None:
            return
        names = (
            [_file_name(key)] if key else [p.name.removesuffix(_FAILURES) for p in self.folder.glob(f"*{_FAILURES}")]
        )
        for name in names:
            path = self.folder / f"{name}{_FAILURES}"
            if path.exists():  # mostly there is none: no need for the lock
                with _file_lock(self.folder, name):
                    path.unlink(missing_ok=True)

    # Views of a day, for the sites that have a limit of them. Apart from the state for the same reason as the failures.

    def add_view(self, key: str, day: str, limit: int) -> bool:
        """Count one more view on `day` unless there are `limit` of them already; returns whether it was counted."""
        name = _file_name(key)
        if self.folder is None:
            with _threads:
                count = self._count_views(name, day)
                if count < limit:
                    _views[name] = (day, count + 1)
            return count < limit
        with _file_lock(self.folder, name):
            count = self._count_views(name, day)
            if count < limit:
                _replace_file(self.folder / f"{name}{_VIEWS}", {"day": day, "count": count + 1})
        return count < limit

    def views(self, key: str, day: str) -> int:
        """How many views there were on `day`, without the lock, only to show it."""
        return self._count_views(_file_name(key), day)

    def _count_views(self, name: str, day: str) -> int:
        """Of this folder, or of the one we can only read when the others have seen more."""
        own = _views.get(name, ("", 0)) if self.folder is None else _load_views(self.folder / f"{name}{_VIEWS}")
        found = [own]
        if self.shared is not None:
            with contextlib.suppress(OSError):  # as in read_shared()
                found.append(_load_views(self.shared / f"{name}{_VIEWS}"))
        return max((count for on, count in found if on == day), default=0)

    # Who reads the site in the browser. Apart from the state for the same reason; without a folder nobody else sees it.

    def claim(self, key: str, reader: str, now: float, expires_s: float) -> tuple[str, float] | None:
        """Note that `reader` opens a page, unless another one has opened one within `expires_s`: then who and when."""
        if self.folder is None:
            return None
        name = _file_name(key)
        path = self.folder / f"{name}{_READER}"
        with _file_lock(self.folder, name):
            other, last = _load_reader(path)
            if other not in ("", reader) and abs(now - last) < expires_s:
                return other, last
            _replace_file(path, {"reader": reader, "last": now})
        return None

    def release(self, key: str, reader: str) -> bool:
        """End the reading of `reader`; returns whether it was theirs."""
        if self.folder is None:
            return False
        name = _file_name(key)
        path = self.folder / f"{name}{_READER}"
        with _file_lock(self.folder, name):
            is_theirs = _load_reader(path)[0] == reader
            if is_theirs:
                path.unlink(missing_ok=True)
        return is_theirs

    def read_by(self, reader: str, now: float, expires_s: float = 1200) -> str | None:
        """The site `reader` has opened last, if within `expires_s`."""
        if self.folder is None:
            return None
        found = [(_load_reader(path), path.name.removesuffix(_READER)) for path in self.folder.glob(f"*{_READER}")]
        held = [(last, name) for (who, last), name in found if who == reader and abs(now - last) < expires_s]
        return max(held)[1] if held else None

    # What the tabs of a session show, for the browser guard: a click has no address.

    def tabs(self, session: str) -> dict[str, str]:
        """Hosts by tab. Without a folder every hook would start anew and nothing would be braked: that is an error."""
        try:
            data: JsonValue = json.loads(SYSTEM.read(self._tabs_path(session)).decode())
        except (FileNotFoundError, ValueError, RecursionError):
            return {}
        return {tab: host for tab, host in data.items() if isinstance(host, str)} if isinstance(data, dict) else {}

    def remember_tabs(self, session: str, tabs: dict[str, str]) -> None:
        """Replace what is known of the session and drop the sessions long gone."""
        path = self._tabs_path(session)
        with _file_lock(path.parent, path.name):
            _replace_file(path, dict(tabs))
        for old in path.parent.glob(f"*{_TABS}*"):
            with contextlib.suppress(OSError):
                if time.time() - old.stat().st_mtime > _TABS_EXPIRE_S:
                    old.unlink()

    def _tabs_path(self, session: str) -> Path:
        if self.folder is None:
            raise OSError("stav brzdy není kam uložit")
        return self.folder / f"{_file_name(session)}{_TABS}"

    def read(self, key: str) -> BrakeState:
        """State without the lock, only to show it: a file is always whole, because both brakes replace it at once."""
        name = _file_name(key)
        if self.folder is None:
            with _threads:
                return _memory.get(name, BrakeState())
        return _load(self.folder / f"{name}.json")

    def read_shared(self, key: str) -> BrakeState:
        """State of the processes that write to `shared`. Empty when it cannot be read: a sandbox may forbid that too,
        and nobody could work in it."""
        if self.shared is None:
            return BrakeState()
        try:
            return _load(self.shared / f"{_file_name(key)}.json")
        except OSError:
            return BrakeState()

    def read_skill(self, key: str) -> BrakeState:
        """State of the old brake; empty when it has no folder of its own or cannot be read."""
        try:
            return self.skill.read(key) if self.skill else BrakeState()
        except OSError:
            return BrakeState()

    def tell_skill(self, key: str, change: Callable[[BrakeState], BrakeState]) -> None:
        """Change the state of the old brake. It may fail: here the stop holds anyway."""
        if self.skill is not None:
            with contextlib.suppress(OSError), self.skill.locked(key) as h:
                h.save(change(h.state))

    def check_shared(self, key: str) -> None:
        """Raise the OSError that read_shared() swallows: the state may hold a stop which we cannot see."""
        if self.shared is not None:
            _load(self.shared / f"{_file_name(key)}.json")

    def shared_keys(self) -> list[str]:
        """Like keys(), of `shared`."""
        return _keys_in(self.shared) if self.shared else []

    def damaged(self) -> list[str]:
        """Sorted names of state files without a JSON object or with a field of another type: what it held is lost,
        wholly or in part.
        Raises OSError for a folder that cannot be listed, which keys() shows as empty."""
        if self.folder is None:
            return []
        try:
            names = os.listdir(self.folder)
        except FileNotFoundError:
            return []
        return sorted(name for name in names if name.endswith(".json") and not _is_usable(self.folder / name))

    def keys(self) -> list[str]:
        """Sorted keys with a saved state, in the form used in file names."""
        if self.folder is None:
            with _threads:
                return sorted(_memory)
        return _keys_in(self.folder)


def _keys_in(folder: Path) -> list[str]:
    return sorted(p.name.removesuffix(".json") for p in folder.glob("*.json"))


@contextlib.contextmanager
def _file_lock(folder: Path, name: str) -> Generator[None]:
    with _threads, (folder / f"{name}.json.lock").open("ab") as lock, locked(lock.fileno()):
        yield


def _load_failures(path: Path) -> tuple[int, float]:
    """The count and the time of the last failure; a damaged file is no failure."""
    try:
        data: JsonValue = json.loads(SYSTEM.read(path).decode())
    except (FileNotFoundError, ValueError, RecursionError):
        return 0, 0
    count, last = (data.get("count"), data.get("last")) if isinstance(data, dict) else (None, None)
    return (count, last) if isinstance(count, int) and isinstance(last, int | float) else (0, 0)


def _load_views(path: Path) -> tuple[str, int]:
    """The day and the count; a damaged file has none."""
    try:
        data: JsonValue = json.loads(SYSTEM.read(path).decode())
    except (FileNotFoundError, ValueError, RecursionError):
        return "", 0
    day, count = (data.get("day"), data.get("count")) if isinstance(data, dict) else (None, None)
    return (day, count) if isinstance(day, str) and isinstance(count, int) else ("", 0)


def _load_reader(path: Path) -> tuple[str, float]:
    """The reader and the time of their last page; a damaged file has none."""
    try:
        data: JsonValue = json.loads(SYSTEM.read(path).decode())
    except (FileNotFoundError, ValueError, RecursionError):
        return "", 0
    reader, last = (data.get("reader"), data.get("last")) if isinstance(data, dict) else (None, None)
    return (reader, last) if isinstance(reader, str) and isinstance(last, int | float) else ("", 0)


def _file_name(key: str) -> str:
    return re.sub(r"[^a-z0-9.-]", "_", key)


@contextlib.contextmanager
def _handle(state: BrakeState, write: Callable[[BrakeState], None]) -> Generator[StateHandle]:
    handle = StateHandle(state, write)
    try:
        yield handle
    finally:
        handle.close()


def _is_usable(path: Path) -> bool:
    """Whether _load() takes the whole file."""
    try:
        data: JsonValue = json.loads(SYSTEM.read(path).decode())
        if not isinstance(data, dict):
            return False
        BrakeState.model_validate({key: value for key, value in data.items() if key in _FILE_KEYS})
        return True
    except FileNotFoundError:
        return not path.is_symlink()  # removed meanwhile is fine, a dangling link is not
    except OSError:
        return True  # not damaged, only unreadable: Brake.status() reports that
    except (ValueError, RecursionError):
        return False


def _load(path: Path) -> BrakeState:
    """Unknown keys and invalid fields are dropped one by one, so that a running stop survives them. A file whose stop
    is lost (not JSON, or a bad value) counts as stopped since it was written; one that cannot be read raises OSError,
    for it may hold a stop."""
    try:
        data: JsonValue = json.loads(SYSTEM.read(path).decode())
    except FileNotFoundError:
        return BrakeState()
    except (ValueError, RecursionError):  # ValueError: bad UTF-8 or bad JSON
        return _damaged(path)
    if not isinstance(data, dict):
        return _damaged(path)
    data = {key: value for key, value in data.items() if key in _FILE_KEYS}
    try:
        return BrakeState.model_validate(data)
    except ValidationError as exc:
        invalid = {error["loc"][0] for error in exc.errors()}
        state = BrakeState.model_validate({key: value for key, value in data.items() if key not in invalid})
        return evolve(state, stop=_damaged(path).stop, reason=_DAMAGED) if _KEYS["stop"] in invalid else state


def _damaged(path: Path) -> BrakeState:
    try:
        written = path.stat().st_mtime
    except FileNotFoundError:  # removed meanwhile
        return BrakeState()
    return BrakeState(stop=written + _DAMAGED_STOP_S, reason=_DAMAGED)


def _store(path: Path, state: BrakeState) -> None:
    _replace_file(path, state.dump())


def _replace_file(path: Path, content: dict[str, object]) -> None:
    """Atomic: slusne.py also reads without the lock (`stav`) and must never see half a file."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(content), encoding="utf-8")
        SYSTEM.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
