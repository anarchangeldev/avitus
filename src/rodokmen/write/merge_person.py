"""Two entries of one human being become one person: with the facts, records, relatives and pictures of both.

Nothing is decided in silence: facts that differ stay both (the preferred one of the kept person wins) and what cannot
be true of one person is refused. The old ID leads to the kept one."""

from collections.abc import Iterable
from typing import Final

from pydantic import AwareDatetime

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import (
    AttributeFact,
    Couple,
    CoupleEvent,
    EventFact,
    Identification,
    NameFact,
    ParentChild,
    Person,
)
from rodokmen.model.config import ProjectConfig
from rodokmen.model.enums import (
    SINGLE_FACTS,
    Certainty,
    FactKind,
    IdentificationState,
    LifeStatus,
    NameKind,
    ParentKind,
    PrivacyOverride,
    Sex,
)
from rodokmen.model.ids import EntityId, FactId, IdentificationId, PersonId, RelationshipId
from rodokmen.model.lists import IdRedirect
from rodokmen.queries.facts import AnyFact, value_key, weakest
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.merge_record import check_texts
from rodokmen.write.redirects import get_exact
from rodokmen.write.renumber import repoint

_NOTE: Final = "sloučeno: tatáž osoba byla v databázi dvakrát"
_ONCE: Final = (FactKind.BIRTH, FactKind.DEATH)  # different days of these mean two people


class MergedPerson(Frozen):
    kept: PersonId
    removed: PersonId
    same_facts: tuple[tuple[FactId, FactId], ...]  # say the same: for `fact merge`
    conflicts: tuple[FactKind, ...]  # of what one has once there are now more values
    joined: dict[str, str]  # relationships and identifications both had: the removed one and the one it became
    references: tuple[str, ...]


def merge_person(
    store: Store, tx: Transaction, config: ProjectConfig, keep: PersonId, drop: PersonId, now: AwareDatetime
) -> MergedPerson:
    if keep == drop:
        raise RodokmenError("usage", "Zadej dvě různé osoby.", "rodokmen person merge PONECHAT ODSTRANIT")
    kept, dropped = _person(tx, keep), _person(tx, drop)
    _check_config(config, keep, drop)
    _check_one_person(store, kept, dropped)
    ours, theirs = _facts(store, tx, keep), _facts(store, tx, drop)
    _check_days(ours, theirs, keep, drop)
    check_texts(store, keep, drop)
    kept_links = _links(store, keep)
    changed = set(repoint(store, tx, drop, keep))
    _one_preferred(tx, ours, theirs)
    joined = {
        **_join_identifications(store, tx, keep, changed),
        **_join_relationships(store, tx, keep, kept_links, changed),
    }
    tx.put(_filled(_person(tx, keep), _person(tx, drop), now))  # as they are now: the couples may have been joined
    _remove(tx, drop, keep)
    return MergedPerson(
        kept=keep,
        removed=drop,
        same_facts=tuple(
            (a.id, b.id) for b in theirs for a in ours if _group(a) == _group(b) and value_key(a) == value_key(b)
        ),
        conflicts=_conflicts(ours, theirs),
        joined=joined,
        references=tuple(sorted(changed - {str(drop), *joined})),
    )


def _person(tx: Transaction, id: PersonId) -> Person:
    person = get_exact(tx, id)
    assert isinstance(person, Person)
    return person


# ---------------------------------------------------------------- what cannot be one person


def _check_config(config: ProjectConfig, keep: PersonId, drop: PersonId) -> None:
    if drop == config.root_person:
        raise RodokmenError(
            "in_config",
            f"{drop} je v rodokmen.toml jako výchozí osoba.",
            f"ponech ji: rodokmen person merge {drop} {keep}",
        )


