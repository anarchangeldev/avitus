"""Who is living, for the check of the release: read from the files of the database once more.

Only the rule is common (`rules.privacy`). The composer takes the living from one place; were that place wrong, or the
index behind it, a check that asked it as well would let everything through.
"""

import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Final, NamedTuple

from pydantic import TypeAdapter

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import Couple, Fact, Identification, NameFact, ParentChild, Person
from rodokmen.model.enums import Certainty, FactKind
from rodokmen.model.ids import PersonId
from rodokmen.model.sources import Persona, Record
from rodokmen.project import Project
from rodokmen.queries.facts import name_text
from rodokmen.rules.name_claims import NameOwners
from rodokmen.rules.old_people import Entities, Named, everybody, is_of_old_day
from rodokmen.rules.privacy import BIRTHS, DEATHS, is_private, limits_of
from rodokmen.site.release_text import Known

_LIFE: Final = (*BIRTHS, *DEATHS)
_FACT: Final = TypeAdapter[Fact](Fact)

type _Fields = dict[str, Any]


class People(NamedTuple):
    private: frozenset[PersonId]
    partners: frozenset[str]  # names of partners who are no persons of the database
    known: Known  # the names of the dead and the labels of lines
    old_records: frozenset[str]  # written so long ago that nobody living is in them
    everybody: tuple[Named, ...]  # whose name may stand in a text, and whether they were born long ago
    owners: NameOwners  # of `everybody`


def people_of(project: Project, today: date | None = None) -> People:
    facts: defaultdict[str, list[Fact]] = defaultdict(list)
    called: list[Fact] = []
    names_of: defaultdict[str, set[str]] = defaultdict(set)
    for fact in _files(project.root, "fact"):
        if fact["kind"] == FactKind.NAME and not fact.get("negated"):
            name = NameFact.model_validate(fact)
            called.append(name)
            if name.certainty is not Certainty.DISPROVED:
                names_of[name.person].add(name_text(name.value.name))
        if fact["kind"] in _LIFE:
            facts[fact["person"]].append(_FACT.validate_python(fact))
    today = today or clock.now().date()
    limits = limits_of(project.config, today)
    people = [Person.model_validate(person) for person in _files(project.root, "person")]
    private = {person.id for person in people if is_private(person, facts[person.id], limits)}
    couples = [Couple.model_validate(couple) for couple in _files(project.root, "couple")]
    entities = Entities(
        people, [*called, *(f for of in facts.values() for f in of)], couples,
        [ParentChild.model_validate(x) for x in _files(project.root, "parent_child")],
        [Identification.model_validate(x) for x in _files(project.root, "identification")],
        [Persona.model_validate(x) for x in _files(project.root, "persona")],
        [Record.model_validate(x) for x in _files(project.root, "record")],
    )  # fmt: skip
    old = frozenset(str(record.id) for record in entities.records if is_of_old_day(record, today))
    for person in people:
        if person.display_name:
            names_of[person.id].add(person.display_name)
    dead: dict[str, frozenset[str]] = {
        p.id: frozenset(n for n in names_of[p.id] if " " in n) for p in people if p.id not in private
    }
    surnames = (Surname.model_validate(surname) for surname in _files(project.root, "surname"))
    called_so = everybody(entities, private, today)
    owners = NameOwners(called_so)
    known = Known(dead, {str(s.id): s.family_label or s.name for s in surnames}, owners)
    partners = frozenset(name_text(c.partner_name) for c in couples if c.partner_name is not None)
    return People(frozenset(private), partners, known, old, called_so, owners)


def _files(root: Path, kind: str) -> list[_Fields]:
    found: list[_Fields] = []
    for path in sorted((root / "data" / kind).glob("*.json")):
        if path.name.startswith("."):
            continue
        try:
            found.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise RodokmenError(
                "gate_unreadable", f"{path} nejde přečíst: {exc}", "rodokmen check --integrity"
            ) from exc
    return found
