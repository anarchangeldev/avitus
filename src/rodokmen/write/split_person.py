"""One person who is in truth two people becomes two: the chosen entries of registers and what stands on them go to a
new one.

A fact or a relationship goes by its evidence: when all of it is about the new person it moves, when only a part is,
both have it, each with its own evidence. What nobody can tell stays with the old person and is reported."""

from collections.abc import Iterable
from typing import Final

from pydantic import AwareDatetime

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import (
    AttributeFact,
    Couple,
    EventFact,
    Identification,
    NameFact,
    ParentChild,
    Person,
)
from rodokmen.model.enums import Certainty, IdentificationState, ParentKind, Sex
from rodokmen.model.ids import (
    Agent,
    FactId,
    IdentificationId,
    PersonaId,
    PersonId,
    RecordId,
    RelationshipId,
    id_sort_key,
)
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona
from rodokmen.model.values import Attribution
from rodokmen.storage.layout import id_key
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.redirects import get_exact

type _Item = NameFact | EventFact | AttributeFact | ParentChild | Couple

_CONCLUSIONS: Final = ("tv-", "vz-", "zt-")


class SplitPerson(Frozen):
    kept: PersonId
    created: PersonId
    personas: tuple[PersonaId, ...]
    moved: tuple[str, ...]  # facts and relationships that are now of the new person
    both: dict[str, str]  # those both have: the old one and its copy
    unclear: tuple[str, ...]  # stayed, but their evidence does not say whose they are
    mentions: tuple[str, ...]  # what else names the old person: somebody has to read it


def split_person(
    store: Store,
    tx: Transaction,
    person: PersonId,
    chosen: tuple[PersonaId | RecordId, ...],
    reason: str,
    by: Agent,
    now: AwareDatetime,
) -> SplitPerson:
    old = get_exact(tx, person)
    assert isinstance(old, Person)
    decided = _identifications(store, tx, person)
    going = _chosen(tx, person, chosen, decided)
    new = tx.new_id(PersonId)
    author = Attribution(by=by, at=now)
    sides = _Sides(decided, going, _records(tx, decided))
    moved: list[str] = []
    both: dict[str, str] = {}
    unclear: list[str] = []
    tx.put(Person(id=new, sex=old.sex, life=old.life, privacy=old.privacy, attribution=author))
    for one in decided:
        if one.persona not in going:
            continue
        tx.put(evolve(one, person=new, attribution=evolve(one.attribution, changed=now)))
        tx.put(  # so that nobody joins them again by the same likeness
            Identification(
                id=tx.new_id(IdentificationId),
                persona=one.persona,
                person=person,
                state=IdentificationState.REJECTED,
                certainty=Certainty.PROBABLE,
                reason=reason,
                attribution=author,
            )
        )
    left: list[_Item] = []
    gained: list[_Item] = []
    for item in (*_facts(store, tx, person), *_links(store, tx, person)):
        ours, theirs, doubt = sides.of(item)
        if doubt:
            unclear.append(str(item.id))
        if not theirs:
            left.append(item)
        elif not ours:
            gained.append(_of_other(item, person, new))
            moved.append(str(item.id))
        else:
            left.append(_with(item, ours))
            copy = _of_other(_with(item, theirs), person, new)
            copy = evolve(copy, id=tx.new_id(RelationshipId if isinstance(item, ParentChild | Couple) else FactId))
            if isinstance(copy, ParentChild) and copy.parent == new:
                copy = evolve(copy, preferred=False)  # the child keeps the old person as the preferred one
            gained.append(copy)
            both[str(item.id)] = str(copy.id)
    changed = {*moved, *both, *both.values()}
    for of, items, others in ((person, left, gained), (new, gained, left)):
        for item in _settled(tx, of, items, others):
            if str(item.id) in changed or item not in items:
                tx.put(evolve(item, attribution=evolve(item.attribution, changed=now)))
    _in_parents_order(store, tx, person, new, left, gained)
    if set(old.couple_order) & {*moved}:
        order = tuple(c for c in old.couple_order if c not in moved)
        tx.put(evolve(old, couple_order=order, attribution=evolve(old.attribution, changed=now)))
    return SplitPerson(
        kept=person,
        created=new,
        personas=tuple(sorted(going, key=id_key)),
        moved=tuple(sorted(moved, key=id_key)),
        both=both,
        unclear=tuple(sorted(unclear, key=id_key)),
        mentions=_mentions(store, person),
    )


# ---------------------------------------------------------------- who is who


def _identifications(store: Store, tx: Transaction, person: PersonId) -> list[Identification]:
    """Those that say a persona is the person, or may be."""
    rows = store.conn.execute(
        "select distinct id from identification where person = ? and state <> ? order by id",
        (person, IdentificationState.REJECTED.value),
    ).fetchall()
    found = (tx.get(IdentificationId(str(id))) for (id,) in rows)
    return [i for i in found if isinstance(i, Identification)]


def _records(tx: Transaction, decided: Iterable[Identification]) -> dict[PersonaId, RecordId]:
    personas = (tx.get(i.persona) for i in decided)
    return {p.id: p.record for p in personas if isinstance(p, Persona)}


def _chosen(
    tx: Transaction, person: PersonId, chosen: tuple[PersonaId | RecordId, ...], decided: list[Identification]
) -> frozenset[PersonaId]:
    records = _records(tx, decided)
    going: set[PersonaId] = set()
    for id in chosen:
        found = {p for p, record in records.items() if id in (p, record)}
        if not found:
            raise RodokmenError(
                "not_identified",
                f"{id} není ztotožněné s {person}, nemá co přejít.",
                f"které zápisy osoba má: rodokmen person show {person}",
            )
        going |= found
    accepted = {i.persona for i in decided if i.state is IdentificationState.ACCEPTED}
    if not accepted - going:
        raise RodokmenError(
            "nothing_left",
            f"{person} by nezbyl žádný zápis.",
            "vyber jen zápisy toho druhého člověka",
        )
    return frozenset(going)


