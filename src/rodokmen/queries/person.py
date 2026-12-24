"""The card of a person (`rodokmen person show`): everything about one person in one answer, long lists clipped."""

from collections.abc import Callable, Sequence

from rodokmen.errors import RodokmenError
from rodokmen.labels import PERSONA_LINE_STATE, label, life_label
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, Couple, CoupleEvent, EventFact, NameFact, ParentChild, Person
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    IdentificationState,
    LifeStatus,
    ParentKind,
    ReasoningState,
    Sex,
)
from rodokmen.model.ids import FactId, LeadId, NoteId, PersonaId, PersonId, ReasoningId, RelationshipId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Reasoning
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.facts import AnyFact, Conflict, conflicts, name_text, preferred_fact
from rodokmen.queries.lineage import kekule
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.tips import SHOWN, TipLine, tips_of
from rodokmen.queries.views import (
    Clipped,
    FactLine,
    LeadRef,
    NoteRef,
    PersonaLine,
    PersonRef,
    ReasoningRef,
    clip,
    fact_line,
    lead_ref,
    note_ref,
    person_ref,
    persona_line,
    reasoning_ref,
    when_where,
)
from rodokmen.rules.integrity import id_key
from rodokmen.rules.privacy import is_private_in, limits_of
from rodokmen.storage.store import Store


class ParentLine(Frozen):
    relationship: RelationshipId
    person: PersonRef
    kind: ParentKind
    certainty: Certainty
    preferred: bool


class ChildLine(PersonRef):
    kind: ParentKind  # of the relationship to the person of the card


class CoupleLine(Frozen):
    relationship: RelationshipId
    partner: PersonRef | None
    partner_name: str | None  # of an unknown partner
    marriage: str | None


class PersonaSummary(Frozen):
    accepted: int
    proposed: int
    items: Clipped[PersonaLine]  # accepted first; rejected identifications are left out


class PersonCard(Output):
    person: PersonRef
    redirected_from: PersonId | None
    sex: Sex
    life: LifeStatus
    private: bool
    kekule: tuple[int, ...]  # towards the root person of the project
    names: Clipped[FactLine]
    facts: Clipped[FactLine]  # without names; the preferred first, then by date
    conflicts: tuple[Conflict, ...]
    parents: tuple[ParentLine, ...]  # every candidate: the preferred first, the disproved last
    couples: tuple[CoupleLine, ...]
    children: Clipped[ChildLine]
    personas: PersonaSummary
    leads: Clipped[LeadRef]
    notes: Clipped[NoteRef]
    reasonings: Clipped[ReasoningRef]  # valid ones only
    tips: Clipped[TipLine] = Clipped(items=())  # what may still be found of them by who they were

    def as_text(self) -> str:
        who = self.person
        head = [label(self.sex), life_label(self.life, self.sex)]
        if self.private:
            head.append("neveřejná")
        if self.kekule:
            head.append("Kekulé " + ", ".join(map(str, self.kekule)))
        if self.redirected_from:
            head.append(f"přesměrováno z {self.redirected_from}")
        lines = [f"{_person(who)} – {', '.join(head)}"]
        lines += _section("Jména", self.names, _fact_row)
        lines += _section("Fakta", self.facts, _fact_row)
        lines += _rows("Rozpory", self.conflicts, _conflict_row)
        lines += _rows("Rodiče", self.parents, _parent_row)
        lines += _rows("Páry", self.couples, _couple_row)
        lines += _section("Děti", self.children, _child_row)
        lines.append(f"Persony: {self.personas.accepted} přijatých, {self.personas.proposed} navržených")
        lines += _items(self.personas.items, _persona_row)
        lines += _section("Stopy", self.leads, lambda x: f"{x.id} {x.title} ({label(x.state)})")
        lines += _section("Poznámky", self.notes, lambda x: f"{x.id} {x.text}")
        lines += _section("Úvahy", self.reasonings, lambda x: f"{x.id} {x.text}")
        lines += _section("Možná se dá najít (stopa: rodokmen next --take OSOBA:TIP)", self.tips, TipLine.as_text)
        return "\n".join(lines)


def _person(ref: PersonRef) -> str:
    return f"{ref.id} {ref.name}" + (f" ({ref.years})" if ref.years else "")


def _child_row(line: ChildLine) -> str:
    mark = "" if line.kind is ParentKind.BIOLOGICAL else f" [{label(line.kind)}]"
    return _person(line) + mark


def _fact_row(line: FactLine) -> str:
    kind = label(line.name_kind or line.kind)
    marks = label(line.certainty) + (", preferovaný" if line.preferred else "")
    return f"{line.id} {kind}: {line.text} [{marks}; {', '.join(line.evidence)}]"


