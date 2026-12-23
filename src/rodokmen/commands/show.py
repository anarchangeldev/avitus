"""rodokmen show <id> and rodokmen lineage [<os>]: reading entities and the ancestors of a person."""

from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import PersonId
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.lineage import (
    AncestorLine,
    UnknownSexParent,
    ancestor_line,
    generation,
    numbered_ancestors,
    unknown_sex_parents,
)
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.show import ShowOutput, listed, show
from rodokmen.queries.views import DEFAULT_LIMIT, Clipped, clip
from rodokmen.storage.store import Store

_ROOT_HINT = "nastav ji: rodokmen setup --root os-0001, nebo zadej osobu: rodokmen lineage os-0001"


class LineageOutput(Output):
    root: PersonId
    redirected_from: str | None  # the merged ID that was asked for (argument or root_person)
    ancestors: Clipped[AncestorLine]  # the root first, by the smallest Kekulé number
    unknown_sex: tuple[UnknownSexParent, ...]  # parents left out of the line, and their ancestors with them

    def as_text(self) -> str:
        moved = f" (přesměrováno z {self.redirected_from})" if self.redirected_from else ""
        lines = [f"Předci {self.root}{moved}:", listed(self.ancestors, _line_text, "\n")]
        if self.unknown_sex:
            lines.append("V linii chybí rodiče bez určeného pohlaví (a s nimi jejich předci):")
            lines += map(_unknown_text, self.unknown_sex)
        return "\n".join(lines)


def _unknown_text(left: UnknownSexParent) -> str:
    who = left.parent
    return f"- {who.id} {who.name}, rodič {left.child} – doplň pohlaví: rodokmen edit {who.id}"


def _line_text(line: AncestorLine) -> str:
    numbers = ", ".join(map(str, line.kekule))
    return f"{numbers}  {line.person.id} {line.person.name} {line.person.years}".rstrip()


def run_show(start: Path, id: str, detail: bool) -> ShowOutput:
    with Store.open(load_project(start)) as store, store.read():
        resolved = resolve_id(store, id)
        # `show` follows the redirect itself, so it gets the asked ID and reports `redirected_from`
        return show(store, resolved.redirected_from or resolved.id, None if detail else DEFAULT_LIMIT)


def run_lineage(start: Path, person: str | None, generations: int | None, detail: bool) -> LineageOutput:
    project = load_project(start)
    asked = person or project.config.root_person
    if asked is None:
        raise RodokmenError("usage", "Projekt nemá kořenovou osobu.", _ROOT_HINT)
    with Store.open(project) as store, store.read():
        resolved = resolve_id(store, str(asked))
        root = resolved.id
        if not isinstance(root, PersonId):
            raise RodokmenError("wrong_kind", f"{root} není osoba.", 'rodokmen person find "jméno"')
        found = [
            (who, numbers)
            for who, numbers in numbered_ancestors(store, root)
            if generations is None or generation(numbers) <= generations
        ]
        shown = clip(found, None if detail else DEFAULT_LIMIT)
        lines = tuple(ancestor_line(store, who, numbers) for who, numbers in shown.items)
        below = {who for who, numbers in found if generations is None or generation(numbers) < generations}
        unknown = unknown_sex_parents(store, below)
    moved = str(resolved.redirected_from) if resolved.redirected_from else None
    return LineageOutput(
        root=root, redirected_from=moved, ancestors=Clipped(items=lines, more=shown.more), unknown_sex=unknown
    )
