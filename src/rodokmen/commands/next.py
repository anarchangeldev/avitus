"""rodokmen next: which research paths to take now."""

from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import PersonId
from rodokmen.project import load_project
from rodokmen.queries.next import NextOutput, next_paths
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import DEFAULT_LIMIT
from rodokmen.storage.store import Store


def run_next(start: Path, family: str | None, detail: bool) -> NextOutput:
    with Store.open(load_project(start)) as store, store.read():
        person = _person(store, family) if family is not None else None
        return next_paths(store, person, None if detail else DEFAULT_LIMIT)


def _person(store: Store, text: str) -> PersonId:
    found = resolve_id(store, text).id
    if not isinstance(found, PersonId):
        raise RodokmenError("wrong_kind", f"{found} není osoba.", hint='rodokmen person find "jméno"')
    return found
