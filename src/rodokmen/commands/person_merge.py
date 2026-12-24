"""rodokmen person merge: one person instead of two entries of the same human being."""

from pathlib import Path
from typing import Final

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import FactId, PersonId
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.merge_person import merge_person
from rodokmen.write.problems import note_unfinished

_DONE: Final = "Sloučeno je, příkaz znovu nepouštěj."


class PersonMergeOutput(Output):
    kept: PersonId
    removed: PersonId
    same_facts: tuple[tuple[FactId, FactId], ...]
    conflicts: tuple[FactKind, ...]
    joined: dict[str, str]
    references: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"{self.removed} je sloučená do {self.kept}, fakta, zápisy i příbuzní jsou pohromadě."]
        if self.joined:
            lines.append(f"Společné vazby: {', '.join(f'{old} → {new}' for old, new in self.joined.items())}")
        if self.same_facts:
            lines.append("Tvrzení, která říkají totéž (rodokmen fact merge):")
            lines += [f"- {a} {b}" for a, b in self.same_facts]
        if self.conflicts:
            lines.append(f"Víc různých hodnot, vyber (rodokmen prefer): {', '.join(label(k) for k in self.conflicts)}")
        if self.references:
            lines.append(f"Přepsané odkazy: {', '.join(self.references)}")
        return with_note("\n".join(lines), self.note)


def run_person_merge(start: Path, keep: str, drop: str) -> PersonMergeOutput:
    ids = _id(keep), _id(drop)
    project = load_project(start)
    notes: list[str] = []
    with Store.open(project) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = merge_person(store, tx, project.config, *ids, clock.now())
    return PersonMergeOutput(**done.model_dump(), note="\n".join(notes) or None)


def _id(text: str) -> PersonId:
    try:
        return PersonId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(PersonId)) from exc
