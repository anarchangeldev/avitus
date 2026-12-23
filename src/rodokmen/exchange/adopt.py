"""Taking facts and relationships over from accepted personas of a foreign tree (plan 7, decisions 4 and 6).

A tree is a lead: what comes from it is `family` or `foreign_tree` and is preferred only where our genealogy says
nothing. What we have already only gets the tree as another evidence, so a repeated adoption adds nothing. A finding
is planned over the data first (`adopt_plan`) and written by one `apply_finding`.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.exchange.adopt_plan import CHANGED_MEANWHILE, AdoptPlan
from rodokmen.exchange.persona_life import persona_may_live
from rodokmen.exchange.tree_claims import claims_of, marriages_of
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Identification, Person
from rodokmen.model.enums import (
    Certainty,
    IdentificationState,
    LifeStatus,
    PersonaRelKind,
    RecordKind,
    RecordState,
    RepositoryKind,
    SourceKind,
)
from rodokmen.model.ids import Agent, IdentificationId, PersonaId, PersonId, SourceId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, Repository, Source
from rodokmen.project import load_project
from rodokmen.queries.persona_links import PersonaLinks, Side
from rodokmen.rules.integrity import id_key
from rodokmen.rules.privacy import LivingLimits, limits_of
from rodokmen.storage.store import Store
from rodokmen.write.apply import apply_finding

_BY: Final = Agent("claude")
_ATTEMPTS: Final = 5
_WOULD_MEET_ALL: Final = (
    "write_locked",
    "ids_invalid",
    CHANGED_MEANWHILE,
)  # failures that no single identification causes


class AdoptResult(Frozen):
    facts_new: int  # facts, and marriages added to a couple we have
    evidence_added: int  # to facts and relationships we have
    relations_new: int  # parents and couples
    skipped: tuple[str, ...]  # Czech: what was not taken over and why
    note: str | None = None  # written, but something after that failed


class AdoptFailure(Frozen):
    identification: IdentificationId
    reason: str


class AdoptSourceResult(Frozen):
    identifications: int  # adopted, also those that brought nothing new
    facts_new: int
    evidence_added: int
    relations_new: int
    skipped: tuple[str, ...]  # „zt-…: …“
    failed: tuple[AdoptFailure, ...]  # nothing of these was written
    note: str | None = None


def adopt(store: Store, ident: IdentificationId) -> AdoptResult:
    """Take over what the persona of an accepted identification says about the person.

    An individual (`@I`) brings names, facts and parents, a partner in a family (`@F`) the couple and its marriages.
    Of somebody who may live only names and relationships. A note of the persona stays where it is. Nothing is
    written when the finding would break the integrity."""
    part = _write(store, (ident,))
    return AdoptResult(
        facts_new=part.plan.facts_new,
        evidence_added=part.plan.evidence_added,
        relations_new=part.plan.relations_new,
        skipped=tuple(text for _, text in part.skipped),
        note=part.note,
    )


def adopt_source(store: Store, source: SourceId) -> AdoptSourceResult:
    """`adopt` for every accepted identification of the tree, in one write.

    When that fails, the halves are tried apart, down to the identifications that cannot be written: each part is
    written whole or not at all and the reason is in `failed`."""
    if store.get_as(Source, source).kind is not SourceKind.FAMILY_TREE:
        raise _not_tree(str(source))
    if broken := store.integrity():  # then every write fails
        raise RodokmenError(
            "integrity",
            f"Databáze má porušenou integritu ({len(broken)}×): {broken[0].message}",
            hint="nejdřív ji oprav: rodokmen check --integrity",
        )
    rows = store.conn.execute(  # `+`: find the record by its ID, not among all of the source
        """select i.id from identification i join persona p on p.id = i.persona join record r on r.id = p.record
           where i.state = ? and +r.source = ?""",
        (IdentificationState.ACCEPTED.value, source),
    )
    idents = tuple(IdentificationId(i) for i in sorted((str(r[0]) for r in rows), key=id_key))
    pending = [idents] if idents else []
    parts: list[_Part] = []
    failed: list[AdoptFailure] = []
    while pending:
        part = pending.pop()
        try:
            parts.append(_write(store, part))
        except RodokmenError as err:
            if err.code in _WOULD_MEET_ALL:
                raise
            if len(part) == 1:
                failed.append(AdoptFailure(identification=part[0], reason=err.message))
            else:
                middle = len(part) // 2
                pending += [part[middle:], part[:middle]]  # the first half goes first
    return AdoptSourceResult(
        identifications=len(idents) - len(failed),
        facts_new=sum(p.plan.facts_new for p in parts),
        evidence_added=sum(p.plan.evidence_added for p in parts),
        relations_new=sum(p.plan.relations_new for p in parts),
        skipped=tuple(f"{ident}: {text}" for p in parts for ident, text in p.skipped),
        failed=tuple(failed),
        note="\n".join(dict.fromkeys(p.note for p in parts if p.note is not None)) or None,
    )


@dataclass
class _Part:
    """Identifications written together."""

    plan: AdoptPlan
    skipped: list[tuple[IdentificationId, str]] = field(default_factory=list[tuple[IdentificationId, str]])
    note: str | None = None


def _write(store: Store, idents: Sequence[IdentificationId]) -> _Part:
    """Plan the identifications together and write them, all or nothing. What somebody else writes in between makes
    a new plan (also when the index had to catch up with a write that did not finish)."""
    for attempt in range(1, _ATTEMPTS + 1):
        with store.read():
            part = _Part(AdoptPlan(store))
            reader = _Reader(store, part.plan, limits_of(load_project(store.root).config))
            part.skipped = [(ident, text) for ident in idents for text in reader.take(ident)]
            finding = part.plan.finding()
        if not (finding.drafts or finding.updates):
            return part
        try:
            part.note = apply_finding(
                store, finding, _BY, clock.now(), check=part.plan.check, updates_are_news=False
            ).note
            return part
        except RodokmenError as err:
            if err.code != CHANGED_MEANWHILE or attempt == _ATTEMPTS:
                raise
    raise AssertionError("the last attempt returns or raises")


def _not_tree(what: str) -> RodokmenError:
    return RodokmenError(
        "adopt_not_tree",
        f"{what} není z rodinného stromu, převzít jde jen údaje stromu.",
        hint="fakta z ostatních pramenů zapisuje rodokmen write",
    )


class _Reader:
    """Puts what the personas say into the plan."""

    def __init__(self, store: Store, plan: AdoptPlan, limits: LivingLimits) -> None:
        self._store = store
        self._plan = plan
        self._limits = limits
        self._links = PersonaLinks(store)
        self._certainties: dict[SourceId, Certainty] = {}

    def take(self, ident: IdentificationId) -> list[str]:
        """Plan one identification; returns what is left out and why."""
        i = self._store.get_as(Identification, ident)
        persona, record = self._links.persona(i.persona), self._links.record(i.persona)
        certainty = self._certainty(record.source)
        if certainty is None:
            raise _not_tree(f"persona {i.persona} ztotožnění {ident}")
        if i.state is not IdentificationState.ACCEPTED:
            raise RodokmenError(
                "adopt_not_accepted",
                f"{ident} není přijaté ztotožnění.",
                hint=f"rozhodni nejdřív, jestli sedí: rodokmen identify {ident} --accept",
            )
        if record.state is not RecordState.CURRENT:
            raise RodokmenError(
                "adopt_removed", f"zápis {record.id} už ve stromu není", hint="z odstraněného zápisu se nic nepřebírá"
            )
        if record.kind is RecordKind.FAMILY_TREE_FAMILY:
            return self._family(persona, i.person, certainty)
        return self._individual(persona, i.person, certainty)

    def _certainty(self, source: SourceId) -> Certainty | None:
        """Of what the source says: a tree kept by a member of the family (decision 4) is `family`. None = no tree."""
        if source not in self._certainties:
            tree = self._store.get_as(Source, source)
            if tree.kind is not SourceKind.FAMILY_TREE:
                return None
            holder = self._store.get_as(Repository, tree.repository) if tree.repository is not None else None
            by_family = holder is not None and holder.kind is RepositoryKind.PRIVATE and holder.person is not None
            self._certainties[source] = Certainty.FAMILY if by_family else Certainty.FOREIGN_TREE
        return self._certainties[source]

    def _individual(self, persona: Persona, person: PersonId, certainty: Certainty) -> list[str]:
        living = self._is_living(person) or persona_may_live(persona, self._limits)
        found = claims_of(persona, names_only=living)
        ref = EvidenceRef(record=persona.record, persona=persona.id)
        skipped = list(found.skipped)
        for claim in found.claims:
            skipped += self._plan.fact(person, claim, certainty, ref)
        for relation in persona.relations:
            if relation.kind is not PersonaRelKind.CHILD_OF:
                continue
            who = self._relative(relation.to, person, "rodič")
            if isinstance(who, PersonId):
                self._plan.parent(who, person, relation.pedigree, certainty, ref)
            else:
                skipped.append(who)
        return skipped

    def _family(self, persona: Persona, person: PersonId, certainty: Certainty) -> list[str]:
        partners = sorted(p for side, p in self._links.relatives(persona.id) if side is Side.PARTNER)
        if not partners:
            has_marriage = bool(marriages_of(persona))
            return ["rodina nemá ve stromu druhého partnera, sňatek zůstává u persony"] if has_marriage else []
        skipped: list[str] = []
        for partner in partners:
            who = self._relative(partner, person, "partner")
            if not isinstance(who, PersonId):
                skipped.append(who)
                continue
            # the relation and the marriages are at one of the two, whichever is being adopted
            holder = persona if persona.relations else self._links.persona(partner)
            events = marriages_of(holder)
            if events and (self._is_living(person) or self._is_living(who)):
                skipped.append("jeden z partnerů žije: sňatek zůstává u persony")
                events = ()
            ref = EvidenceRef(record=persona.record, persona=holder.id)
            skipped += self._plan.couple(person, who, events, certainty, ref)
        return skipped

    def _relative(self, id: PersonaId, person: PersonId, label: str) -> PersonId | str:
        """The person the related persona is accepted as, or why the relation is left out."""
        name = f"{label} {id} {self._links.persona(id).names[0].original}"
        if self._links.record(id).state is not RecordState.CURRENT:
            return f"{name} už ve stromu není"
        found = self._links.accepted(id)
        if found is None:
            return f"{name} nemá přijaté ztotožnění"
        return f"{name} je přijatý jako táž osoba {person}" if found == person else found

    def _is_living(self, person: PersonId) -> bool:
        return self._store.get_as(Person, person).life is LifeStatus.LIVING
