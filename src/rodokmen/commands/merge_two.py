"""rodokmen place, source and surname merge: one entity instead of two of the same thing."""

import json
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.common import Place, Surname
from rodokmen.model.ids import EntityId
from rodokmen.model.sources import Source
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.merge_two import Mergeable, merge_two
from rodokmen.write.problems import note_unfinished

_DONE: Final = "Sloučeno je, příkaz znovu nepouštěj."


class MergeOutput(Output):
    kept: str
    removed: str
    taken: dict[str, JsonValue]
    lost: dict[str, JsonValue]
    references: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"{self.removed} je sloučené do {self.kept}."]
        if self.taken:
            lines.append(f"Převzato: {json.dumps(self.taken, ensure_ascii=False)}")
        if self.lost:
            lines.append(f"Jinak uvádělo (doplň, co chybí): {json.dumps(self.lost, ensure_ascii=False)}")
        if self.references:
            lines.append(f"Přepsané odkazy: {', '.join(self.references)}")
        return with_note("\n".join(lines), self.note)


def run_merge[E: (Place, Source, Surname)](start: Path, how: Mergeable[E], keep: str, drop: str) -> MergeOutput:
    ids = _id(how.id, keep), _id(how.id, drop)
    notes: list[str] = []
    with Store.open(load_project(start)) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = merge_two(store, tx, how, *ids, clock.now())
    return MergeOutput(**done.model_dump(), note="\n".join(notes) or None)


def _id(kind: type[EntityId], text: str) -> EntityId:
    try:
        return kind(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(kind)) from exc
