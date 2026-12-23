"""Rows of the SQLite index for one entity or list file (typy.md 9.11, plan 2 decision 7).

References and marks are collected generically by walking the model: every `EntityId` value other than the
entity's own `id` is a reference with a dotted field path (`evidence.0.record`); every string value is scanned
for marks (field `mark`). New fields are thus indexed without touching this module. Only the history in
`ImportRun.edited` refers to nothing: a persona listed there may be deleted or merged later.
"""

from collections.abc import Iterator
from dataclasses import dataclass, fields
from pathlib import PurePosixPath
from typing import cast

from pydantic import BaseModel

from rodokmen.model.common import Surname
from rodokmen.model.conclusions import AttributeFact, EventFact, Identification, NameFact, ParentChild, Person
from rodokmen.model.enums import Cardinality, Thoroughness, cardinality
from rodokmen.model.ids import EntityId
from rodokmen.model.kinds import Entity, entity_key, kind_of
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import Search
from rodokmen.model.sources import ImportRun, Persona, Record
from rodokmen.model.text import mark_targets
from rodokmen.model.values import PersonaName, PersonName
from rodokmen.stem import surname_stem
from rodokmen.text_norm import normalize

type SqlValue = str | int | None
type Row = tuple[SqlValue, ...]
type Rows = tuple[Row, ...]

MARK = "mark"


@dataclass(frozen=True)
class IndexRows:
    """Rows of one entity, one field per table (field name = table name, first column = owner)."""

    entity: Rows = ()
    ref: Rows = ()
    person: Rows = ()
    persona: Rows = ()
    persona_name: Rows = ()
    persona_relation: Rows = ()
    name: Rows = ()
    record: Rows = ()
    identification: Rows = ()
    fact: Rows = ()
    fact_evidence: Rows = ()
    parent_child: Rows = ()
    surname_stem: Rows = ()
    search: Rows = ()

    def tables(self) -> Iterator[tuple[str, Rows]]:
        for f in fields(self):
            yield f.name, cast(Rows, getattr(self, f.name))


ENTITY_TABLES: tuple[str, ...] = tuple(f.name for f in fields(IndexRows))


def refs_of(e: Entity) -> tuple[tuple[str, str], ...]:
    """`(target, field)` of every reference and mark in the entity, duplicates collapsed, in field order."""
    return _refs(e, skip=frozenset({"id"}))


def list_refs(items: tuple[OldUrl, ...] | tuple[IdRedirect, ...]) -> tuple[tuple[str, str], ...]:
    """References of a list file; the field path starts with the item index. `IdRedirect.old` names an ID that
    is gone on purpose, so it is not a reference."""
    out: dict[tuple[str, str], None] = {}
    for i, item in enumerate(items):
        for dst, field in _refs(item, skip=frozenset({"old"}), prefix=f"{i}."):
            out[(dst, field)] = None
    return tuple(out)


def redirect_rows(items: tuple[IdRedirect, ...]) -> Rows:
    """`(old, new)` per target; a redirect with no target (deleted) gives `(old, None)`."""
    return tuple((str(r.old), str(n) if n is not None else None) for r in items for n in (r.new or (None,)))


def rows_for(e: Entity, path: PurePosixPath) -> IndexRows:
    key = entity_key(e)
    common: dict[str, Rows] = {
        "entity": ((key, kind_of(e).value, str(path)),),
        "ref": tuple((key, dst, field) for dst, field in refs_of(e)),
    }
    return IndexRows(**common, **_typed_rows(e))


def _typed_rows(e: Entity) -> dict[str, Rows]:
    match e:
        case Person():
            return {"person": ((e.id, e.sex.value),)}
        case Persona():
            return {
                "persona": ((e.id, e.record),),
                "persona_name": tuple(
                    (
                        e.id,
                        i,
                        n.kind.value,
                        n.surname,
                        n.surname_id,
                        surname_stem(n.surname) if n.surname is not None else None,
                    )
                    for i, n in enumerate(e.names)
                ),
                "persona_relation": tuple((e.id, r.to) for r in e.relations),
                "name": tuple(_name_row(e.id, "persona", n, None) for n in e.names),
            }
        case Record():
            return {"record": ((e.id, e.source, e.kind.value, e.locator.external_ref),)}
        case Identification():
            return {"identification": ((e.id, e.persona, e.person, e.state.value),)}
        case NameFact() | EventFact() | AttributeFact():
            names = (_name_row(e.person, "person", e.value.name, e.id),) if isinstance(e, NameFact) else ()
            name_kind = e.value.name.kind if isinstance(e, NameFact) else None
            single = cardinality(e.kind, name_kind) is Cardinality.SINGLE
            return {
                "name": names,
                "fact": (
                    (
                        e.id,
                        e.person,
                        e.kind.value,
                        name_kind.value if name_kind is not None else None,
                        int(e.preferred),
                        int(e.negated),
                        int(single),
                    ),
                ),
                "fact_evidence": tuple(
                    (e.id, ev.record, ev.persona, None) if isinstance(ev, EvidenceRef) else (e.id, None, None, ev)
                    for ev in e.evidence
                ),
            }
        case ParentChild():
            return {"parent_child": ((e.id, e.parent, e.child, e.kind.value, int(e.preferred), e.certainty.value),)}
        case Surname():
            return {"surname_stem": tuple((e.id, s) for s in e.stems)}
        case Search():
            with_evidence = any(c.thoroughness is Thoroughness.WITH_EVIDENCE for c in e.coverage)
            return {"search": ((e.id, e.result.value if e.result is not None else None, int(with_evidence)),)}
        case _:
            return {}


def _name_row(owner: str, owner_kind: str, name: PersonName | PersonaName, fact: str | None) -> Row:
    given = normalize(name.given) if name.given is not None else None
    if name.surname is None:
        return (owner, owner_kind, given, None, None, fact)
    return (owner, owner_kind, given, normalize(name.surname), surname_stem(name.surname), fact)


def _refs(m: BaseModel, *, skip: frozenset[str], prefix: str = "") -> tuple[tuple[str, str], ...]:
    out: dict[tuple[str, str], None] = {}
    for name in type(m).model_fields:
        if name in skip:
            continue
        value: object = getattr(m, name)
        for ref in _walk(value, prefix + name):
            out[ref] = None
    return tuple(out)


def _walk(value: object, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, EntityId):
        yield str(value), path
    elif isinstance(value, str):
        for target in mark_targets(value):
            yield str(target), MARK
    elif isinstance(value, BaseModel):
        for name in type(value).model_fields:
            if isinstance(value, ImportRun) and name == "edited":
                continue
            child: object = getattr(value, name)
            yield from _walk(child, f"{path}.{name}")
    elif isinstance(value, tuple):
        for i, item in enumerate(cast(tuple[object, ...], value)):
            yield from _walk(item, f"{path}.{i}")
