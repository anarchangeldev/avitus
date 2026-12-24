"""rodokmen person split: two people instead of one entry that joined them by mistake."""

from pathlib import Path
from typing import Final

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.ids import Agent, PersonaId, PersonId, RecordId, parse_id
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.problems import note_unfinished
from rodokmen.write.split_person import split_person

_DONE: Final = "Rozdělené je, příkaz znovu nepouštěj."


class PersonSplitOutput(Output):
    kept: PersonId
    created: PersonId
    personas: tuple[PersonaId, ...]
    moved: tuple[str, ...]
    both: dict[str, str]
    unclear: tuple[str, ...]
    mentions: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"Z {self.kept} se oddělila nová osoba {self.created} se zápisy: {', '.join(self.personas)}."]
        if self.moved:
            lines.append(f"Přešlo na ni: {', '.join(self.moved)}")
        if self.both:
            pairs = ", ".join(f"{old} a {new}" for old, new in self.both.items())
            lines.append(f"Mají obě, každá se svým dokladem: {pairs}")
        if self.unclear:
            lines.append(f"Zůstalo, ale doklad jmenuje oba, rozhodni: {', '.join(self.unclear)}")
        if self.mentions:
            lines.append(f"Projdi, koho z nich myslí: {', '.join(self.mentions)}")
        return with_note("\n".join(lines), self.note)


def run_person_split(start: Path, person: str, chosen: list[str], reason: str, by: str) -> PersonSplitOutput:
    if not reason.strip():
        raise RodokmenError("usage", "Napiš důvod, proč to jsou dva lidé.", "--reason „…“")
    try:
        id = PersonId(person)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(PersonId)) from exc
    entries = tuple(_entry(text) for text in chosen)
    notes: list[str] = []
    with Store.open(load_project(start)) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = split_person(store, tx, id, entries, reason.strip(), Agent(by), clock.now())
    return PersonSplitOutput(**done.model_dump(), note="\n".join(notes) or None)


def _entry(text: str) -> PersonaId | RecordId:
    try:
        id = parse_id(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(PersonaId)) from exc
    if not isinstance(id, PersonaId | RecordId):
        raise RodokmenError("bad_id", f"{text} není persona ani zápis.", "zadej vy-… nebo ci-…")
    return id