def _conflict_row(conflict: Conflict) -> str:
    chosen = f"preferovaný {conflict.preferred}" if conflict.preferred else "nerozhodnuto"
    return f"{label(conflict.kind)}: {', '.join(conflict.facts)} ({chosen})"


def _parent_row(line: ParentLine) -> str:
    marks = f"{label(line.kind)}, {label(line.certainty)}" + (", preferovaný" if line.preferred else "")
    return f"{_person(line.person)} [{line.relationship}: {marks}]"


def _couple_row(line: CoupleLine) -> str:
    partner = _person(line.partner) if line.partner else line.partner_name or "(neznámý partner)"
    marriage = f", sňatek {line.marriage}" if line.marriage else ""
    return f"{line.relationship} {partner}{marriage}"


def _persona_row(line: PersonaLine) -> str:
    state = PERSONA_LINE_STATE[line.state] if line.state else ""
    return f"{line.id} {line.name} ({line.record}, {state})"


def _rows[T](title: str, items: Sequence[T], row: Callable[[T], str]) -> list[str]:
    return [f"{title}:", *(f"- {row(i)}" for i in items)] if items else []


def _items[T](clipped: Clipped[T], row: Callable[[T], str]) -> list[str]:
    """The kept items, then how many were left out."""
    lines = [f"- {row(i)}" for i in clipped.items]
    return [*lines, f"… a {clipped.more} dalších (--detail)"] if clipped.more else lines


def _section[T](title: str, clipped: Clipped[T], row: Callable[[T], str]) -> list[str]:
    return [f"{title}:", *_items(clipped, row)] if clipped.items else []


def person_card(store: Store, project: Project, id: PersonId, limit: int | None) -> PersonCard:
    """The card of the person `id` means now (merged IDs are followed); `limit` None keeps the lists whole."""
    resolved = resolve_id(store, id)
    person = store.get_as(Person, resolved.id)
    who = person.id
    facts = _facts(store, who)
    return PersonCard(
        person=person_ref(store, who),
        redirected_from=id if resolved.redirected_from else None,
        sex=person.sex,
        life=person.life,
        private=is_private_in(store, person, limits_of(project.config)),
        kekule=_kekule_of(store, project, who),
        names=_clipped([f for f in facts if f.kind is FactKind.NAME], limit, lambda f: fact_line(store, f)),
        facts=_clipped([f for f in facts if f.kind is not FactKind.NAME], limit, lambda f: fact_line(store, f)),
        conflicts=conflicts(store, who),
        parents=_parents(store, who),
        couples=_couples(store, who),
        children=_clipped(_children(store, who), limit, lambda c: _child_line(store, who, c)),
        personas=_personas(store, who, limit),
        leads=_clipped(_about(store, who, EntityKind.LEAD, LeadId), limit, lambda i: lead_ref(store, i)),
        notes=_clipped(_about(store, who, EntityKind.NOTE, NoteId), limit, lambda i: note_ref(store, i)),
        reasonings=_clipped(_valid_reasonings(store, who), limit, lambda i: reasoning_ref(store, i)),
        tips=clip(tips_of(store, project, who), None if limit is None else SHOWN),
    )


def _kekule_of(store: Store, project: Project, person: PersonId) -> tuple[int, ...]:
    """Empty without a root person, also when the configured one is gone (the card is still worth showing)."""
    root = project.config.root_person
    if root is None:
        return ()
    try:
        current = resolve_id(store, root).id
    except RodokmenError as err:
        if err.code != "not_found":
            raise
        return ()
    return kekule(store, PersonId(current)).get(person, ())


def _clipped[K, T](keys: Sequence[K], limit: int | None, build: Callable[[K], T]) -> Clipped[T]:
    """`clip` that builds (and so reads) only the items it keeps."""
    kept = clip(keys, limit)
    return Clipped[T](items=tuple(build(k) for k in kept.items), more=kept.more)


def _ids(store: Store, sql: str, *params: str) -> list[str]:
    return sorted((str(r[0]) for r in store.conn.execute(sql, params)), key=id_key)


def _facts(store: Store, person: PersonId) -> list[AnyFact]:
    """Every fact, negated and disproved ones too (the line says so): the preferred first, then by date."""
    found: list[AnyFact] = []
    for i in _ids(store, "select id from fact where person = ?", person):
        fact = store.get(FactId(i))
        assert isinstance(fact, NameFact | EventFact | AttributeFact)
        found.append(fact)
    return sorted(found, key=lambda f: (not f.preferred, _date_key(_fact_date(f))))  # stable: then by ID


def _fact_date(fact: AnyFact) -> GenDate | None:
    if isinstance(fact, NameFact):
        period = fact.value.name.period
        return period.start if period else None
    if isinstance(fact, EventFact):
        return fact.value.date
    return fact.value.date or (fact.value.period.start if fact.value.period else None)


