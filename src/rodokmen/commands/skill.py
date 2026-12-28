"""rodokmen skill install: the skill for Claude, copied from the package into the project.

The folder carries a marker with the list of the files this command put there. Only a folder with the marker is
changed, and only files on the list are removed once the skill has them no more: what a person added stays.

With it goes the guard of the archives, hooks in the settings of the project. Settings that are there already belong to
the person: they are never changed, only a guard missing in them is said."""

import contextlib
import shutil
from pathlib import Path, PurePosixPath
from typing import Final

import rodokmen
from rodokmen.errors import RodokmenError
from rodokmen.model.base import FilePath
from rodokmen.output import Output, with_note
from rodokmen.project import load_project

HOOKS: Final = Path(rodokmen.__file__).parent / "net" / "hooks.json"
SETTINGS: Final = Path(".claude/settings.json")
_GUARDS: Final = ('brake guard"', 'brake guard --browser"')
PACKAGED: Final = Path(rodokmen.__file__).parent / "skill"
TARGET: Final = Path(".claude/skills/rodokmen")
MARKER_FILE: Final = ".rodokmen-skill"
_MARKER: Final = "# rodokmen-skill v1: složku spravuje `rodokmen skill install`, úpravy těchto souborů přepíše"


class SkillOutput(Output):
    folder: FilePath
    installed: int
    removed: tuple[str, ...]
    guard_added: bool = False
    note: str | None = None

    def as_text(self) -> str:
        gone = f", smazané: {', '.join(self.removed)}" if self.removed else ""
        added = f" Hlídač archivů je zapnutý v {SETTINGS.as_posix()}." if self.guard_added else ""
        return with_note(f"Skill je v {self.folder} (souborů: {self.installed}{gone}).{added}", self.note)


def packaged_files() -> tuple[str, ...]:
    files = (p.relative_to(PACKAGED) for p in PACKAGED.rglob("*") if p.is_file())
    return tuple(sorted(f.as_posix() for f in files if not any(part.startswith((".", "__")) for part in f.parts)))


def run_skill_install(start: Path, *, replace: bool = False) -> SkillOutput:
    return install_skill(load_project(start, check_format=False).root, replace=replace)


def install_skill(root: Path, *, replace: bool = False) -> SkillOutput:
    folder = root / TARGET
    before = _ours(folder)
    if before is None:
        if not replace:
            leads = f" (odkaz na {folder.resolve()})" if folder.is_symlink() else ""
            raise RodokmenError(
                "skill_exists",
                f"{folder}{leads} už existuje a nezaložil ji tenhle příkaz; nic jsem nezměnil.",
                "zkontroluj, že v ní není nic tvého, a pusť `rodokmen skill install --replace`: celou ji nahradí",
            )
        _remove(folder)
        before = ()
    files = packaged_files()
    folder.mkdir(parents=True, exist_ok=True)
    _mark(folder, {*before, *files})  # first: an install cut short is still ours
    for name in files:
        _copy(folder, name)
    gone = tuple(name for name in before if name not in files and _forget(folder, name))
    _mark(folder, files)
    added = _add_guard(root)
    note = None if added or _has_guard(root) else _guard_is_missing()
    return SkillOutput(folder=folder, installed=len(files), removed=gone, guard_added=added, note=note)


def _add_guard(root: Path) -> bool:
    settings = root / SETTINGS
    if settings.exists() or settings.is_symlink():
        return False
    shutil.copyfile(HOOKS, settings)
    return True


def _guard_is_missing() -> str:
    settings = SETTINGS.as_posix()
    return f"Hlídač archivů není zapnutý: {settings} už máš, tak ho neměním. Doplň do něj hooky ze souboru {HOOKS}."


def _has_guard(root: Path) -> bool:
    text = ""
    for name in (SETTINGS, SETTINGS.with_name("settings.local.json")):
        with contextlib.suppress(OSError, UnicodeDecodeError):
            text += (root / name).read_text(encoding="utf-8")
    return all(guard in text for guard in _GUARDS)


def _ours(folder: Path) -> tuple[str, ...] | None:
    """The files on the list of the marker, nothing for a missing or an empty folder; None for a foreign one."""
    if folder.is_symlink():
        return None
    if not folder.exists():
        return ()
    if not folder.is_dir():
        return None
    marker = folder / MARKER_FILE
    try:
        lines = [] if marker.is_symlink() else marker.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        lines = []
    if not lines or not lines[0].startswith("# rodokmen-skill "):
        return None if any(folder.iterdir()) else ()
    return tuple(name for name in lines[1:] if _is_inner(name))


def _is_inner(name: str) -> bool:
    """The marker is a file anybody can edit: it must not lead out of the folder."""
    path = Path(name)  # not a POSIX one: Windows has more ways out
    return bool(path.parts) and not path.anchor and ".." not in path.parts


def _mark(folder: Path, files: set[str] | tuple[str, ...]) -> None:
    (folder / MARKER_FILE).write_text("\n".join((_MARKER, *sorted(files))) + "\n", encoding="utf-8", newline="\n")


def _copy(folder: Path, name: str) -> None:
    target = folder / name
    for parent in reversed(target.relative_to(folder).parents[:-1]):
        if (folder / parent).is_symlink() or (folder / parent).is_file():
            _remove(folder / parent)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() or target.is_dir():
        _remove(target)
    shutil.copyfile(PACKAGED / name, target)


def _forget(folder: Path, name: str) -> bool:
    """Remove a file the skill no longer has, and the folders it leaves empty; False when it was not there."""
    target = folder / name
    parents = [folder / parent for parent in PurePosixPath(name).parents if parent.parts]
    if any(p.is_symlink() for p in parents) or not (target.is_symlink() or target.is_file()):
        return False
    target.unlink()
    for parent in parents:
        if any(parent.iterdir()):
            break
        parent.rmdir()
    return True


def _remove(path: Path) -> None:
    """A symlink itself, never what it leads to."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()
