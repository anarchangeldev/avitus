"""Relations of personas: written on either side, and in a family tree across its records.

A foreign tree has a person as the principal persona of `@I…` and again as `husband` or `wife` in the record of every
family `@F…`. The import writes the number of the individual at the latter too (`Persona.locator.external_ref`); a
persona without it is tied by its names, and only when nobody else in the tree has the same.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Final

from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Couple
from rodokmen.model.enums import (
    Certainty,
    IdentificationState,
    PersonaRelKind,
    PersonaRole,
    RecordKind,
    RecordState,
    Sex,
)
from rodokmen.model.ids import PersonaId, PersonId, RecordId, RelationshipId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store

type _Names = tuple[tuple[str, str], ...]


class Side(Enum):
    """Who the relative is to the persona."""

    PARENT = "parent"
    PARTNER = "partner"
    CHILD = "child"


_FORWARD: Final = {
    PersonaRelKind.CHILD_OF: Side.PARENT,
    PersonaRelKind.PARENT_OF: Side.CHILD,
    PersonaRelKind.SPOUSE_OF: Side.PARTNER,
    PersonaRelKind.WIDOW_OF: Side.PARTNER,
}
_OPPOSITE: Final = {Side.PARENT: Side.CHILD, Side.CHILD: Side.PARENT, Side.PARTNER: Side.PARTNER}
_LABEL: Final = {
    (Side.PARENT, Sex.M): "otec",
    (Side.PARENT, Sex.F): "matka",
    (Side.PARENT, Sex.U): "rodič",
    (Side.PARTNER, Sex.M): "manžel",
    (Side.PARTNER, Sex.F): "manželka",
    (Side.PARTNER, Sex.U): "partner",
    (Side.CHILD, Sex.M): "syn",
    (Side.CHILD, Sex.F): "dcera",
    (Side.CHILD, Sex.U): "dítě",
}


class KnownRelative(Frozen):
    """A relative of a persona who is already accepted as a person of ours."""

    person: PersonId
    label: str  # „otec“
    relative_of: frozenset[PersonId]  # whom this person is the same relative in our genealogy


@dataclass
class _Bearers:
    """Personas of a tree with one surname; the number is that of a persona, not of its record."""

    by_names: dict[_Names, list[Persona]] = field(default_factory=dict[_Names, list[Persona]])
    by_number: dict[str, list[Persona]] = field(default_factory=dict[str, list[Persona]])


class PersonaLinks:
    """Reads personas and records once each: use one for many questions over one state of the data."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._personas: dict[PersonaId, Persona] = {}
        self._records: dict[RecordId, Record] = {}
        self._relatives: dict[PersonaId, frozenset[tuple[Side, PersonaId]]] = {}
        self._bearers: dict[tuple[SourceId, str | None], _Bearers] = {}
        self._known: dict[tuple[Side, PersonId], KnownRelative] = {}

    def persona(self, id: PersonaId) -> Persona:
        if id not in self._personas:
            self._personas[id] = self._store.get_as(Persona, id)
        return self._personas[id]

    def record(self, persona: PersonaId) -> Record:
        """The record the persona stands on."""
        id = self.persona(persona).record
        if id not in self._records:
            self._records[id] = self._store.get_as(Record, id)
        return self._records[id]

    def relatives(self, id: PersonaId) -> frozenset[tuple[Side, PersonaId]]:
        """Relations of this very persona, also those written at the other one."""
        if id not in self._relatives:
            found = {(side, r.to) for r in self.persona(id).relations if (side := _FORWARD.get(r.kind)) is not None}
            rows = self._store.conn.execute(
                "select distinct src from ref where dst = ? and field glob 'relations.*.to'", (id,)
            )
            for other in [PersonaId(str(r[0])) for r in rows]:
                kinds = [r.kind for r in self.persona(other).relations if r.to == id]
                found |= {(_OPPOSITE[_FORWARD[k]], other) for k in kinds if k in _FORWARD}
            self._relatives[id] = frozenset(found)
        return self._relatives[id]

    def individual(self, id: PersonaId) -> PersonaId | None:
        """The principal persona of the individual that `id`, a partner in a family of a tree, is.

        The one with its number; without a number the only one of the tree with the same names, else None."""
        number = _number(self.persona(id))
        if number is not None:
            found = self._numbered(self.record(id).source, number)
        else:
            found = [p.id for p in self._same_names(id) if self.record(p.id).kind is RecordKind.FAMILY_TREE_PERSON]
        return found[0] if len(found) == 1 else None

    def known_relatives(self, id: PersonaId) -> tuple[KnownRelative, ...]:
        """Parents, partners and children accepted as persons of ours, each once; of a person of a tree also those
        from the records of families."""
        everywhere = {pair for p in (id, *self._as_partner(id)) for pair in self.relatives(p)}
        accepted = {(side, who) for side, p in everywhere if (who := self._accepted(p)) is not None}
        return tuple(self._relative(*pair) for pair in sorted(accepted, key=lambda a: (_ORDER[a[0]], a[1])))

    def accepted(self, id: PersonaId) -> PersonId | None:
        """The person the persona is accepted as."""
        row = self._store.conn.execute(
            "select person from identification where persona = ? and state = ?",
            (id, IdentificationState.ACCEPTED.value),
        ).fetchone()
        return None if row is None else PersonId(str(row[0]))

    def _accepted(self, id: PersonaId) -> PersonId | None:
        """`accepted`; a partner in a family of a tree may be accepted only as the individual."""
        person = self.accepted(id)
        if person is None and self.record(id).kind is RecordKind.FAMILY_TREE_FAMILY:
            individual = self.individual(id)
            return None if individual is None else self.accepted(individual)
        return person

    def _numbered(self, source: SourceId, number: str) -> list[PersonaId]:
        """Principal personas of the individuals the tree has under the number now."""
        rows = self._store.conn.execute(
            """select ref.src from record r join ref on ref.dst = r.id and ref.field = 'record'
               where r.source = ? and r.external_ref = ? and r.kind = ?""",
            (source, number, RecordKind.FAMILY_TREE_PERSON.value),
        )
        found = [PersonaId(str(r[0])) for r in rows.fetchall() if str(r[0]).startswith(f"{PersonaId.prefix}-")]
        return [
            p
            for p in found
            if self.persona(p).role is PersonaRole.PRINCIPAL and self.record(p).state is RecordState.CURRENT
        ]

    def _as_partner(self, id: PersonaId) -> list[PersonaId]:
        """The personas of an individual of a tree in the records of families."""
        record = self.record(id)
        if record.kind is not RecordKind.FAMILY_TREE_PERSON:
            return []
        numbered = self._bearers_like(id).by_number.get(record.locator.external_ref or "", [])
        found = dict.fromkeys(p.id for p in (*numbered, *self._same_names(id)))
        family = RecordKind.FAMILY_TREE_FAMILY
        return [p for p in found if self.record(p).kind is family and self.individual(p) == id]

    def _same_names(self, id: PersonaId) -> list[Persona]:
        """Personas of the source with the same names."""
        return self._bearers_like(id).by_names.get(_names(self.persona(id)), [])

    def _bearers_like(self, id: PersonaId) -> "_Bearers":
        """Personas the source has now with the first surname of this one."""
        persona = self.persona(id)
        stem = next((surname_stem(n.surname) for n in persona.names if n.surname is not None), None)
        key = (self.record(id).source, stem)
        if key not in self._bearers:
            bearers = _Bearers()
            for other in self._read_bearers(*key):
                if self.record(other.id).state is RecordState.CURRENT:
                    bearers.by_names.setdefault(_names(other), []).append(other)
                    if (number := _number(other)) is not None:
                        bearers.by_number.setdefault(number, []).append(other)
            self._bearers[key] = bearers
        return self._bearers[key]

    def _read_bearers(self, source: SourceId, stem: str | None) -> Iterator[Persona]:
        rows = self._store.conn.execute(  # `cross join` and `+`: by the stem, not through all of the source
            """select distinct p.id from name n cross join persona p on p.id = n.owner
               cross join record r on r.id = p.record
               where n.owner_kind = 'persona' and n.stem is ? and +r.source = ? order by p.id""",
            (stem, source),
        )
        for (id,) in rows.fetchall():
            yield self.persona(PersonaId(str(id)))

    def _relative(self, side: Side, person: PersonId) -> KnownRelative:
        key = (side, person)
        if key not in self._known:
            (sex,) = self._store.conn.execute("select sex from person where id = ?", (person,)).fetchone()
            self._known[key] = KnownRelative(
                person=person, label=_LABEL[side, Sex(sex)], relative_of=frozenset(self._whose(side, person))
            )
        return self._known[key]

    def _whose(self, side: Side, person: PersonId) -> Iterator[PersonId]:
        """Persons of ours who have `person` as their parent, partner or child."""
        if side is Side.PARTNER:
            yield from self._partners(person)
            return
        mine, other = ("parent", "child") if side is Side.PARENT else ("child", "parent")
        rows = self._store.conn.execute(
            f"select {other} from parent_child where {mine} = ? and certainty != ?",
            (person, Certainty.DISPROVED.value),
        )
        yield from (PersonId(str(r[0])) for r in rows)

    def _partners(self, person: PersonId) -> Iterator[PersonId]:
        for id in couples_of(self._store, person):
            couple = self._store.get_as(Couple, id)
            if couple.certainty is not Certainty.DISPROVED:
                yield from (p for p in couple.partners if p != person)


_ORDER: Final = {side: n for n, side in enumerate(Side)}


def couples_of(store: Store, person: PersonId) -> tuple[RelationshipId, ...]:
    """Couples in which the person is a partner, from the index."""
    rows = store.conn.execute(
        """select distinct r.src from ref r join entity e on e.id = r.src
           where r.dst = ? and r.field glob 'partners.*' and e.kind = ? order by r.src""",
        (person, EntityKind.COUPLE.value),
    )
    return tuple(RelationshipId(str(r[0])) for r in rows)


def _number(persona: Persona) -> str | None:
    """Of the individual, at a partner in the record of a family."""
    return persona.locator.external_ref if persona.locator is not None else None


def _names(persona: Persona) -> _Names:
    return tuple((n.kind.value, n.original) for n in persona.names)
