"""A real project on disk for tests: `make_project` writes the entities through the write gate."""

import contextlib
from collections.abc import Generator
from pathlib import Path

from rodokmen.model.config import ProjectConfig
from rodokmen.model.kinds import Entity, EntityKind, entity_key, kind_of
from rodokmen.project import CONFIG_FILE, Project, config_toml, init_project, load_project
from rodokmen.storage.store import Store


def make_project(tmp_path: Path, *entities: Entity, config: ProjectConfig | None = None) -> Project:
    """A new project in `tmp_path` with the entities written in one transaction.

    The integrity gate applies: a broken set raises `RodokmenError` naming the violations. The same entity may
    come more than once (chains share their source); two different ones with one ID raise `ValueError`."""
    init_project(tmp_path, "Test")
    if config is not None:
        (tmp_path / CONFIG_FILE).write_text(config_toml(config), encoding="utf-8")
    project = load_project(tmp_path)
    unique: dict[tuple[EntityKind, str], Entity] = {}
    for e in entities:
        if unique.setdefault((kind_of(e), entity_key(e)), e) != e:
            raise ValueError(f"dvě různé entity s ID {entity_key(e)}")
    with open_store(project) as store, store.transaction() as tx:
        for e in unique.values():
            tx.put(e)
    return project


@contextlib.contextmanager
def open_store(project: Project) -> Generator[Store]:
    store = Store.open(project)
    try:
        yield store
    finally:
        store.close()