def _date_key(date: GenDate | None) -> tuple[int, int, int, int]:
    return date.sort_key() if date else (1, 0, 0, 0)


def _parents(store: Store, person: PersonId) -> tuple[ParentLine, ...]:
    ids = _ids(store, "select id from parent_child where child = ?", person)
    links = [store.get_as(ParentChild, RelationshipId(i)) for i in ids]
    return tuple(
        ParentLine(
            relationship=link.id,
            person=person_ref(store, link.parent),
            kind=link.kind,
            certainty=link.certainty,
            preferred=link.preferred,
        )
        for link in sorted(links, key=lambda link: (link.certainty is Certainty.DISPROVED, not link.preferred))
    )


def _children(store: Store, person: PersonId) -> list[PersonId]:
    """Without disproved relationships; by year of birth, the unknown last."""
    found = _ids(
        store,
        "select distinct child from parent_child where parent = ? and certainty != ?",
        person,
        Certainty.DISPROVED,
    )

    def born(child: PersonId) -> tuple[int, int, int, int]:
        fact = preferred_fact(store, child, FactKind.BIRTH)
        return _date_key(_fact_date(fact) if fact else None)

    return sorted(map(PersonId, found), key=born)


def _child_line(store: Store, parent: PersonId, child: PersonId) -> ChildLine:
    """Of two relationships to one child the preferred one says the kind, else the biological one."""
    ids = _ids(store, "select id from parent_child where parent = ? and child = ?", parent, child)
    links = [store.get_as(ParentChild, RelationshipId(i)) for i in ids]
    valid = (link for link in links if link.certainty is not Certainty.DISPROVED)
    link = min(valid, key=lambda link: (not link.preferred, link.kind is not ParentKind.BIOLOGICAL))
    return ChildLine(**dict(person_ref(store, child)), kind=link.kind)


def _couples(store: Store, person: PersonId) -> tuple[CoupleLine, ...]:
    ids = _ids(
        store,
        """select distinct r.src from ref r join entity e on e.id = r.src
           where r.dst = ? and e.kind = ? and r.field like 'partners.%'""",
        person,
        EntityKind.COUPLE,
    )
    couples = [store.get_as(Couple, RelationshipId(i)) for i in ids]
    married = [(c, marriage_of(c)) for c in couples if c.certainty is not Certainty.DISPROVED]
    married.sort(key=lambda t: _date_key(t[1].date if t[1] else None))
    return tuple(_couple_line(store, person, couple, event) for couple, event in married)


def marriage_of(couple: Couple) -> CoupleEvent | None:
    """The preferred marriage, else the first one; a disproved one is none."""
    events = [e for e in couple.events if e.kind is CoupleEventKind.MARRIAGE and e.certainty is not Certainty.DISPROVED]
    return min(events, key=lambda e: not e.preferred, default=None)


def _couple_line(store: Store, person: PersonId, couple: Couple, marriage: CoupleEvent | None) -> CoupleLine:
    partner = next((p for p in couple.partners if p != person), None)
    return CoupleLine(
        relationship=couple.id,
        partner=person_ref(store, partner) if partner else None,
        partner_name=name_text(couple.partner_name) if couple.partner_name else None,
        marriage=(when_where(store, marriage.date, marriage.place) or "bez data a místa") if marriage else None,
    )


def _personas(store: Store, person: PersonId, limit: int | None) -> PersonaSummary:
    states: dict[PersonaId, IdentificationState] = {}
    for state in (IdentificationState.ACCEPTED, IdentificationState.PROPOSED):
        for i in _ids(store, "select persona from identification where person = ? and state = ?", person, state):
            states.setdefault(PersonaId(i), state)
    counts = list(states.values())
    return PersonaSummary(
        accepted=counts.count(IdentificationState.ACCEPTED),
        proposed=counts.count(IdentificationState.PROPOSED),
        items=_clipped(list(states), limit, lambda i: persona_line(store, i, person)),
    )


def _about[I: (LeadId, NoteId, ReasoningId)](store: Store, person: PersonId, kind: EntityKind, cls: type[I]) -> list[I]:
    """Entities of `kind` with the person in `about`."""
    ids = _ids(
        store,
        """select distinct r.src from ref r join entity e on e.id = r.src
           where r.dst = ? and e.kind = ? and r.field like 'about.%'""",
        person,
        kind,
    )
    return [cls(i) for i in ids]


def _valid_reasonings(store: Store, person: PersonId) -> list[ReasoningId]:
    about = _about(store, person, EntityKind.REASONING, ReasoningId)
    return [i for i in about if store.get_as(Reasoning, i).state is ReasoningState.VALID]
