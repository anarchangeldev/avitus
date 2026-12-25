"""rodokmen surname similar: surnames that may be one family."""

from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SurnameId
from rodokmen.project import load_project
from rodokmen.queries.similar_names import SimilarOutput, similar_surnames
from rodokmen.queries.views import DEFAULT_LIMIT
from rodokmen.storage.store import Store, id_hint


def run_similar(start: Path, surname: str | None, detail: bool) -> SimilarOutput:
    id = None if surname is None else _id(surname)
    with Store.open(load_project(start)) as store, store.read():
        return similar_surnames(store, id, None if detail else DEFAULT_LIMIT)


def _id(text: str) -> SurnameId:
    try:
        return SurnameId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(SurnameId)) from exc
