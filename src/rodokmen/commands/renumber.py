"""rodokmen renumber: a new ID after two clones took the same one."""

import re
from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import EntityId, SearchId, parse_id
from rodokmen.output import Output, with_note
from rodokmen.project import CONFIG_FILE, load_project
from rodokmen.research.current import all_stored, set_stored
from rodokmen.storage.store import Store, id_hint_for
from rodokmen.write.problems import note_failure, note_unfinished
from rodokmen.write.renumber import Renumbered, renumber

_DONE = "Přečíslováno je, příkaz znovu nepouštěj."
_NUMBERED = "přečíslovat jdou entity s číslovaným ID (os-0001, tv-000001, …); texty webu číslo nemají"


class RenumberOutput(Output):
    old: str
    new: str
    references: tuple[str, ...]
    files: tuple[str, ...]  # written and deleted
    note: str

    def as_text(self) -> str:
        lines = [f"{self.old} je nově {self.new}."]
        lines.append(f"Přepsané odkazy: {', '.join(self.references) or 'žádné'}")
        lines += ["Soubory:", *(f"  {f}" for f in self.files)]
        return with_note("\n".join(lines), self.note)


def run_renumber(start: Path, text: str) -> RenumberOutput:
    old = _parse(text)
    root = load_project(start).root
    notes = [_warning(old)]
    with Store.open(load_project(start)) as store, note_unfinished(_DONE, notes), store.transaction() as tx:
        done = renumber(store, tx, old)
    result = tx.result
    with note_failure(_DONE, notes):
        _follow_current_search(root, done)
    if re.search(rf"\b{old}\b", (root / CONFIG_FILE).read_text(encoding="utf-8")):
        notes.append(f"{CONFIG_FILE} zmiňuje {old}: ten příkaz nepřepisuje, projdi ho ručně.")
    return RenumberOutput(
        old=done.old,
        new=done.new,
        references=done.references,
        files=tuple(sorted((*result.written, *result.deleted))),
        note="\n".join(notes),
    )


def _parse(text: str) -> EntityId:
    try:
        return parse_id(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint_for(text) or _NUMBERED) from exc


def _warning(old: EntityId) -> str:
    return (
        f"Přepsal se každý odkaz na {old} v téhle kopii. To sedí jen tam, kde {old} znamená jednu entitu "
        "(na tvé větvi před sloučením); deník v log/ a zveřejněná vydání webu se nepřepisují."
    )


def _follow_current_search(root: Path, done: Renumbered) -> None:
    for path, id in all_stored(root):
        if id == done.old:
            set_stored(path, SearchId(done.new))
