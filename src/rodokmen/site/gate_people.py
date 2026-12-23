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

from rodokmen.errors import RodokmenError
from rodokmen.model.conclusions import Fact, Person
from rodokmen.model.ids import PersonId
from rodokmen.model.values import PersonName
from rodokmen.project import Project
from rodokmen.queries.facts import name_text
from rodokmen.rules.privacy import BIRTHS, DEATHS, is_private, limits_of

_LIFE: Final = (*BIRTHS, *DEATHS)
_FACT: Final = TypeAdapter[Fact](Fact)

type _Fields = dict[str, Any]


class People(NamedTuple):
    private: frozenset[PersonId]
    partners: frozenset[str]  # names of partners who are no persons of the database


def people_of(project: Project, today: date | None = None) -> People:
    facts: defaultdict[str, list[Fact]] = defaultdict(list)
    for fact in _files(project.root, "fact"):
        if fact["kind"] in _LIFE:
            facts[fact["person"]].append(_FACT.validate_python(fact))
    limits = limits_of(project.config, today)
    people = [Person.model_validate(person) for person in _files(project.root, "person")]
    private = {person.id for person in people if is_private(person, facts[person.id], limits)}
    names = [couple["partner_name"] for couple in _files(project.root, "couple") if couple.get("partner_name")]
    return People(frozenset(private), frozenset(name_text(PersonName.model_validate(name)) for name in names))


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
