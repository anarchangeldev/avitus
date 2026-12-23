"""What an adoption changes in our data: nothing is written here, `AdoptPlan.finding` says what to write.

The plan holds our facts and relationships of the persons concerned together with the new ones, so more personas of
one person can be planned at once: the second one finds what the first one brings.
"""

import re
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field

from pydantic import BaseModel, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.exchange.tree_claims import Claim, FactValue
from rodokmen.model.base import evolve
from rodokmen.model.common import Place
from rodokmen.model.conclusions import (
    AttributeFact,
    AttributeValue,
    Couple,
    CoupleEvent,
    EventFact,
    EventValue,
    NameFact,
    NameValue,
    ParentChild,
    Person,
)
from rodokmen.model.dates import DateBounds, GenDate
from rodokmen.model.enums import (
    Cardinality,
    Certainty,
    CoupleEventKind,
    FactKind,
    NameKind,
    ParentKind,
    Sex,
    cardinality,
)
from rodokmen.model.ids import FactId, PersonId, PlaceId, RelationshipId, id_sort_key
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import PlaceRef
from rodokmen.queries.persona_links import couples_of
from rodokmen.rules.integrity import id_key
from rodokmen.rules.privacy import DEATHS, says_died
from rodokmen.storage.store import Store, Transaction
from rodokmen.text_norm import normalize
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding

CHANGED_MEANWHILE = "changed_meanwhile"  # error code of `AdoptPlan.check`


@dataclass
class _Evidence:
    """Evidence of one conclusion; `added` is not in the data yet."""

    known: tuple[EvidenceRef, ...] = ()
    added: list[EvidenceRef] = field(default_factory=list[EvidenceRef])

    def add(self, ref: EvidenceRef, *, any_persona: bool = False) -> None:
        """Unless the record is there already with this persona or without any (`any_persona`: with whichever)."""
        same = [e for e in (*self.known, *self.added) if e.record == ref.record]
        if not any(any_persona or e.persona in (None, ref.persona) for e in same):
            self.added.append(ref)


@dataclass
class _Fact:
    id: FactId | None  # None = new
    kind: FactKind
    value: FactValue
    certainty: Certainty
    preferred: bool
    negated: bool
    evidence: _Evidence


@dataclass
class _Parent:
    id: RelationshipId | None
    parent: PersonId
    kind: ParentKind
    certainty: Certainty
    preferred: bool
    evidence: _Evidence


@dataclass
class _Event:
    known: CoupleEvent | None  # None = new
    kind: CoupleEventKind
    value: EventValue
    certainty: Certainty
    preferred: bool
    evidence: _Evidence


@dataclass
class _Couple:
    id: RelationshipId | None
    certainty: Certainty
    events: list[_Event]
    evidence: _Evidence


