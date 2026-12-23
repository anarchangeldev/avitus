"""rodokmen fact merge: one fact instead of two that say the same."""

import json
from pathlib import Path

from pydantic import JsonValue

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.ids import FactId
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.merge_fact import merge_fact
from rodokmen.write.problems import note_unfinished

_DONE = "Sloučeno je, příkaz znovu nepouštěj."


class FactMergeOutput(Output):
    kept: FactId
    removed: FactId
    lost: dict[str, JsonValue]
    references: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"{self.removed} je sloučené do {self.kept}, doklady jsou pohromadě."]
        if self.lost:
            lines.append(f"Jinak uvádělo (doplň, co chybí): {json.dumps(self.lost, ensure_ascii=False)}")
        if self.references:
            lines.append(f"Přepsané odkazy: {', '.join(self.references)}")
        return with_note("\n".join(lines), self.note)


def run_fact_merge(start: Path, keep: str, drop: str) -> FactMergeOutput:
    ids = _id(keep), _id(drop)
    notes: list[str] = []
    with Store.open(load_project(start)) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = merge_fact(store, tx, *ids, clock.now())
    return FactMergeOutput(**done.model_dump(), note="\n".join(notes) or None)


def _id(text: str) -> FactId:
    try:
        return FactId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(FactId)) from exc
