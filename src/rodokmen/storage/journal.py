"""Atomic multi-file commit with a roll-forward journal (typy.md 9.10).

Every new content goes to a temporary file next to its target first. Only then the journal (`tmp → target`
renames and deletes) is written and synced; its appearance is the commit point. After it the operations run and
the journal is deleted (by `commit_files`, or with `keep_journal` by the caller after its own commit). A crash
before the journal leaves the old state (the temporary files are swept by `recover`); a crash after it is
finished by `recover` at the start of the next command.

Callers hold the write lock (`storage.lock`) around both functions.
"""

import contextlib
import os
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from rodokmen.durable import full_sync, sync_dirs
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.project import CONFIG_FILE
from rodokmen.storage.layout import DATA_DIR
from rodokmen.system import SYSTEM

JOURNAL = ".rodokmen/journal.json"
_TMP_SUFFIX = ".tmp"


class ReplaceOp(Frozen):
    op: Literal["replace"] = "replace"
    tmp: PurePosixPath
    target: PurePosixPath


class DeleteOp(Frozen):
    op: Literal["delete"] = "delete"
    target: PurePosixPath


type JournalOp = Annotated[ReplaceOp | DeleteOp, Field(discriminator="op")]


class Journal(Frozen):
    version: Literal[1] = 1
    ops: tuple[JournalOp, ...]


def tmp_path(target: PurePosixPath) -> PurePosixPath:
    """`<dir>/.<name>.tmp`: a dotfile, so the index and `iter_entity_files` skip it."""
    return target.parent / f".{target.name}{_TMP_SUFFIX}"


def commit_files(
    root: Path,
    writes: tuple[tuple[PurePosixPath, bytes], ...],
    deletes: tuple[PurePosixPath, ...],
    *,
    keep_journal: bool = False,
) -> None:
    """Write and delete files under `root` all or nothing (paths relative, POSIX).

    With `keep_journal` the journal stays after the operations; the caller deletes it with `clear_journal` once
    its own bookkeeping (the index) is committed, so a crash in between is seen by the next `recover`."""
    for rel in (*(p for p, _ in writes), *deletes):
        _check_relative(rel)
    replaces: list[ReplaceOp] = []
    try:
        for target, data in writes:
            (root / target).parent.mkdir(parents=True, exist_ok=True)
            replaces.append(ReplaceOp(tmp=tmp_path(target), target=target))  # first: a half-written tmp goes too
            _write_synced(root / replaces[-1].tmp, data)
        sync_dirs(_dirs(root, (op.tmp for op in replaces)))  # data and tmp entries are durable before the journal
    except BaseException:
        for op in replaces:
            (root / op.tmp).unlink(missing_ok=True)
        raise
    journal = Journal(ops=(*replaces, *(DeleteOp(target=t) for t in deletes)))
    journal_path = root / JOURNAL
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    journal_tmp = Path(str(journal_path) + _TMP_SUFFIX)
    _write_synced(journal_tmp, journal.model_dump_json().encode(), full_sync)
    SYSTEM.replace(journal_tmp, journal_path)
    sync_dirs((journal_path.parent,))  # commit point
    _run(root, journal)
    if not keep_journal:
        clear_journal(root)


def clear_journal(root: Path) -> None:
    journal_path = root / JOURNAL
    journal_path.unlink(missing_ok=True)
    sync_dirs((journal_path.parent,))


def recover(
    root: Path, before_clear: Callable[[tuple[PurePosixPath, ...]], None] | None = None
) -> tuple[PurePosixPath, ...]:
    """Finish an interrupted commit; returns the targets of its operations (empty = nothing was pending).

    `before_clear` gets the targets after the operations ran and before the journal is deleted (the caller's
    bookkeeping about them must be durable while the journal still exists; a crash in between repeats it).

    Without a journal, temporary files under `data/` and the one of rodokmen.toml (`migrate`) in `root` are
    leftovers of a commit that never reached its journal: they are deleted. An unreadable journal raises
    `journal_invalid` and changes nothing."""
    journal_path = root / JOURNAL
    Path(str(journal_path) + _TMP_SUFFIX).unlink(missing_ok=True)
    targets: tuple[PurePosixPath, ...] = ()
    if journal_path.exists():
        try:
            journal = Journal.model_validate_json(journal_path.read_bytes())
        except (OSError, ValidationError) as exc:
            raise RodokmenError(
                "journal_invalid",
                f"Žurnál nedokončeného zápisu {journal_path} nejde přečíst: {exc}",
                hint=f"prohlédni {journal_path} a soubory, které jmenuje; pak ho smaž a spusť příkaz znovu",
            ) from exc
        _run(root, journal)
        targets = tuple(op.target for op in journal.ops)
        if before_clear is not None:
            before_clear(targets)
        clear_journal(root)
    (root / tmp_path(PurePosixPath(CONFIG_FILE))).unlink(missing_ok=True)  # the only root-level target (`migrate`)
    data = root / DATA_DIR
    if data.is_dir():
        for orphan in data.rglob(f".*{_TMP_SUFFIX}"):
            orphan.unlink(missing_ok=True)
    return targets


def _run(root: Path, journal: Journal) -> None:
    """Carry out the operations; repeatable (a rename whose tmp is gone already happened)."""
    for op in journal.ops:
        match op:
            case ReplaceOp():
                with contextlib.suppress(FileNotFoundError):
                    SYSTEM.replace(root / op.tmp, root / op.target)
            case DeleteOp():
                (root / op.target).unlink(missing_ok=True)
    sync_dirs(_dirs(root, (op.target for op in journal.ops)))


def _dirs(root: Path, targets: Iterable[PurePosixPath]) -> list[Path]:
    return sorted({(root / t).parent for t in targets if (root / t).parent.is_dir()})


def _write_synced(path: Path, data: bytes, sync: Callable[[int], None] | None = None) -> None:
    """Plain `os.fsync` for one of many data files: the full sync that follows carries them all."""
    with path.open("wb") as f:
        f.write(data)
        f.flush()
        (sync or os.fsync)(f.fileno())  # not a default: looked up when called


def _check_relative(rel: PurePosixPath) -> None:
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError(f"{rel} není relativní cesta uvnitř projektu")
