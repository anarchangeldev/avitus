"""rodokmen ideas: what in the data could make a story."""

from pathlib import Path

from rodokmen.project import load_project
from rodokmen.queries.book_map import BookMapOutput, book_map
from rodokmen.queries.godparents import GodparentsOutput, godparents
from rodokmen.queries.houses import HousesOutput, houses
from rodokmen.queries.ideas import IdeasOutput, ideas
from rodokmen.queries.rereads import RereadsOutput, rereads
from rodokmen.queries.views import DEFAULT_LIMIT
from rodokmen.storage.store import Store


def run_ideas(start: Path, detail: bool) -> IdeasOutput:
    project = load_project(start)
    with Store.open(project) as store, store.read():
        return ideas(store, project, None if detail else DEFAULT_LIMIT)


def run_godparents(start: Path, detail: bool) -> GodparentsOutput:
    with Store.open(load_project(start)) as store, store.read():
        return godparents(store, None if detail else DEFAULT_LIMIT)


def run_rereads(start: Path, detail: bool) -> RereadsOutput:
    project = load_project(start)
    with Store.open(project) as store, store.read():
        return rereads(store, project, None if detail else DEFAULT_LIMIT)


def run_book_map(start: Path, place: str | None, surname: str | None, detail: bool) -> BookMapOutput:
    with Store.open(load_project(start)) as store, store.read():
        return book_map(store, place, None if detail else DEFAULT_LIMIT, surname=surname)


def run_houses(
    start: Path, place: str | None, number: str | None, *, surname: str | None, unsure: bool, detail: bool
) -> HousesOutput:
    with Store.open(load_project(start)) as store, store.read():
        return houses(store, place, number, None if detail else DEFAULT_LIMIT, surname=surname, unsure=unsure)
