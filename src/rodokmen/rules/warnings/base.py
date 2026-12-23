"""What the research rules share: the warning, the type of a rule and reads that survive a damaged database.

`check` shows warnings even when the integrity is broken, so a rule never fails on an entity that is missing,
unreadable or in two files: it skips it, the integrity rules report it.
"""

import sqlite3
from collections.abc import Callable, Iterator

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact
from rodokmen.model.ids import EntityId, parse_id
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.project import Project
from rodokmen.queries.facts import AnyFact
from rodokmen.rules.integrity import id_key
from rodokmen.storage.store import Store


class ResearchWarning(Frozen):
    rule: str
    ids: tuple[str, ...]  # the subject first
    message: str  # Czech, names the IDs
    hint: str | None = None


type WarningRule = Callable[[Store, Project], Iterator[ResearchWarning]]


class ReadOnce(Store):
    """The same database, each entity read from its file once: one check asks for the same entity in many rules.
    For the length of one check only, and never for writing: it does not notice a changed file."""

    def __init__(self, project: Project, conn: sqlite3.Connection) -> None:
        super().__init__(project, conn, lock_timeout_s=0)
        self._read_already: dict[EntityId, Entity] = {}

    def get(self, id: EntityId) -> Entity:
        entity = self._read_already.get(id)
        if entity is None:
            entity = self._read_already[id] = super().get(id)
        return entity


def find[E: Entity](store: Store, cls: type[E], id: str) -> E | None:
    """The entity, or None when it cannot be read or is of another kind."""
    entity = _get(store, id)
    return entity if isinstance(entity, cls) else None


def find_fact(store: Store, id: str) -> AnyFact | None:
    entity = _get(store, id)
    return entity if isinstance(entity, NameFact | EventFact | AttributeFact) else None


def each[E: Entity](store: Store, kind: EntityKind, cls: type[E]) -> Iterator[E]:
    """All readable entities of a kind, in ID order."""
    for id in column(store, "select id from entity where kind = ?", kind.value):
        entity = find(store, cls, id)
        if entity is not None:
            yield entity


def column(store: Store, query: str, *values: str) -> list[str]:
    """The different IDs a query over the index gives in its first column, in ID order."""
    return sorted({str(row[0]) for row in store.conn.execute(query, values)}, key=id_key)


def _get(store: Store, id: str) -> Entity | None:
    try:
        return store.get(parse_id(id))
    except RodokmenError:
        return None
