"""A real project on disk for tests: `make_project` writes the entities through the write gate."""

import contextlib
from collections.abc import Generator
from pathlib import Path, PurePosixPath
from typing import Final
from unittest import mock

from rodokmen.model.config import ProjectConfig
from rodokmen.model.kinds import Entity, EntityKind, entity_key, kind_of
from rodokmen.project import CONFIG_FILE, Project, config_toml, init_project, load_project
from rodokmen.storage import store as store_module
from rodokmen.storage.store import Store
from tests.clone import clone

_MANY: Final = 50


class Finished:
    """Larger projects this process was asked for more than once: writing hundreds of files again for every test was
    a good part of the time of the suite. `conftest` says where to keep them."""

    folder: Path | None = None
    made: Final = dict[tuple[tuple[Entity, ...], str], Path | None]()  # None: asked for once, not kept


def make_project(tmp_path: Path, *entities: Entity, config: ProjectConfig | None = None) -> Project:
    """A new project in `tmp_path` with the entities written in one transaction.

    The integrity gate applies: a broken set raises `RodokmenError` naming the violations. The same entity may
    come more than once (chains share their source); two different ones with one ID raise `ValueError`."""
    folder = Finished.folder
    if folder is None or len(entities) < _MANY or (tmp_path.exists() and any(tmp_path.iterdir())):
        return _write(tmp_path, entities, config)
    key = entities, "" if config is None else config_toml(config)
    if key not in Finished.made:
        Finished.made[key] = None
        return _write(tmp_path, entities, config)
    done = Finished.made[key]
    if done is None:
        done = folder / str(sum(kept is not None for kept in Finished.made.values()))
        _write(done, entities, config)
        Finished.made[key] = done
    tmp_path.mkdir(exist_ok=True)
    for item in done.iterdir():
        clone(item, tmp_path / item.name)
    return load_project(tmp_path)


def _write(tmp_path: Path, entities: tuple[Entity, ...], config: ProjectConfig | None) -> Project:
    init_project(tmp_path, "Test")
    if config is not None:
        (tmp_path / CONFIG_FILE).write_text(config_toml(config), encoding="utf-8")
    project = load_project(tmp_path)
    unique: dict[tuple[EntityKind, str], Entity] = {}
    for e in entities:
        if unique.setdefault((kind_of(e), entity_key(e)), e) != e:
            raise ValueError(f"dvě různé entity s ID {entity_key(e)}")
    plainly = mock.patch.object(store_module, "commit_files", _write_plainly)
    with plainly, open_store(project) as store, store.transaction() as tx:
        for e in unique.values():
            tx.put(e)
    return project


def _write_plainly(
    root: Path,
    writes: tuple[tuple[PurePosixPath, bytes], ...],
    deletes: tuple[PurePosixPath, ...],
    *,
    keep_journal: bool = False,
) -> None:
    """`commit_files` without the journal: nothing reads a project that is only being made, and three file operations
    in place of one took a good part of the suite, above all on Windows."""
    for folder in {(root / rel).parent for rel, _ in writes}:
        folder.mkdir(parents=True, exist_ok=True)
    for rel, data in writes:
        (root / rel).write_bytes(data)


@contextlib.contextmanager
def open_store(project: Project) -> Generator[Store]:
    store = Store.open(project)
    try:
        yield store
    finally:
        store.close()
