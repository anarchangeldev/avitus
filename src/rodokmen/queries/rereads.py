"""Records worth a second look at a picture that is already here: no archive, only better eyes.

A surname one person has in several readings comes first: a letter of old script misread once gives a family a name
it never had, and the next records are then read to match it. Then the ancestors, then the most question marks.
"""

import re
from collections import defaultdict
from typing import Final

from rodokmen.model.base import Frozen
from rodokmen.model.common import MediaFile, Surname
from rodokmen.model.conclusions import Couple, Identification
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import IdentificationState, MediaKind, NameKind
from rodokmen.model.ids import PersonaId, PersonId, RecordId, SurnameId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.lineage import kekule
from rodokmen.queries.views import Clipped, clip, display_name
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import each, find
from rodokmen.storage.store import Store

_DOUBT: Final = re.compile(r"\(\?\)|\[…\]|…")
_PICTURES: Final = (MediaKind.CROP, MediaKind.SCAN)  # the crop first: it is what one reads from


class Disputed(Frozen):
    person: PersonId
    name: str
    surnames: tuple[str, ...]


class Reread(Frozen):
    record: RecordId
    title: str | None
    date: str | None
    ancestor: bool  # it speaks of the root person or an ancestor of theirs
    doubts: int  # question marks and gaps in the transcript and the names
    disputed: tuple[Disputed, ...]
    pictures: tuple[str, ...]


class RereadsOutput(Output):
    records: Clipped[Reread]

    def as_text(self) -> str:
        lines: list[str] = []
        for r in self.records.items:
            reasons = [f"{d.name} ({d.person}) čteno různě: {' / '.join(d.surnames)}" for d in r.disputed]
            reasons += [f"nejistých míst {r.doubts}"] if r.doubts else []
            who = "předek, " if r.ancestor else ""
            lines.append(f"{r.record} {r.title or ''} ({r.date or '?'}): {who}{'; '.join(reasons)}")
            lines += [f"  {path}" for path in r.pictures]
        if self.records.more:
            lines.append(f"… a {self.records.more} dalších zápisů (--detail)")
        return "\n".join(lines) or "Žádný zápis se snímkem na disku nemá nejisté čtení."


def rereads(store: Store, project: Project, limit: int | None) -> RereadsOutput:
    personas: dict[RecordId, list[Persona]] = defaultdict(list)
    for persona in each(store, EntityKind.PERSONA, Persona):
        personas[persona.record].append(persona)
    who = {
        i.persona: i.person
        for i in each(store, EntityKind.IDENTIFICATION, Identification)
        if i.state is IdentificationState.ACCEPTED
    }
    root = project.config.root_person
    ancestors = kekule(store, root) if root else {}
    disputed = _disputed(store, [p for found in personas.values() for p in found], who)
    found: list[Reread] = []
    for record in each(store, EntityKind.RECORD, Record):
        people = {who[p.id] for p in personas[record.id] if p.id in who}
        original = record.transcript.original if record.transcript else None
        texts = [original or "", *(n.original for p in personas[record.id] for n in p.names)]
        doubts = sum(len(_DOUBT.findall(text)) for text in texts)
        mine = tuple(disputed[p] for p in sorted(people, key=id_key) if p in disputed)
        if not (doubts or mine):
            continue
        pictures = _pictures(store, project, record)
        if pictures:
            found.append(
                Reread(
                    record=record.id,
                    title=record.title,
                    date=format_cs(record.date) if record.date else None,
                    ancestor=not people.isdisjoint(ancestors),
                    doubts=doubts,
                    disputed=mine,
                    pictures=pictures,
                )
            )
    found.sort(key=lambda r: (not r.disputed, not r.ancestor, -r.doubts, id_key(r.record)))
    return RereadsOutput(records=clip(found, limit))


def _disputed(store: Store, personas: list[Persona], who: dict[PersonaId, PersonId]) -> dict[PersonId, Disputed]:
    """Persons whose birth surname belongs to more families of the register. Neither a married name nor the name of a
    partner is a dispute: many a record gives the wife her husband's name without saying so."""
    names = {s.id: s.name for s in each(store, EntityKind.SURNAME, Surname)}
    born: dict[PersonId, set[SurnameId]] = defaultdict(set)
    married: dict[PersonId, set[SurnameId]] = defaultdict(set)
    for persona in personas:
        person = who.get(persona.id)
        if person is None:
            continue
        for name in persona.names:
            if name.surname_id is not None and name.kind in (NameKind.BIRTH, NameKind.MARRIED):
                (born if name.kind is NameKind.BIRTH else married)[person].add(name.surname_id)
    for couple in each(store, EntityKind.COUPLE, Couple):
        for person in couple.partners:
            for partner in couple.partners:
                if partner != person:
                    married[person] |= born.get(partner, set())
    result: dict[PersonId, Disputed] = {}
    for person, surnames in born.items():
        read = sorted(surnames - married[person], key=id_key)
        if len(read) > 1:
            shown = tuple(names.get(s, str(s)) for s in read)
            result[person] = Disputed(person=person, name=display_name(store, person), surnames=shown)
    return result


def _pictures(store: Store, project: Project, record: Record) -> tuple[str, ...]:
    files = [m for id in record.media if (m := find(store, MediaFile, id)) is not None and m.kind in _PICTURES]
    files.sort(key=lambda m: _PICTURES.index(m.kind))
    return tuple(str(m.path) for m in files if (project.root / m.path).is_file())