class AdoptPlan:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._version = store.data_version()
        self._facts: dict[PersonId, list[_Fact]] = {}
        self._parents: dict[PersonId, list[_Parent]] = {}  # by child
        self._couples: dict[tuple[PersonId, PersonId], list[_Couple]] = {}  # partners in ID order

    def check(self, _: Transaction) -> None:
        """For `apply_finding`: refuse to write when anything has changed since the plan was made."""
        if self._store.data_version() != self._version:
            raise RodokmenError(
                CHANGED_MEANWHILE,
                "Data se během přebírání pořád mění, nejspíš do nich zapisuje jiný proces; tahle část se nezapsala.",
                hint="zkus to za chvíli znovu; co už je převzaté, se nezdvojí",
            )

    # --- what the tree says

    def fact(self, person: PersonId, claim: Claim, certainty: Certainty, ref: EvidenceRef) -> list[str]:
        """The tree says `claim`; returns what of it is left out (Czech).

        A new fact is preferred only when nothing else competes with it, marked as preferred or not."""
        facts = self._facts_of(person)
        if claim.kind is FactKind.DEATH and claim.value == EventValue() and any(map(_says_died, facts)):
            return []  # that they died, no more: we know it, and it is no evidence of our day or place
        same = [
            f
            for f in facts
            if f.kind is claim.kind
            and not f.negated
            and (_agree(f.value, claim.value) or self._is_taken_from(ref, f.value, f.evidence, claim.value))
        ]
        if same:
            found = min(same, key=lambda f: f.certainty is Certainty.DISPROVED)
            found.evidence.add(ref)
            return [*_left_out(found.value, claim.value), *self._place_left_out(found.value, claim.value)]
        denied = next((f for f in facts if f.kind is claim.kind and f.negated and _agree(f.value, claim.value)), None)
        if denied is not None and denied.certainty is not Certainty.DISPROVED:
            return [f"{claim.kind.value} „{_text(claim.value)}“: náš fakt {denied.id} to popírá"]
        group = _group(claim.kind, claim.value)
        rivals = [f for f in facts if (f.preferred or not f.negated) and _group(f.kind, f.value) == group]
        facts.append(
            _Fact(
                id=None,
                kind=claim.kind,
                value=claim.value,
                certainty=certainty,
                preferred=cardinality(*group) is Cardinality.SINGLE and not _any_candidate(rivals),
                negated=False,
                evidence=_Evidence(added=[ref]),
            )
        )
        return []

    def parent(
        self, parent: PersonId, child: PersonId, pedigree: ParentKind | None, certainty: Certainty, ref: EvidenceRef
    ) -> None:
        """A tree that does not state the kind, or does not know it, agrees with whatever kind we have."""
        links = self._parents_of(child)
        unstated = pedigree in (None, ParentKind.UNKNOWN)
        same = [k for k in links if k.parent == parent and (unstated or k.kind is pedigree)]
        if same:
            min(same, key=lambda k: k.certainty is Certainty.DISPROVED).evidence.add(ref)
            return
        kind = pedigree or ParentKind.BIOLOGICAL
        links.append(
            _Parent(
                id=None,
                parent=parent,
                kind=kind,
                certainty=certainty,
                preferred=kind is ParentKind.BIOLOGICAL and self._is_place_free(links, parent),
                evidence=_Evidence(added=[ref]),
            )
        )

    def couple(
        self, a: PersonId, b: PersonId, events: tuple[EventValue, ...], certainty: Certainty, ref: EvidenceRef
    ) -> list[str]:
        """The two are partners and married as `events` say. One family of the tree is one evidence, from whichever
        partner it comes. Returns the couples of ours that may be the new one, and what is left out (Czech)."""
        couples = self._couples_of(a, b)
        alike: list[str] = []
        if not couples:
            alike = [
                f"pár {id} osoby {person} nemá známého partnera: může jít o týž pár, zkontroluj"
                for person in (a, b)
                for id in self._without_partner(person)
            ]
            couples.append(_Couple(id=None, certainty=certainty, events=[], evidence=_Evidence()))
        for value in events:
            known = [e for c in couples for e in c.events if e.kind is CoupleEventKind.MARRIAGE]
            same = next(
                (e for e in known if _agree(e.value, value) or self._is_taken_from(ref, e.value, e.evidence, value)),
                None,
            )
            if same is not None:
                same.evidence.add(ref, any_persona=True)
                alike += self._place_left_out(same.value, value)
                continue
            couples[0].events.append(
                _Event(
                    known=None,
                    kind=CoupleEventKind.MARRIAGE,
                    value=value,
                    certainty=certainty,
                    preferred=not _any_candidate(known),
                    evidence=_Evidence(added=[ref]),
                )
            )
        couples[0].evidence.add(ref, any_persona=True)
        return alike

    # --- what comes out

    @property
    def facts_new(self) -> int:
        marriages = sum(e.known is None for c in self._all_couples() if c.id is not None for e in c.events)
        return marriages + sum(f.id is None for facts in self._facts.values() for f in facts)

    @property
    def relations_new(self) -> int:
        parents = sum(k.id is None for links in self._parents.values() for k in links)
        return parents + sum(c.id is None for c in self._all_couples())

    @property
    def evidence_added(self) -> int:
        """To what we have; a new conclusion brings its own."""
        facts = [f.evidence for facts in self._facts.values() for f in facts if f.id is not None]
        parents = [k.evidence for links in self._parents.values() for k in links if k.id is not None]
        couples = [c.evidence for c in self._all_couples() if c.id is not None]
        events = [e.evidence for c in self._all_couples() for e in c.events if e.known is not None]
        return sum(len(e.added) for e in (*facts, *parents, *couples, *events))

    def finding(self) -> Finding:
        drafts: list[Draft] = []
        updates: list[Update] = []
        for person, facts in self._facts.items():
            for f in facts:
                if f.id is not None:
                    updates += _more_evidence(f.id, f.evidence)
                    continue
                drafts.append(
                    Draft(
                        kind=EntityKind.FACT,
                        data={
                            "kind": f.kind.value,
                            "person": str(person),
                            "certainty": f.certainty.value,
                            "preferred": f.preferred,
                            "evidence": _refs(f.evidence.added),
                            "value": _json(f.value),
                        },
                    )
                )
        for child, links in self._parents.items():
            for k in links:
                if k.id is not None:
                    updates += _more_evidence(k.id, k.evidence)
                    continue
                drafts.append(
                    Draft(
                        kind=EntityKind.PARENT_CHILD,
                        data={
                            "parent": str(k.parent),
                            "child": str(child),
                            "kind": k.kind.value,
                            "certainty": k.certainty.value,
                            "preferred": k.preferred,
                            "evidence": _refs(k.evidence.added),
                        },
                    )
                )
        for partners, couples in self._couples.items():
            for c in couples:
                events: list[JsonValue] = [_json(_couple_event(e)) for e in c.events]
                if c.id is not None:
                    updates += _more_evidence(c.id, c.evidence)
                    if any(e.evidence.added for e in c.events):
                        updates.append(Update(id=c.id, set={"events": events}))
                    continue
                drafts.append(
                    Draft(
                        kind=EntityKind.COUPLE,
                        data={
                            "partners": [str(p) for p in partners],
                            "events": events,
                            "certainty": c.certainty.value,
                            "evidence": _refs(c.evidence.added),
                        },
                    )
                )
        return Finding(drafts=tuple(drafts), updates=tuple(updates))

    # --- our data

    def _is_taken_from(self, ref: EvidenceRef, ours: FactValue, evidence: _Evidence, theirs: FactValue) -> bool:
        """Ours is what this very record says, only its place is in our register and the wording was not kept (so the
        conversion writes it): the same day, and the record names our place:
        the whole name before the first comma (`Testov, okres Jinov`)."""
        if not (isinstance(ours, EventValue) and isinstance(theirs, EventValue)):
            return False
        if ours.place is None or ours.place.place is None or ours.place.original is not None or theirs.place is None:
            return False
        if ours.date is None or _day(ours.date) != _day(theirs.date):
            return False
        if all(e.record != ref.record for e in (*evidence.known, *evidence.added)):
            return False
        village, _, _ = (theirs.place.original or "").partition(",")
        return _words(village) in self._names_of(ours.place.place)

    def _place_left_out(self, ours: FactValue, theirs: FactValue) -> list[str]:
        """The wording of the tree says more than the name of our place."""
        if not (isinstance(ours, EventValue) and isinstance(theirs, EventValue)):
            return []
        if ours.place is None or ours.place.place is None or theirs.place is None or not theirs.place.original:
            return []
        if theirs.place.original == ours.place.original:
            return []
        if _words(theirs.place.original) in self._names_of(ours.place.place):
            return []
        return [f"místo „{theirs.place.original}“ zůstává u persony, stejný fakt už máme"]

    def _names_of(self, place: PlaceId) -> set[str]:
        return {_words(n.text) for n in self._store.get_as(Place, place).names}

    def _all_couples(self) -> Iterable[_Couple]:
        return (c for couples in self._couples.values() for c in couples)

    def _facts_of(self, person: PersonId) -> list[_Fact]:
        if person not in self._facts:
            rows = self._store.conn.execute("select distinct id from fact where person = ?", (person,))
            entities = [self._store.get(FactId(i)) for i in sorted((str(r[0]) for r in rows), key=id_key)]
            self._facts[person] = [
                _Fact(
                    id=f.id,
                    kind=f.kind,
                    value=f.value,
                    certainty=f.certainty,
                    preferred=f.preferred,
                    negated=f.negated,
                    evidence=_Evidence(known=tuple(e for e in f.evidence if isinstance(e, EvidenceRef))),
                )
                for f in entities
                if isinstance(f, NameFact | EventFact | AttributeFact)
            ]
        return self._facts[person]

    def _parents_of(self, child: PersonId) -> list[_Parent]:
        if child not in self._parents:
            rows = self._store.conn.execute("select distinct id from parent_child where child = ?", (child,))
            ids = [RelationshipId(i) for i in sorted((str(r[0]) for r in rows), key=id_key)]
            self._parents[child] = [
                _Parent(
                    id=k.id,
                    parent=k.parent,
                    kind=k.kind,
                    certainty=k.certainty,
                    preferred=k.preferred,
                    evidence=_Evidence(known=k.evidence),
                )
                for k in (self._store.get_as(ParentChild, id) for id in ids)
            ]
        return self._parents[child]

    def _couples_of(self, a: PersonId, b: PersonId) -> list[_Couple]:
        """Couples of the two (a pair may have more), those not disproved first."""
        first, second = sorted((a, b), key=id_sort_key)
        key = (first, second)
        if key not in self._couples:
            found = [self._store.get_as(Couple, id) for id in sorted(couples_of(self._store, a), key=id_sort_key)]
            ours = sorted((c for c in found if c.partners == key), key=lambda c: c.certainty is Certainty.DISPROVED)
            self._couples[key] = [
                _Couple(
                    id=c.id,
                    certainty=c.certainty,
                    events=[
                        _Event(
                            known=e,
                            kind=e.kind,
                            value=EventValue(date=e.date, place=e.place),
                            certainty=e.certainty,
                            preferred=e.preferred,
                            evidence=_Evidence(known=e.evidence),
                        )
                        for e in c.events
                    ],
                    evidence=_Evidence(known=c.evidence),
                )
                for c in ours
            ]
        return self._couples[key]

    def _without_partner(self, person: PersonId) -> list[RelationshipId]:
        found = (self._store.get_as(Couple, id) for id in couples_of(self._store, person))
        return [c.id for c in found if len(c.partners) == 1 and c.certainty is not Certainty.DISPROVED]

    def _is_place_free(self, links: list[_Parent], parent: PersonId) -> bool:
        """No biological parent of the same sex is preferred; one of unknown sex needs either of the two places."""
        preferred = [self._sex(k.parent) for k in links if k.kind is ParentKind.BIOLOGICAL and k.preferred]
        sex = self._sex(parent)
        return len(preferred) < 2 if sex is Sex.U else sex not in preferred

    def _sex(self, person: PersonId) -> Sex:
        return self._store.get_as(Person, person).sex


