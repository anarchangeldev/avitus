"""rodokmen edit: change one existing entity."""

import sys
from pathlib import Path

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.ids import Agent, EntityId, parse_id
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint, id_hint_for
from rodokmen.write.edit import apply_update, parse_update
from rodokmen.write.problems import note_unfinished


class EditOutput(Output):
    id: EntityId
    written: tuple[str, ...]  # empty = the update changed nothing
    note: str | None = None  # the update is written, but the commit did not finish

    def as_text(self) -> str:
        if not self.written:
            return f"{self.id} beze změny, nic se nezapsalo"
        return with_note(f"Upraveno {self.id}: {', '.join(self.written)}", self.note)


def read_input(source: str) -> bytes:
    """The content of a file; `-` = standard input."""
    if source == "-":
        return sys.stdin.buffer.read()
    try:
        return Path(source).read_bytes()
    except OSError as exc:
        raise RodokmenError(
            "input_unreadable", f"Vstup {source} nejde přečíst: {exc.strerror}", hint="zkontroluj cestu; - čte stdin"
        ) from exc


def run_edit(start: Path, id: str, data: bytes, by: str) -> EditOutput:
    try:
        entity_id = parse_id(id)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint_for(id) or id_hint(EntityId)) from exc
    update = parse_update(entity_id, data)
    notes: list[str] = []
    with Store.open(load_project(start)) as store:
        with note_unfinished("Úprava je zapsaná, znovu ji neposílej.", notes), store.transaction() as tx:
            apply_update(tx, update, Agent(by), clock.now())
        return EditOutput(id=entity_id, written=tx.result.written, note="\n".join(notes) or None)
