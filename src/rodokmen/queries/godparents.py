"""Godparents and witnesses who come back to the family, or bear a name it already has: often relatives.

A clue where to look, never a proof: a baker next door stood godfather to half of the street.
"""

from collections import defaultdict
from typing import Final

from rodokmen.model.base import Frozen
from rodokmen.model.common import Surname
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import DetailKind, PersonaRole
from rodokmen.model.ids import PersonaId, RecordId, SurnameId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import PlaceDetail, TextDetail
from rodokmen.output import Output
from rodokmen.queries.views import Clipped, clip
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import each, find
from rodokmen.storage.store import Store

_SPONSORS: Final = (PersonaRole.GODPARENT, PersonaRole.PROXY_GODPARENT, PersonaRole.WITNESS)
SPONSOR_ROLE: Final = {
    PersonaRole.GODPARENT: "kmotr(a)",
    PersonaRole.PROXY_GODPARENT: "zástupce kmotra",
    PersonaRole.WITNESS: "svědek",
}


class Appearance(Frozen):
    persona: PersonaId
    record: RecordId
    title: str | None
    date: str | None
    role: PersonaRole
    name: str  # as written
    about: str | None  # occupation and house


class Returning(Frozen):
    surname: SurnameId
    name: str
    relatives: int  # personas of the surname who were not godparents or witnesses
    appearances: tuple[Appearance, ...]


class GodparentsOutput(Output):
    names: Clipped[Returning]

    def as_text(self) -> str:
        lines: list[str] = []
        for found in self.names.items:
            family = f", v zápisech rodiny ještě {found.relatives}×" if found.relatives else ""
            lines.append(f"{found.name} ({found.surname}): {len(found.appearances)}×{family}")
            for a in found.appearances:
                about = f", {a.about}" if a.about else ""
                lines.append(
                    f"- {a.date or '?'} {SPONSOR_ROLE[a.role]} {a.name}{about}: {a.title or a.record} ({a.record})"
                )
        if self.names.more:
            lines.append(f"… a {self.names.more} dalších příjmení (--detail)")
        return "\n".join(lines) or "Žádný kmotr ani svědek se nevrací a nenese příjmení rodiny."


def godparents(store: Store, limit: int | None) -> GodparentsOutput:
    """By surname: those in two records at least, and those the family has in other roles; the most frequent first."""
    names = {s.id: s.name for s in each(store, EntityKind.SURNAME, Surname)}
    sponsors: dict[SurnameId, list[Persona]] = defaultdict(list)
    relatives: dict[SurnameId, int] = defaultdict(int)
    for persona in each(store, EntityKind.PERSONA, Persona):
        for surname in {n.surname_id for n in persona.names if n.surname_id is not None}:
            if persona.role in _SPONSORS:
                sponsors[surname].append(persona)
            else:
                relatives[surname] += 1
    found = [
        Returning(
            surname=surname,
            name=names.get(surname, str(surname)),
            relatives=relatives[surname],
            appearances=tuple(sorted((_appearance(store, p) for p in personas), key=lambda a: a.record)),
        )
        for surname, personas in sponsors.items()
        if relatives[surname] or len({p.record for p in personas}) > 1
    ]
    found.sort(key=lambda r: (-len(r.appearances), id_key(r.surname)))
    return GodparentsOutput(names=clip(found, limit))


def _appearance(store: Store, persona: Persona) -> Appearance:
    record = find(store, Record, persona.record)
    about = [str(d.value) for d in persona.details if isinstance(d, TextDetail) and d.kind is DetailKind.OCCUPATION]
    homes = [d.value for d in persona.details if isinstance(d, PlaceDetail) and d.kind is DetailKind.RESIDENCE]
    about += [f"č. {home.house_number}" for home in homes if home.house_number]
    return Appearance(
        persona=persona.id,
        record=persona.record,
        title=record.title if record else None,
        date=format_cs(record.date) if record and record.date else None,
        role=persona.role,
        name=persona.names[0].original,
        about=", ".join(about) or None,
    )