def _group(kind: FactKind, value: FactValue) -> tuple[FactKind, NameKind | None]:
    """Facts of one group compete for `preferred` (`cardinality`)."""
    return (kind, value.name.kind if isinstance(value, NameValue) else None)


def _any_candidate(rivals: Iterable[_Fact | _Event]) -> bool:
    return any(r.preferred or r.certainty is not Certainty.DISPROVED for r in rivals)


def _says_died(fact: _Fact) -> bool:
    value = fact.value
    if fact.kind not in DEATHS or fact.negated or not isinstance(value, EventValue):
        return False
    return fact.certainty is not Certainty.DISPROVED and says_died(value)


def _agree(ours: FactValue, theirs: FactValue) -> bool:
    """The same name; or the same day, text and place, whichever way the date is written (as
    `queries.facts.value_key`). The place is compared by its wording: a tree does not know our places."""
    match ours, theirs:
        case NameValue(name=a), NameValue(name=b):
            return (a.kind, a.given, a.surname) == (b.kind, b.given, b.surname)
        case EventValue(), EventValue():
            return _day(ours.date) == _day(theirs.date) and _wording(ours.place) == _wording(theirs.place)
        case AttributeValue(), AttributeValue():
            same_time = ours.period is None and _day(ours.date) == _day(theirs.date)
            return same_time and ours.text == theirs.text and _wording(ours.place) == _wording(theirs.place)
        case _:
            return False


