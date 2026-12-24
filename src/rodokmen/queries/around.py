"""Who keeps appearing around a person: godparents and witnesses of the family, and the people of its houses.

A clue where to look for relatives, never a proof. Whoever comes both ways, from the records and from the house, is
the most interesting one.
"""

from collections import defaultdict
from collections.abc import Iterable
from enum import StrEnum
from typing import Final

from rodokmen.given_names import is_variant
from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.conclusions import Couple, ParentChild
from rodokmen.model.enums import Certainty, IdentificationState, PersonaRole
from rodokmen.model.ids import PersonaId, PersonId, PlaceId, RecordId, SurnameId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.output import Output
from rodokmen.queries.houses import VillageFrom, residents
from rodokmen.queries.views import Clipped, PersonRef, clip, person_ref
from rodokmen.rules.warnings.base import each, find
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_OF_OFFICE: Final = (PersonaRole.PRIEST, PersonaRole.MIDWIFE, PersonaRole.AUTHOR)  # at every record of the village


# in a record of the family these are the family, identified or not yet
_KIN: Final = (
    PersonaRole.CHILD,
    PersonaRole.FATHER,
    PersonaRole.MOTHER,
    PersonaRole.GRANDFATHER,
    PersonaRole.GRANDMOTHER,
    PersonaRole.GROOM,
    PersonaRole.BRIDE,
    PersonaRole.HUSBAND,
    PersonaRole.WIFE,
    PersonaRole.SPOUSE,
    PersonaRole.DECEASED,
)


class Way(StrEnum):
    RECORD = "record"  # in a record of the person, the partner or the parents
    HOUSE = "house"  # in a house where they lived


class Company(Frozen):
    name: str  # as first written
    person: PersonRef | None
    ways: tuple[Way, ...]
    family_name: bool  # bears a surname of the family
    roles: tuple[str, ...]
    houses: tuple[str, ...]
    supposed: bool  # every house of them stands on a village nobody wrote down
    records: tuple[RecordId, ...]
    personas: tuple[PersonaId, ...]
    first: int | None
    last: int | None

    def as_text(self) -> str:
        years = "" if self.first is None else f" {self.first}" + (f"–{self.last}" if self.last != self.first else "")
        who = f" = {self.person.id}" if self.person else ""
        times = f"{len(self.records)}× zápis{years}"
        parts = [f"{self.name}{who}: {times}", ", ".join(self.roles)]
        if self.houses:
            parts.append(f"dům {', '.join(self.houses)}{' (obec jen odvozená)' if self.supposed else ''}")
        parts += ["nese příjmení rodiny"] if self.family_name else []
        both = "** " if len(self.ways) > 1 else ""
        return f"- {both}{', '.join(p for p in parts if p)} ({', '.join(self.records)})"


class AroundOutput(Output):
    person: PersonRef
    family: tuple[PersonRef, ...]  # whose records were read: the person, partners and parents
    company: Clipped[Company]
    once: int  # how many appeared once and one way only; `--detail` lists them

    def as_text(self) -> str:
        lines = [f"Kdo se vrací kolem osoby {self.person.name} ({self.person.id})"]
        if others := [f"{p.name} ({p.id})" for p in self.family if p.id != self.person.id]:
            lines.append(f"Počítají se i zápisy a domy: {', '.join(others)}")
        lines += [c.as_text() for c in self.company.items] or ["Nikdo se nevrací."]
        if self.company.more:
            lines.append(f"… a {self.company.more} dalších (--detail)")
        if any(len(c.ways) > 1 for c in self.company.items):
            lines.append("** je v zápisech rodiny i v jejím domě")
        if self.once:
            lines.append(f"Jen jednou se objevilo dalších lidí: {self.once} (--detail)")
        return "\n".join(lines)


class _Seen(Frozen):
    persona: Persona
    way: Way
    house: str | None = None
    supposed: bool = False