def _check_one_person(store: Store, kept: Person, dropped: Person) -> None:
    if Sex.U not in (kept.sex, dropped.sex) and kept.sex is not dropped.sex:
        raise _not_same(kept.id, dropped.id, "mají různé pohlaví")
    if {kept.life, dropped.life} == {LifeStatus.LIVING, LifeStatus.DECEASED}:
        raise _not_same(kept.id, dropped.id, "jeden žije a druhý zemřel")
    pair = {"a": kept.id, "b": dropped.id, "accepted": IdentificationState.ACCEPTED.value}
    related = store.conn.execute(
        "select id from parent_child where (parent = :a and child = :b) or (parent = :b and child = :a)", pair
    ).fetchone()
    if related is not None:
        raise _not_same(kept.id, dropped.id, f"jeden je rodič druhého ({related[0]})")
    if link := next((c for c in _links(store, kept.id) if isinstance(c, Couple) and dropped.id in c.partners), None):
        raise _not_same(kept.id, dropped.id, f"jsou partneři ({link.id})")
    shared = store.conn.execute(
        """select p.record from identification i join persona p on p.id = i.persona
           join persona q on q.record = p.record and q.id <> p.id
           join identification j on j.persona = q.id
           where i.person = :a and j.person = :b and i.state = :accepted and j.state = :accepted""",
        pair,
    ).fetchone()
    if shared is not None:
        raise _not_same(kept.id, dropped.id, f"zápis {shared[0]} je jmenuje oba vedle sebe")


def _check_days(ours: list[AnyFact], theirs: list[AnyFact], keep: PersonId, drop: PersonId) -> None:
    """Two documented births or deaths that cannot be on one day."""
    for a in ours:
        for b in theirs:
            if a.kind is not b.kind or a.kind not in _ONCE or a.negated or b.negated:
                continue
            if not (isinstance(a, EventFact) and isinstance(b, EventFact) and a.value.date and b.value.date):
                continue
            if {a.certainty, b.certainty} != {Certainty.DOCUMENTED}:
                continue
            one, two = a.value.date.bounds(), b.value.date.bounds()
            if one is None or two is None:
                continue
            apart = (one.latest and two.earliest and one.latest < two.earliest) or (
                two.latest and one.earliest and two.latest < one.earliest
            )
            if apart:
                raise _not_same(keep, drop, f"{a.id} a {b.id} jsou doložené a nemůžou být týž den")


def _not_same(keep: PersonId, drop: PersonId, why: str) -> RodokmenError:
    return RodokmenError(
        "not_same", f"{keep} a {drop} nejsou týž člověk: {why}.", "je-li to chyba v datech, nejdřív ji oprav"
    )


# ---------------------------------------------------------------- facts


def _facts(store: Store, tx: Transaction, person: PersonId) -> list[AnyFact]:
    rows = store.conn.execute("select distinct id from fact where person = ? order by id", (person,)).fetchall()
    found = (tx.get(FactId(str(id))) for (id,) in rows)
    return [f for f in found if isinstance(f, NameFact | EventFact | AttributeFact)]


def _group(fact: AnyFact) -> tuple[FactKind, NameKind | None, bool]:
    return fact.kind, fact.value.name.kind if isinstance(fact, NameFact) else None, fact.negated


def _single(fact: AnyFact) -> bool:
    return fact.kind in SINGLE_FACTS or (isinstance(fact, NameFact) and fact.value.name.kind is NameKind.BIRTH)


def _one_preferred(tx: Transaction, ours: list[AnyFact], theirs: list[AnyFact]) -> None:
    taken = {_group(f) for f in ours if f.preferred and _single(f)}
    for fact in theirs:
        if fact.preferred and _group(fact) in taken:
            current = tx.get(fact.id)
            assert isinstance(current, NameFact | EventFact | AttributeFact)
            tx.put(evolve(current, preferred=False))


def _conflicts(ours: list[AnyFact], theirs: list[AnyFact]) -> tuple[FactKind, ...]:
    def values(facts: list[AnyFact]) -> dict[tuple[FactKind, NameKind | None, bool], set[object]]:
        found: dict[tuple[FactKind, NameKind | None, bool], set[object]] = {}
        for f in facts:
            if _single(f) and not f.negated and f.certainty is not Certainty.DISPROVED:
                found.setdefault(_group(f), set()).add(value_key(f))
        return found

    mine, other = values(ours), values(theirs)
    return tuple(dict.fromkeys(g[0] for g in mine if g in other and mine[g] != other[g]))