def _day(date: GenDate | None) -> DateBounds | str | None:
    return None if date is None else date.bounds() or date.original


def _words(text: str) -> str:
    """Normalized words, without what is between them."""
    return " ".join(re.findall(r"\w+", normalize(text)))


def _wording(place: PlaceRef | None) -> Hashable:
    """The house number decides only when there is nothing else."""
    if place is None:
        return None
    return place.original or (place.place, place.house_number)


def _text(value: FactValue) -> str:
    if isinstance(value, NameValue):
        parts = (value.name.given, value.name.surname)
    else:
        place = value.place.original if value.place is not None else None
        date = value.date.original if value.date is not None else None
        parts = (value.text if isinstance(value, AttributeValue) else None, date, place)
    return " ".join(p for p in parts if p)


def _left_out(ours: FactValue, theirs: FactValue) -> list[str]:
    """The age and the cause do not decide whether two events agree; a different one would vanish silently."""
    if not (isinstance(ours, EventValue) and isinstance(theirs, EventValue)):
        return []
    out: list[str] = []
    if theirs.age is not None and theirs.age != ours.age:
        out.append(f"věk „{theirs.age.original}“ zůstává u persony, stejný fakt už máme")
    if theirs.cause is not None and theirs.cause != ours.cause:
        out.append(f"příčina „{theirs.cause}“ zůstává u persony, stejný fakt už máme")
    return out


def _couple_event(e: _Event) -> CoupleEvent:
    if e.known is not None:
        return evolve(e.known, evidence=(*e.evidence.known, *e.evidence.added))
    return CoupleEvent(
        kind=e.kind,
        date=e.value.date,
        place=e.value.place,
        certainty=e.certainty,
        preferred=e.preferred,
        evidence=tuple(e.evidence.added),
    )


def _more_evidence(id: FactId | RelationshipId, evidence: _Evidence) -> list[Update]:
    return [Update(id=id, append={"evidence": tuple(map(_json, evidence.added))})] if evidence.added else []


def _refs(refs: Iterable[EvidenceRef]) -> list[JsonValue]:
    return [_json(ref) for ref in refs]


def _json(value: BaseModel) -> JsonValue:
    data: JsonValue = value.model_dump(mode="json", exclude_none=True)
    return data
