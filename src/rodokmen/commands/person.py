"""rodokmen person …: the card of a person and looking persons up."""

from pathlib import Path

from rodokmen.errors import FIND_HINT, RodokmenError
from rodokmen.model.ids import PersonId
from rodokmen.project import load_project
from rodokmen.queries.era import EraOutput, era
from rodokmen.queries.find import FindOutput, find_persons
from rodokmen.queries.person import PersonCard, person_card
from rodokmen.queries.views import DEFAULT_LIMIT
from rodokmen.storage.store import Store


def _person_id(text: str) -> PersonId:
    try:
        return PersonId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=FIND_HINT) from exc


def run_person_era(start: Path, text: str) -> EraOutput:
    id = _person_id(text)
    with Store.open(load_project(start)) as store, store.read():
        return era(store, id)


def run_person_show(start: Path, text: str, detail: bool) -> PersonCard:
    id = _person_id(text)
    project = load_project(start)
    with Store.open(project) as store, store.read():
        return person_card(store, project, id, None if detail else DEFAULT_LIMIT)


def run_person_find(start: Path, text: str, *, personas: bool, detail: bool) -> FindOutput:
    with Store.open(load_project(start)) as store, store.read():
        return find_persons(store, text, personas=personas, limit=None if detail else DEFAULT_LIMIT)
