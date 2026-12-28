"""rodokmen person …: the card of a person and looking persons up."""

from pathlib import Path

from rodokmen.errors import FIND_HINT, RodokmenError
from rodokmen.model.ids import PersonId
from rodokmen.project import load_project
from rodokmen.queries.absence import AbsenceOutput, absence
from rodokmen.queries.around import AroundOutput, around
from rodokmen.queries.era import EraOutput, era
from rodokmen.queries.find import FindOutput, find_persons
from rodokmen.queries.parents import ParentsOutput, parents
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
    project = load_project(start)
    with Store.open(project) as store, store.read():
        return era(store, project, id)


def run_person_show(start: Path, text: str, detail: bool) -> PersonCard:
    id = _person_id(text)
    project = load_project(start)
    with Store.open(project) as store, store.read():
        return person_card(store, project, id, None if detail else DEFAULT_LIMIT)


def run_person_find(start: Path, text: str, *, personas: bool, detail: bool) -> FindOutput:
    with Store.open(load_project(start)) as store, store.read():
        return find_persons(store, text, personas=personas, limit=None if detail else DEFAULT_LIMIT)


def run_parents(start: Path, text: str, also: list[str]) -> ParentsOutput:
    child, others = _person_id(text), [_person_id(a) for a in also]
    with Store.open(load_project(start)) as store, store.read():
        return parents(store, child, others)


def run_absence(start: Path, text: str) -> AbsenceOutput:
    id = _person_id(text)
    project = load_project(start)
    with Store.open(project) as store, store.read():
        return absence(store, project, id)


def run_around(start: Path, text: str, detail: bool) -> AroundOutput:
    id = _person_id(text)
    with Store.open(load_project(start)) as store, store.read():
        return around(store, id, None if detail else DEFAULT_LIMIT)
