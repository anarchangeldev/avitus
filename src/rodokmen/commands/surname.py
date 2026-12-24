"""rodokmen surname similar and merge: surnames that may be one family, and one surname instead of two."""

import json
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SurnameId
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.queries.similar_names import SimilarOutput, similar_surnames
from rodokmen.queries.views import DEFAULT_LIMIT
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.merge_surname import merge_surname
from rodokmen.write.problems import note_unfinished

_DONE: Final = "Sloučeno je, příkaz znovu nepouštěj."


class SurnameMergeOutput(Output):
    kept: SurnameId
    removed: SurnameId
    stems: tuple[str, ...]
    lost: dict[str, JsonValue]
    references: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"{self.removed} je sloučené do {self.kept}."]
        if self.stems:
            lines.append(f"Podoby převzaté ze zápisů: {', '.join(self.stems)}")
        if self.lost:
            lines.append(f"Jinak uvádělo (doplň, co chybí): {json.dumps(self.lost, ensure_ascii=False)}")
        if self.references:
            lines.append(f"Přepsané odkazy: {', '.join(self.references)}")
        return with_note("\n".join(lines), self.note)


def run_similar(start: Path, surname: str | None, detail: bool) -> SimilarOutput:
    id = None if surname is None else _id(surname)
    with Store.open(load_project(start)) as store, store.read():
        return similar_surnames(store, id, None if detail else DEFAULT_LIMIT)


def run_surname_merge(start: Path, keep: str, drop: str) -> SurnameMergeOutput:
    ids = _id(keep), _id(drop)
    notes: list[str] = []
    with Store.open(load_project(start)) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = merge_surname(store, tx, *ids, clock.now())
    return SurnameMergeOutput(**done.model_dump(), note="\n".join(notes) or None)


def _id(text: str) -> SurnameId:
    try:
        return SurnameId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(SurnameId)) from exc