# ---------------------------------------------------------------- what both had


def _links(store: Store, person: PersonId) -> list[ParentChild | Couple]:
    rows = store.conn.execute(
        "select distinct src from ref where dst = ? and src like 'vz-%' order by src", (person,)
    ).fetchall()
    found = (store.get(RelationshipId(str(id))) for (id,) in rows)
    return [
        link
        for link in found
        if (isinstance(link, ParentChild) and person in (link.parent, link.child))
        or (isinstance(link, Couple) and person in link.partners)
    ]


def _join_identifications(store: Store, tx: Transaction, keep: PersonId, changed: set[str]) -> dict[str, str]:
    """Of one persona with the person: the decision is one, and accepted says more than proposed. A rejection of one
    of the two says that they are two people, so somebody has to reopen it with a reason first."""
    joined: dict[str, str] = {}
    first: dict[str, Identification] = {}
    ids = {str(r[0]) for r in store.conn.execute("select id from identification where person = ?", (keep,)).fetchall()}
    for id in [*sorted(ids), *sorted(c for c in changed if c.startswith("zt-") and c not in ids)]:
        found = tx.get(IdentificationId(id))
        assert isinstance(found, Identification)
        if found.person != keep:
            continue
        other = first.setdefault(str(found.persona), found)
        if other is found:
            continue
        if other.state is not found.state and IdentificationState.REJECTED in (other.state, found.state):
            no, yes = (other, found) if other.state is IdentificationState.REJECTED else (found, other)
            raise _rejected(store, no, yes)
        if other.state is not found.state:
            better = found.state is IdentificationState.ACCEPTED
        else:
            better = _surer(found.certainty, other.certainty)
        if better:
            first[str(found.persona)] = evolve(found, id=other.id)
            tx.put(first[str(found.persona)])
        _become(store, tx, found.id, other.id, changed)
        joined[str(found.id)] = str(other.id)
    return joined


def _rejected(store: Store, no: Identification, yes: Identification) -> RodokmenError:
    before = store.get_as(Identification, no.id)  # of the person it names in the data, not yet of the kept one
    reason = f"„{before.reason}“" if before.reason else f"viz zdůvodnění {before.reasoning}"
    return RodokmenError(
        "identifications_differ",
        f"{before.id} říká, že {before.persona} není {before.person}: {reason}. U druhé osoby je {label(yes.state)}.",
        "jsou-li přesto jeden člověk, vrať zamítnutí na návrh a sluč je znovu: "
        f'rodokmen identify {before.persona} {before.person} --propose --reason "…"',
    )


def _join_relationships(
    store: Store, tx: Transaction, keep: PersonId, before: list[ParentChild | Couple], changed: set[str]
) -> dict[str, str]:
    joined: dict[str, str] = {}
    ours = [str(link.id) for link in before]
    known: dict[object, RelationshipId] = {}
    for id in [*ours, *sorted(c for c in changed if c.startswith("vz-") and c not in ours)]:
        link = _link(tx, id)
        if isinstance(link, ParentChild):
            key: object = (link.parent, link.child, link.kind)
        elif isinstance(link, Couple) and keep in link.partners and len(link.partners) == 2:
            key = link.partners
        else:
            continue  # with an unknown partner nobody can tell whether it is the same couple
        first = _link(tx, str(known.setdefault(key, link.id)))
        if first is None or first.id == link.id:
            continue
        if isinstance(first, ParentChild) and isinstance(link, ParentChild):
            tx.put(_one_parent(first, link))
        elif isinstance(first, Couple) and isinstance(link, Couple):
            tx.put(_one_couple(first, link))
        _become(store, tx, link.id, first.id, changed)
        joined[str(link.id)] = str(first.id)
    _one_preferred_parent(tx, keep, [i for i in [*ours, *sorted(changed)] if i.startswith("vz-") and i not in joined])
    return joined


