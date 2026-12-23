"""What `ideas` reads: the conclusions that hold, and only the dates exact enough to be counted with.

Disproved and negated conclusions are left out, and facts marked confidential or private too: an idea is meant to
become a story on the website.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from functools import cached_property

from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, Couple, CoupleEvent, EventFact, NameFact, ParentChild, Person
from rodokmen.model.dates import GenDate, has_misread_year
from rodokmen.model.enums import Certainty, DateModifier, DateQuality, FactKind, Restriction
from rodokmen.model.ids import PersonId, RelationshipId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.project import Project
from rodokmen.queries.facts import AnyFact, best_fact, display_name, life_years, weakest
from rodokmen.queries.lineage import ParentLink, preferred_parents
from rodokmen.queries.person import marriage_of
from rodokmen.rules.integrity import id_key
from rodokmen.rules.privacy import is_private_in, limits_of
from rodokmen.storage.store import Store

_HIDDEN = (Restriction.CONFIDENTIAL, Restriction.PRIVACY)


class IdeaPerson(Frozen):
    id: PersonId
    name: str
    years: str
    may_live: bool  # private by the rule of the website (`rules.privacy`)


class Support(Frozen):
    """What a part of an idea stands on."""

    ids: tuple[str, ...]  # `tv-…` and `vz-…`
    evidence: tuple[str, ...]  # `ci-…`, or `hl-…`
    certainty: Certainty


class Dated(Frozen):
    day: date  # Gregorian
    source_day: tuple[int, int]  # month and day as the source states them
    support: Support


class Wedding(Frozen):
    couple: Couple
    event: CoupleEvent
    day: date | None  # None = not exact
    support: Support


def _known(date: GenDate | None) -> bool:
    """A date as the source states it: not „asi“, „před“, computed, guessed or hard to read."""
    return (
        date is not None
        and date.start is not None
        and date.modifier is DateModifier.EXACT
        and date.quality is DateQuality.STATED
        and not date.uncertain_reading
        and not has_misread_year(date)
    )


def exact_day(value: GenDate | None) -> date | None:
    if value is None or not _known(value) or value.start is None or value.start.day is None:
        return None
    return value.start.first_day(value.calendar)


def exact_year(value: GenDate | None) -> int | None:
    return value.start.year if value is not None and _known(value) and value.start is not None else None


def evidence_of(items: Iterable[object]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(e.record) if isinstance(e, EvidenceRef) else str(e) for e in items))


def support_of(*parts: Support) -> Support:
    return Support(
        ids=tuple(sorted({i for p in parts for i in p.ids}, key=id_key)),
        evidence=tuple(sorted({e for p in parts for e in p.evidence}, key=id_key)),
        certainty=weakest(p.certainty for p in parts),
    )


def fact_support(fact: AnyFact) -> Support:
    return Support(ids=(str(fact.id),), evidence=evidence_of(fact.evidence), certainty=fact.certainty)


class IdeaData:
    def __init__(self, store: Store, project: Project) -> None:
        self.store = store
        self.project = project
        self.persons = tuple(p for p in store.iter(EntityKind.PERSON) if isinstance(p, Person))
        self.parents: dict[str, list[ParentLink]] = preferred_parents(store)
        self.facts: dict[PersonId, list[AnyFact]] = defaultdict(list)
        for fact in store.iter(EntityKind.FACT):
            if not isinstance(fact, NameFact | EventFact | AttributeFact) or fact.negated:
                continue
            if fact.certainty is not Certainty.DISPROVED and fact.restriction not in _HIDDEN:
                self.facts[fact.person].append(fact)
        self._refs: dict[PersonId, IdeaPerson] = {}

    def person(self, id: PersonId) -> IdeaPerson:
        if id not in self._refs:
            person = self.store.get_as(Person, id)
            may_live = is_private_in(self.store, person, limits_of(self.project.config))
            name, years = display_name(self.store, id), life_years(self.store, id)
            self._refs[id] = IdeaPerson(id=id, name=name, years=years, may_live=may_live)
        return self._refs[id]

    def best(self, person: PersonId, kind: FactKind) -> AnyFact | None:
        return best_fact(self.store, [f for f in self.facts.get(person, ()) if f.kind is kind])

    def dated(self, person: PersonId, kind: FactKind) -> Dated | None:
        """The fact to show, when its day is known exactly; a worse one that is exact does not replace it."""
        fact = self.best(person, kind)
        if not isinstance(fact, EventFact) or fact.value.date is None:
            return None
        day, start = exact_day(fact.value.date), fact.value.date.start
        if day is None or start is None or start.month is None or start.day is None:
            return None
        return Dated(day=day, source_day=(start.month, start.day), support=fact_support(fact))

    def link_support(self, link: ParentLink) -> Support:
        entity = self.store.get_as(ParentChild, RelationshipId(link.id))
        return Support(ids=(link.id,), evidence=evidence_of(entity.evidence), certainty=entity.certainty)

    @cached_property
    def weddings(self) -> tuple[Wedding, ...]:
        """The marriage of every couple that holds."""
        found: list[Wedding] = []
        for couple in self.store.iter(EntityKind.COUPLE):
            if not isinstance(couple, Couple) or couple.certainty is Certainty.DISPROVED:
                continue
            if (event := marriage_of(couple)) is None:
                continue
            support = Support(
                ids=(str(couple.id),),
                evidence=evidence_of((*event.evidence, *couple.evidence)),
                certainty=weakest((couple.certainty, event.certainty)),
            )
            found.append(Wedding(couple=couple, event=event, day=exact_day(event.date), support=support))
        return tuple(found)
