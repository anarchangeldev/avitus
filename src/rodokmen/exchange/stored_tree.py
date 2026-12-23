"""What earlier imports (and the conversion) left of a tree in the project."""

import re
from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Final

from rodokmen.model.enums import IdentificationState, PersonaRelKind, PersonaRole, RecordKind
from rodokmen.model.ids import Agent, PersonaId, PersonId, RecordId, SourceId
from rodokmen.model.sources import Persona, Record, Source
from rodokmen.model.values import Attribution
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_KINDS: Final = (RecordKind.FAMILY_TREE_PERSON.value, RecordKind.FAMILY_TREE_FAMILY.value)
_XREF: Final = re.compile(r"@[^@]+@")
FORMER_NUMBER: Final = re.compile(r"(?:; )?dřívější číslo ve stromu (@[^@]+@)")


class StoredTree:
    """Records of one source that stand for individuals and families of its tree, with their personas.

    Read through the index as it is: one query names the records and one the personas of the source."""

    def __init__(self, store: Store, source: SourceId) -> None:
        with store.read():
            rows = store.conn.execute(
                "select id from record where source = ? and kind in (?, ?) order by length(id), id", (source, *_KINDS)
            )
            found = [store.get_as(Record, RecordId(str(id))) for (id,) in rows.fetchall()]
            rows = store.conn.execute(
                """select p.id from persona p join record r on r.id = p.record
                   where +r.source = ? order by length(p.id), p.id""",  # `+`: see `accepted_identifications`
                (source,),
            )
            personas = [store.get_as(Persona, PersonaId(str(id))) for (id,) in rows.fetchall()]
            self.person_of = accepted_identifications(store, source)
            self.source = store.get_as(Source, source)
        runs = self.source.imports
        self._runs = {run.at for run in runs}
        self._edited = {id for run in runs for id in run.edited}
        self.records = tuple(r for r in found if _is_of_tree(r))
        self._record_by_number = {r.locator.external_ref: r.id for r in self.records}
        self._agent = Agent(f"import:{source}")
        self._personas: dict[RecordId, dict[PersonaRole, Persona]] = {}
        self._by_id = {p.id: p for p in personas}
        for persona in sorted(personas, key=lambda p: p.attribution.by != self._agent):  # ours before the others
            self._personas.setdefault(persona.record, {}).setdefault(persona.role, persona)

    def personas(self, record: RecordId) -> Mapping[PersonaRole, Persona]:
        return self._personas.get(record, {})

    def principal(self, record: Record) -> Persona | None:
        return self.personas(record.id).get(PersonaRole.PRINCIPAL)

    def record_of_partner(self, partner: Persona) -> RecordId | None:
        """The record of the individual a persona of a family was made from, by the number it has."""
        number = partner.locator.external_ref if partner.locator is not None else None
        return None if number is None else self._record_by_number.get(number)

    def are_same(self, partner: Persona, principal: Persona) -> bool:
        """Whether the persona of a family is the individual: by the number, and when the persona has none (the
        conversion did not write it) by the identifications, or by the name both got from the tree."""
        record = self.record_of_partner(partner)
        if record is not None:
            return record == principal.record
        people = self.person_of.get(partner.id), self.person_of.get(principal.id)
        if None not in people:
            return people[0] == people[1]
        return normalize(partner.names[0].original) == normalize(principal.names[0].original)

    def has_parents(self, child: Persona, partners: Collection[Persona]) -> bool:
        """Whether the partners of a family are all parents of the individual."""
        ids = {r.to for r in child.relations if r.kind is PersonaRelKind.CHILD_OF}
        parents = [self._by_id[id] for id in ids if id in self._by_id]
        return bool(partners) and all(any(self.are_same(p, parent) for parent in parents) for p in partners)

    def is_edited(self, persona: Persona) -> bool:
        """Somebody else than an import or the conversion wrote it last; or an import had to change it after such an
        edit, which it then says in `ImportRun.edited`."""
        return persona.id in self._edited or self.is_by_hand(persona.attribution)

    def is_by_hand(self, attribution: Attribution) -> bool:
        """Every import stamps what it changes with the time of its run."""
        by, changed = attribution.by, attribution.changed
        if by not in (self._agent, Agent("conversion")):
            return True
        return changed is not None and not (isinstance(changed, datetime) and changed in self._runs)

    def is_imported(self, attribution: Attribution) -> bool:
        return attribution.by == self._agent


def accepted_identifications(store: Store, source: SourceId) -> Mapping[PersonaId, PersonId]:
    """Of the personas of the source, as the index has them.

    `+r.source` keeps SQLite from the index of the sources: it would go through all identifications (or personas) once
    for every record of the source, now it goes through them once and looks up the record of each."""
    rows = store.conn.execute(
        """select i.persona, i.person from identification i
           join persona p on p.id = i.persona join record r on r.id = p.record
           where +r.source = ? and i.state = ?""",
        (source, IdentificationState.ACCEPTED.value),
    )
    return {PersonaId(str(persona)): PersonId(str(person)) for persona, person in rows}


def former_number(record: Record) -> str | None:
    """The number of a record without a UID that belongs to somebody else now; without it nobody would find it."""
    match = FORMER_NUMBER.search(record.locator.text or "")
    return match[1] if match else None


def _is_of_tree(record: Record) -> bool:
    """It has a number of a tree; or it had to give it up and has a UID or that number in the text."""
    number = record.locator.external_ref
    if number is not None:
        return _XREF.fullmatch(number) is not None
    return record.locator.external_uid is not None or former_number(record) is not None