class _Sides:
    """Which of the two people a piece of evidence is about."""

    def __init__(
        self, decided: list[Identification], going: frozenset[PersonaId], records: dict[PersonaId, RecordId]
    ) -> None:
        self._going = going
        self._staying = {i.persona for i in decided} - going
        self._gone_records = {records[p] for p in going}
        self._kept_records = {records[p] for p in self._staying}

    def of(self, item: _Item) -> tuple[set[object], set[object], bool]:
        """The evidence of the old person, that of the new one, and whether some of it may be about either."""
        ours: set[object] = set()
        theirs: set[object] = set()
        doubt = False
        for ref in _evidence(item):
            is_new = False
            if isinstance(ref, EvidenceRef) and ref.persona in self._going:
                is_new = True
            elif isinstance(ref, EvidenceRef) and ref.persona not in self._staying and ref.record in self._gone_records:
                is_new = ref.record not in self._kept_records  # else the entry names both
                doubt = doubt or not is_new
            (theirs if is_new else ours).add(ref)
        return ours, theirs, doubt


def _evidence(item: _Item) -> tuple[object, ...]:
    if isinstance(item, Couple):
        return (*item.evidence, *(ref for event in item.events for ref in event.evidence))
    return tuple(item.evidence)


# ---------------------------------------------------------------- what they have


def _facts(store: Store, tx: Transaction, person: PersonId) -> list[_Item]:
    rows = store.conn.execute("select distinct id from fact where person = ? order by id", (person,)).fetchall()
    found = (tx.get(FactId(str(id))) for (id,) in rows)
    return [f for f in found if isinstance(f, NameFact | EventFact | AttributeFact)]


def _links(store: Store, tx: Transaction, person: PersonId) -> list[_Item]:
    rows = store.conn.execute(
        "select distinct src from ref where dst = ? and src like 'vz-%' order by src", (person,)
    ).fetchall()
    found = (tx.get(RelationshipId(str(id))) for (id,) in rows)
    return [
        link
        for link in found
        if (isinstance(link, ParentChild) and person in (link.parent, link.child))
        or (isinstance(link, Couple) and person in link.partners)
    ]


def _with(item: _Item, refs: set[object]) -> _Item:
    """`item` as only this evidence shows it; an event of a couple without any evidence stays with both."""
    evidence = tuple(ref for ref in item.evidence if ref in refs)
    if not isinstance(item, Couple):
        return evolve(item, evidence=evidence)
    events = tuple(
        evolve(event, evidence=tuple(ref for ref in event.evidence if ref in refs))
        for event in item.events
        if not event.evidence or any(ref in refs for ref in event.evidence)
    )
    return evolve(item, evidence=evidence, events=events)


def _of_other(item: _Item, old: PersonId, new: PersonId) -> _Item:
    if isinstance(item, ParentChild):
        return evolve(item, **{"parent" if item.parent == old else "child": new})
    if isinstance(item, Couple):
        partners = sorted((new if p == old else p for p in item.partners), key=id_sort_key)
        return evolve(item, partners=tuple(partners))
    return evolve(item, person=new)


def _children(items: list[_Item]) -> set[PersonId]:
    return {i.child for i in items if isinstance(i, ParentChild)}


def _settled(tx: Transaction, of: PersonId, items: list[_Item], others: list[_Item]) -> list[_Item]:
    """With the only father or mother left preferred, and couples without the children of the other person."""
    foreign = _children(others) - _children(items)
    parents: dict[Sex, list[ParentChild]] = {}
    for item in items:
        if isinstance(item, ParentChild) and item.child == of and item.kind is ParentKind.BIOLOGICAL:
            parent = tx.get(item.parent)
            if isinstance(parent, Person) and item.certainty is not Certainty.DISPROVED:
                parents.setdefault(parent.sex, []).append(item)
    alone = {found[0].id for found in parents.values() if len(found) == 1 and not found[0].preferred}
    settled: list[_Item] = []
    for item in items:
        if item.id in alone:
            settled.append(evolve(item, preferred=True))
        elif isinstance(item, Couple) and foreign & {*item.child_order}:
            settled.append(evolve(item, child_order=tuple(c for c in item.child_order if c not in foreign)))
        else:
            settled.append(item)
    return settled


def _in_parents_order(
    store: Store, tx: Transaction, old: PersonId, new: PersonId, left: list[_Item], gained: list[_Item]
) -> None:
    """The place among the siblings: of the one whose parents they are, or of both."""
    of_old, of_new = ({i.parent for i in items if isinstance(i, ParentChild)} for items in (left, gained))
    rows = store.conn.execute(
        "select distinct src from ref where dst = ? and field glob 'child_order.*'", (old,)
    ).fetchall()
    for (id,) in rows:
        couple = tx.get(RelationshipId(str(id)))
        if not isinstance(couple, Couple) or not of_new & {*couple.partners}:
            continue
        instead = (old, new) if of_old & {*couple.partners} else (new,)
        order = (c for child in couple.child_order for c in (instead if child == old else (child,)))
        tx.put(evolve(couple, child_order=tuple(order)))


def _mentions(store: Store, person: PersonId) -> tuple[str, ...]:
    rows = store.conn.execute("select distinct src from ref where dst = ?", (person,)).fetchall()
    return tuple(sorted((str(s) for (s,) in rows if not str(s).startswith(_CONCLUSIONS)), key=id_key))
