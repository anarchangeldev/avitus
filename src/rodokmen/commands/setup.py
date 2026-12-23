"""rodokmen setup: the two values of rodokmen.toml every project needs before its website can be made."""

from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import PersonId
from rodokmen.output import Output
from rodokmen.project import load_project, set_root_person, set_site_title
from rodokmen.storage.store import Store, id_hint


class SetupOutput(Output):
    root_person: PersonId | None
    title: str | None

    def as_text(self) -> str:
        return f"Hlavní osoba: {self.root_person or 'není'}\nNázev webu: {self.title or 'není'}"


def run_setup(start: Path, root: str | None, title: str | None) -> SetupOutput:
    if root is None and not title:
        raise RodokmenError("usage", "Není co nastavit.", 'Např. rodokmen setup --root os-0001 --title "Rodokmen …"')
    project = load_project(start)
    if root is not None:
        try:
            person = PersonId(root)
        except ValueError as exc:
            raise RodokmenError("bad_id", str(exc), hint=id_hint(PersonId)) from exc
        with Store.open(project) as store, store.read():
            store.get(person)  # not_found
        set_root_person(project.root, person)
    if title:
        set_site_title(project.root, title)
    config = load_project(project.root).config
    return SetupOutput(root_person=config.root_person, title=config.site.title if config.site else None)
