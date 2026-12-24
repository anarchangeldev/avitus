"""rodokmen source merge: one source instead of two of the same book."""

import json
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SourceId
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.merge_source import merge_source
from rodokmen.write.problems import note_unfinished

_DONE: Final = "Sloučeno je, příkaz znovu nepouštěj."


class SourceMergeOutput(Output):
    kept: SourceId
    removed: SourceId
    lost: dict[str, JsonValue]
    references: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"{self.removed} je sloučené do {self.kept}, zápisy a pokrytí jsou pohromadě."]
        if self.lost:
            lines.append(f"Jinak uvádělo (doplň, co chybí): {json.dumps(self.lost, ensure_ascii=False)}")
        if self.references:
            lines.append(f"Přepsané odkazy: {', '.join(self.references)}")
        return with_note("\n".join(lines), self.note)


def run_source_merge(start: Path, keep: str, drop: str) -> SourceMergeOutput:
    ids = _id(keep), _id(drop)
    notes: list[str] = []
    with Store.open(load_project(start)) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = merge_source(store, tx, *ids, clock.now())
    return SourceMergeOutput(**done.model_dump(), note="\n".join(notes) or None)


def _id(text: str) -> SourceId:
    try:
        return SourceId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(SourceId)) from exc
