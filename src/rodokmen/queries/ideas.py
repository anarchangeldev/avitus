"""Ideas for the stories of the family: what in the conclusions is worth a look. Reads only."""

from collections import defaultdict

from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.enums import Certainty
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.idea_data import IdeaData, IdeaPerson
from rodokmen.queries.idea_rules import RULES, TITLES, Found, IdeaKind
from rodokmen.queries.views import Clipped, clip
from rodokmen.storage.store import Store

_NOTE = (
    "Jsou to jen náměty z dat: každý ověř v zápisu (doklad u námětu), než z něj napíšeš příběh. "
    "O lidech, kteří mohou žít, nic nezveřejňuj."
)


class Idea(Frozen):
    text: str
    persons: tuple[IdeaPerson, ...]
    facts: tuple[str, ...]  # the facts and relationships it stands on
    evidence: tuple[str, ...]  # their records (or searches)
    certainty: Certainty  # of the weakest of them


class IdeaGroup(Frozen):
    kind: IdeaKind
    title: str
    ideas: Clipped[Idea]


class IdeasOutput(Output):
    groups: tuple[IdeaGroup, ...]
    note: str

    def as_text(self) -> str:
        lines: list[str] = []
        for group in self.groups:
            lines.append(f"{group.title}:")
            lines += [f"  {_row(idea)}" for idea in group.ideas.items]
            if group.ideas.more:
                lines.append(f"  … a další: {group.ideas.more} (--detail)")
        if not self.groups:
            lines.append("Zatím žádný námět: chybí přesná data nebo doložené vztahy.")
        return "\n".join([*lines, self.note])


def _row(idea: Idea) -> str:
    evidence = f"; doklad {', '.join(idea.evidence)}" if idea.evidence else ""
    return f"- {idea.text} [{', '.join(idea.facts)}{evidence}; jistota: {label(idea.certainty)}]"


def ideas(store: Store, project: Project, limit: int | None) -> IdeasOutput:
    data = IdeaData(store, project)
    found: dict[IdeaKind, list[Found]] = defaultdict(list)
    for rule in RULES:
        for one in rule(data):
            found[one.kind].append(one)
    groups = (
        IdeaGroup(kind=kind, title=TITLES[kind], ideas=_clipped(found[kind], limit))
        for kind in IdeaKind
        if kind in found
    )
    return IdeasOutput(groups=tuple(groups), note=_NOTE)


def _clipped(found: list[Found], limit: int | None) -> Clipped[Idea]:
    clipped = clip(found, limit)
    return Clipped(items=tuple(map(_idea, clipped.items)), more=clipped.more)


def _idea(found: Found) -> Idea:
    support = found.support
    return Idea(
        text=found.text.format(*map(_named, found.persons)),
        persons=found.persons,
        facts=support.ids,
        evidence=support.evidence,
        certainty=support.certainty,
    )


def _named(person: IdeaPerson) -> str:
    living = ", může žít" if person.may_live else ""
    return f"{person.name} ({person.id}{living})"