def _link(tx: Transaction, id: str) -> ParentChild | Couple | None:
    found = tx.get(RelationshipId(id))
    return found if isinstance(found, ParentChild | Couple) else None


def _one_parent(kept: ParentChild, dropped: ParentChild) -> ParentChild:
    return evolve(
        kept,
        certainty=dropped.certainty if _surer(dropped.certainty, kept.certainty) else kept.certainty,
        preferred=kept.preferred or dropped.preferred,
        evidence=tuple(dict.fromkeys((*kept.evidence, *dropped.evidence))),
    )


def _one_couple(kept: Couple, dropped: Couple) -> Couple:
    events = list(kept.events)
    for event in dropped.events:
        what = (event.kind, event.date, event.place)
        same = next((i for i, e in enumerate(events) if (e.kind, e.date, e.place) == what), None)
        if same is not None:
            events[same] = _one_event(events[same], event)
        else:
            taken = event.preferred and any(e.preferred and e.kind is event.kind for e in events)
            events.append(evolve(event, preferred=False) if taken else event)
    return evolve(
        kept,
        events=tuple(events),
        child_order=tuple(dict.fromkeys((*kept.child_order, *dropped.child_order))),
        certainty=dropped.certainty if _surer(dropped.certainty, kept.certainty) else kept.certainty,
        evidence=tuple(dict.fromkeys((*kept.evidence, *dropped.evidence))),
    )


def _one_event(kept: CoupleEvent, dropped: CoupleEvent) -> CoupleEvent:
    return evolve(
        kept,
        certainty=dropped.certainty if _surer(dropped.certainty, kept.certainty) else kept.certainty,
        preferred=kept.preferred or dropped.preferred,
        evidence=tuple(dict.fromkeys((*kept.evidence, *dropped.evidence))),
        description=kept.description or dropped.description,
    )


def _one_preferred_parent(tx: Transaction, child: PersonId, ids: Iterable[str]) -> None:
    """The kept person's parents come first in `ids`; another father or mother stays as a candidate."""
    taken: set[Sex] = set()
    for id in dict.fromkeys(ids):
        link = _link(tx, id)
        if not isinstance(link, ParentChild) or link.child != child or link.kind is not ParentKind.BIOLOGICAL:
            continue
        parent = tx.get(link.parent)
        if not link.preferred or not isinstance(parent, Person):
            continue
        if parent.sex in taken and parent.sex is not Sex.U:
            tx.put(evolve(link, preferred=False))
        taken.add(parent.sex)


def _surer(a: Certainty, b: Certainty) -> bool:
    return a is not b and weakest((a, b)) is b


def _become(store: Store, tx: Transaction, old: EntityId, new: EntityId, changed: set[str]) -> None:
    changed |= {*repoint(store, tx, old, new)}
    changed -= {str(old)}
    _remove(tx, old, new)


# ---------------------------------------------------------------- the person


def _filled(kept: Person, dropped: Person, now: AwareDatetime) -> Person:
    """With the pictures of both and what only the removed one said; who was to be hidden stays hidden."""
    hide = PrivacyOverride.HIDE in (kept.privacy, dropped.privacy)
    return evolve(
        kept,
        sex=dropped.sex if kept.sex is Sex.U else kept.sex,
        life=dropped.life if kept.life is LifeStatus.UNKNOWN else kept.life,
        privacy=PrivacyOverride.HIDE if hide else kept.privacy,
        display_name=kept.display_name or dropped.display_name,
        media=tuple(dict.fromkeys((*kept.media, *dropped.media))),
        external_ids=tuple(dict.fromkeys((*kept.external_ids, *dropped.external_ids))),
        couple_order=tuple(dict.fromkeys((*kept.couple_order, *dropped.couple_order))),
        attribution=evolve(kept.attribution, changed=now),
    )


def _remove(tx: Transaction, old: EntityId, new: EntityId) -> None:
    tx.delete(old)
    tx.add_redirect(IdRedirect.model_validate({"old": old, "new": (new,), "note": _NOTE}))