def around(store: Store, person: PersonId, limit: int | None) -> AroundOutput:
    """Those who come both ways first, then the most frequent. The family itself up to the grandparents is
    left out."""
    me = person_ref(store, person)
    relations = [x for x in each(store, EntityKind.PARENT_CHILD, ParentChild) if x.certainty is not Certainty.DISPROVED]
    parents = [x.parent for x in relations if x.child == person]
    children = [x.child for x in relations if x.parent == person]
    couples = [c for c in each(store, EntityKind.COUPLE, Couple) if c.certainty is not Certainty.DISPROVED]
    partners = [p for c in couples if person in c.partners for p in c.partners]
    family = tuple(dict.fromkeys((person, *partners, *parents)))
    siblings = [x.child for x in relations if x.parent in parents]
    of = _accepted(store)
    personas = {p.id: p for p in each(store, EntityKind.PERSONA, Persona)}
    ours = {id for id in personas if of.get(id) in family}
    grandparents = [x.parent for x in relations if x.child in family]
    close = {*family, *children, *siblings, *grandparents}
    names = {n.surname_id for id in ours for n in personas[id].names if n.surname_id is not None}

    records = {personas[id].record for id in ours}
    seen = [_Seen(persona=p, way=Way.RECORD) for p in personas.values() if p.record in records]
    for (village, number), people in residents(store).items():
        if not any(o.person in family or o.persona in ours for o in people):
            continue
        name = store.get_as(Place, village).current_name if isinstance(village, PlaceId) else village
        shown = f"{name or 'obec neznámá'} č. {number}"
        for o in people:
            if o.persona is not None:
                supposed = o.village_from is VillageFrom.SUPPOSED
                seen.append(_Seen(persona=personas[o.persona], way=Way.HOUSE, house=shown, supposed=supposed))
    others = [
        s
        for s in seen
        if of.get(s.persona.id) not in close
        and s.persona.role not in _OF_OFFICE
        and not (s.persona.record in records and s.persona.role in _KIN)
    ]
    company = [_company(store, group, of, names) for group in _people(others, of)]
    company.sort(key=lambda c: (-len(c.ways), -len(c.records), not c.family_name, normalize(c.name)))
    back = company if limit is None else [c for c in company if len(c.records) > 1 or len(c.ways) > 1]
    return AroundOutput(
        person=me,
        family=tuple(person_ref(store, p) for p in family),
        company=clip(back, limit),
        once=len(company) - len(back),
    )


def _accepted(store: Store) -> dict[PersonaId, PersonId]:
    rows = store.conn.execute(
        "select persona, person from identification where state = ?", (IdentificationState.ACCEPTED.value,)
    )
    return {PersonaId(str(persona)): PersonId(str(person)) for persona, person in rows}


def _people(seen: Iterable[_Seen], of: dict[PersonaId, PersonId]) -> list[list[_Seen]]:
    """One group for one person; the unidentified by the surname of the register and the given name in any language."""
    known: dict[PersonId, list[_Seen]] = defaultdict(list)
    named: dict[SurnameId, list[tuple[str, list[_Seen]]]] = defaultdict(list)
    alone: dict[PersonaId, list[_Seen]] = defaultdict(list)  # without a surname or a given name: nobody else's
    for s in seen:
        if (person := of.get(s.persona.id)) is not None:
            known[person].append(s)
            continue
        surname, given = s.persona.names[0].surname_id, _given(s.persona)
        if surname is None or not given:
            alone[s.persona.id].append(s)
            continue
        group = next((g for name, g in named[surname] if name == given or is_variant(name, given)), None)
        if group is None:
            named[surname].append((given, [s]))
        else:
            group.append(s)
    return [*known.values(), *(g for groups in named.values() for _, g in groups), *alone.values()]


def _given(persona: Persona) -> str:
    return next(iter(normalize(persona.names[0].given or "").split()), "")


def _company(store: Store, seen: list[_Seen], of: dict[PersonaId, PersonId], names: set[SurnameId]) -> Company:
    personas = {s.persona.id: s.persona for s in seen}
    records = tuple(dict.fromkeys(p.record for p in personas.values()))
    dates = (r.date for id in records if (r := find(store, Record, id)) is not None)
    years = sorted(d.start.year for d in dates if d is not None and d.start is not None)
    first = next(iter(personas.values()))
    person = of.get(first.id)
    return Company(
        name=first.names[0].original,
        person=person_ref(store, person) if person is not None else None,
        ways=tuple(w for w in Way if any(s.way is w for s in seen)),
        family_name=any(n.surname_id in names for p in personas.values() for n in p.names),
        roles=tuple(dict.fromkeys(label(p.role) for p in personas.values())),
        houses=tuple(dict.fromkeys(s.house for s in seen if s.house is not None)),
        supposed=all(s.supposed for s in seen if s.way is Way.HOUSE) and any(s.way is Way.HOUSE for s in seen),
        records=records,
        personas=tuple(personas),
        first=years[0] if years else None,
        last=years[-1] if years else None,
    )
