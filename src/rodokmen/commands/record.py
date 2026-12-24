"""rodokmen record: merge two of the same entry, or prepare a request for help with reading one."""

import json
from pathlib import Path

from pydantic import JsonValue

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.ids import PersonaId, RecordId
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.queries.ask_reading import AskReadingOutput, ask_reading
from rodokmen.queries.resolve import resolve_id
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.merge_record import merge_record
from rodokmen.write.problems import note_unfinished

_DONE = "Sloučeno je, příkaz znovu nepouštěj."


class RecordMergeOutput(Output):
    kept: RecordId
    removed: RecordId
    joined: dict[PersonaId, PersonaId]
    moved: tuple[PersonaId, ...]
    lost: dict[str, dict[str, JsonValue]]
    references: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"{self.removed} je sloučené do {self.kept}, doklady a snímky jsou pohromadě."]
        if self.joined:
            lines.append(f"Tytéž persony: {', '.join(f'{old} → {new}' for old, new in self.joined.items())}")
        if self.moved:
            lines.append(f"Persony, které v {self.kept} chyběly: {', '.join(self.moved)}")
        if self.lost:
            lines.append("Jinak uvádělo (doplň, co chybí):")
            lines += [f"- {id}: {json.dumps(said, ensure_ascii=False)}" for id, said in self.lost.items()]
        if self.references:
            lines.append(f"Přepsané odkazy: {', '.join(self.references)}")
        return with_note("\n".join(lines), self.note)


def run_record_merge(start: Path, keep: str, drop: str) -> RecordMergeOutput:
    ids = _id(keep), _id(drop)
    notes: list[str] = []
    with Store.open(load_project(start)) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = merge_record(store, tx, *ids, clock.now())
    return RecordMergeOutput(**done.model_dump(), note="\n".join(notes) or None)


def _id(text: str) -> RecordId:
    try:
        return RecordId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(RecordId)) from exc


def run_record_ask(start: Path, record: str, language: str | None) -> AskReadingOutput:
    project = load_project(start)
    with Store.open(project) as store, store.read():
        id = resolve_id(store, record).id
        if not isinstance(id, RecordId):
            raise RodokmenError("wrong_kind", f"{id} není zápis.", "zadej ci-…")
        return ask_reading(store, project, id, language)
