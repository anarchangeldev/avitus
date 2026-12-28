"""Conclusions the researcher decides: who a persona is (`identify`) and which fact or parent is shown (`prefer`).

Every operation reads and writes inside one transaction, under the write lock: two sessions cannot create two
identifications of one pair or mark two entities of one group as preferred."""

from collections.abc import Sequence
from pathlib import Path

from pydantic import AwareDatetime

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.matching import PROPOSE_MIN, Candidate, persona_candidates
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import AttributeFact, EventFact, Identification, NameFact, ParentChild
from rodokmen.model.enums import Cardinality, Certainty, IdentificationState, ParentKind, Sex, cardinality
from rodokmen.model.ids import (
    Agent,
    EntityId,
    FactId,
    IdentificationId,
    PersonaId,
    PersonId,
    RelationshipId,
    SearchId,
    id_sort_key,
)
from rodokmen.model.values import Attribution
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import PersonRef, person_ref
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.checks import Preferable, why_not_preferable
from rodokmen.write.edit import decide_hint
from rodokmen.write.noted import noted_transaction
from rodokmen.write.problems import note_unfinished, valid_draft
from rodokmen.write.search import running_search

_DECIDED = (IdentificationState.ACCEPTED, IdentificationState.REJECTED)
# which of more identifications of one pair (older data) is the one to change
_STATE_ORDER = (IdentificationState.ACCEPTED, IdentificationState.PROPOSED, IdentificationState.REJECTED)


class KnownIdentification(Frozen):
    id: IdentificationId
    person: PersonRef
    state: IdentificationState


class Proposal(Frozen):
    candidates: tuple[Candidate, ...]
    identifications: tuple[KnownIdentification, ...] = ()  # those the persona had before
    proposed: tuple[IdentificationId, ...] = ()
    already_accepted: PersonId | None = None  # then nothing is proposed


class Decision(Frozen):
    # as the transaction wrote it: after an unfinished write the file may still hold the old one
    identification: Identification
    replaced: Identification | None = None  # the record as it was, when its decision was turned around

    @property
    def id(self) -> IdentificationId:
        return self.identification.id


_IDENTIFIED = "Ztotožnění je zapsané, znovu to neposílej."


def identify(
    store: Store,
    persona: PersonaId,
    person: PersonId,
    state: IdentificationState,
    certainty: Certainty,
    reason: str | None,
    by: Agent,
    now: AwareDatetime,
) -> IdentificationId:
    """Say whether `persona` is `person`: change the identification of the pair, or create one (it needs a
    reason). Without a `reason` an existing one keeps its own; a repeat of what it says writes nothing. Turning a
    decision (accepted, rejected) around needs a new reason, and so does reopening a rejected one as a proposal; an
    accepted one is never turned back into a proposal: facts stand on it."""
    return identify_pair(store, persona, person, state, certainty, reason, by, now).id


def identify_pair(
    store: Store,
    persona: PersonaId,
    person: PersonId,
    state: IdentificationState | None,
    certainty: Certainty | None,
    reason: str | None,
    by: Agent,
    now: AwareDatetime,
    notes: list[str] | None = None,
) -> Decision:
    """`identify` for a caller that may not say everything. A certainty of None keeps the one of the pair
    (`probable` for a new pair). A state of None means accept, but not over a rejection: that has to be said.
    With `notes`, an unfinished write is a note there, not an error."""
    reason = _given_text(reason)
    with noted_transaction(store, _IDENTIFIED, notes) as tx:
        _check_exists(store, persona)
        _check_exists(store, person)
        found = _of_pair(store, persona, person)
        if found is not None:
            if state is None:
                _check_not_rejected(tx, found, persona, person)
            replaced = _change(store, tx, found, state or IdentificationState.ACCEPTED, certainty, reason, now)
            decision = _decision(tx, found, replaced)
        else:
            state = state or IdentificationState.ACCEPTED
            if state is IdentificationState.ACCEPTED:
                _check_free(store, persona, None)
            if reason is None:
                raise RodokmenError("missing_reason", "Nové ztotožnění potřebuje důvod.", hint='přidej --reason "…"')
            search = _running_search(tx, store.root)
            created = _create(tx, persona, person, state, certainty or Certainty.PROBABLE, reason, search, by, now)
            decision = _decision(tx, created)
    return decision


def set_identification_state(
    store: Store,
    id: IdentificationId,
    state: IdentificationState,
    reason: str | None,
    by: Agent,
    now: AwareDatetime,
) -> IdentificationId:
    """Accept or reject an existing identification; its certainty stays, and its reason without a new one (turning
    a decision around needs one). A repeat of what it says writes nothing.

    `by` changes nothing: the identification keeps its author, a change only leaves its time."""
    return change_identification(store, id, state, reason, now).id


def change_identification(
    store: Store,
    id: IdentificationId,
    state: IdentificationState,
    reason: str | None,
    now: AwareDatetime,
    notes: list[str] | None = None,
) -> Decision:
    """`set_identification_state` for a caller that shows what a turned decision replaced."""
    with noted_transaction(store, _IDENTIFIED, notes) as tx:
        _check_exists(store, id)
        replaced = _change(store, tx, id, state, None, _given_text(reason), now)
        decision = _decision(tx, id, replaced)
    return decision


def check_new_identifications(store: Store, new: Sequence[Identification]) -> None:
    """The rules of `identify` for the identifications a finding creates: one per pair, a decision with a reason.

    Call inside the transaction that puts them: the index does not know them yet and the write lock keeps the answer
    true."""
    pairs: set[tuple[PersonaId, PersonId]] = set()
    for i in new:
        if (found := _of_pair(store, i.persona, i.person)) is not None:
            state = store.get_as(Identification, found).state
            raise RodokmenError(
                "already_identified",
                f"{i.persona} a {i.person} už mají ztotožnění {found} ({label(state)}).",
                hint=f"změní ho {decide_hint(found)}; koncept vynech a pošli celý nález znovu, nic se nezapsalo",
            )
        if (i.persona, i.person) in pairs:
            raise RodokmenError(
                "already_identified",
                f"{i.persona} a {i.person} jsou v nálezu ztotožnění dvakrát.",
                hint="nech jen jeden koncept a pošli celý nález znovu; nic se nezapsalo",
            )
        pairs.add((i.persona, i.person))
        if i.state in _DECIDED and _given_text(i.reason) is None:
            raise RodokmenError(
                "missing_reason",
                f"Ztotožnění {i.persona} a {i.person} ({label(i.state)}) potřebuje důvod.",
                hint="doplň reason a pošli celý nález znovu; nic se nezapsalo",
            )


def review_candidates(store: Store, persona: PersonaId) -> Proposal:
    """The candidates of `persona` (K3) and what has been said about it already; writes nothing."""
    rows = store.conn.execute("select id, person, state from identification where persona = ?", (persona,))
    known = sorted(
        ((IdentificationId(str(id)), PersonId(str(who)), IdentificationState(state)) for id, who, state in rows),
        key=lambda k: (_STATE_ORDER.index(k[2]), id_sort_key(k[0])),
    )
    return Proposal(
        candidates=persona_candidates(store, persona),
        identifications=tuple(
            KnownIdentification(id=id, person=person_ref(store, who), state=state) for id, who, state in known
        ),
        already_accepted=next((who for _, who, state in known if state is IdentificationState.ACCEPTED), None),
    )


def propose_candidates(
    store: Store, persona: PersonaId, by: Agent, now: AwareDatetime, notes: list[str] | None = None
) -> Proposal:
    """The candidates of `persona` (K3) and the proposals written for those with `PROPOSE_MIN` points or more
    that have no identification with it yet, all in one transaction. A persona that is already accepted for
    somebody gets no proposals."""
    with note_unfinished("Návrhy jsou zapsané, znovu to neposílej.", notes), store.transaction() as tx:
        found = review_candidates(store, persona)
        if found.already_accepted is not None:
            return found
        search = _running_search(tx, store.root)
        proposed = tuple(
            _create(
                tx,
                persona,
                c.person.id,
                IdentificationState.PROPOSED,
                Certainty.PROBABLE,
                f"kandidát: {', '.join(c.reasons)}",
                search,
                by,
                now,
            )
            for c in found.candidates
            if c.score >= PROPOSE_MIN and _of_pair(store, persona, c.person.id) is None
        )
    return Proposal(candidates=found.candidates, identifications=found.identifications, proposed=proposed)


def propose_pairs(
    store: Store, pairs: Sequence[tuple[PersonaId, PersonId, str]], by: Agent, now: AwareDatetime
) -> tuple[IdentificationId, ...]:
    """Propose every (persona, person, reason) in one transaction. Left out is a persona that has been accepted or
    proposed for somebody meanwhile, and a pair that has an identification already."""
    if not pairs:
        return ()
    proposed, probable = IdentificationState.PROPOSED, Certainty.PROBABLE
    with store.transaction() as tx:
        search = _running_search(tx, store.root)
        return tuple(
            _create(tx, persona, person, proposed, probable, reason, search, by, now)
            for persona, person, reason in pairs
            if _of_pair(store, persona, person) is None and not _is_taken(store, persona)
        )


def prefer(
    store: Store, id: FactId | RelationshipId, by: Agent, now: AwareDatetime, notes: list[str] | None = None
) -> tuple[EntityId, ...]:
    """Mark the fact or parent as preferred and take the mark from the others of its group: facts of one person
    and kind (names: and name kind) with a single value, or biological parents of one child and sex. Returns the
    changed IDs in order.

    `by` changes nothing: an entity keeps its author, a change only leaves its time."""
    with note_unfinished("Preference je zapsaná, znovu to neposílej.", notes), store.transaction() as tx:
        chosen = tx.get(id)
        if not isinstance(chosen, NameFact | EventFact | AttributeFact | ParentChild):
            raise RodokmenError(
                "wrong_kind", f"{id} není fakt ani vztah rodič–dítě.", hint="rodokmen prefer tv-… nebo vz-… rodiče"
            )
        _check_preferable(chosen)
        rivals = _rival_parents(store, chosen) if isinstance(chosen, ParentChild) else _rival_facts(store, chosen)
        changed = [] if chosen.preferred else [(chosen, True)]
        for rival in rivals:
            other = tx.get(rival)
            assert isinstance(other, NameFact | EventFact | AttributeFact | ParentChild)
            changed.append((other, False))
        for entity, preferred in changed:
            tx.put(evolve(entity, preferred=preferred, attribution=evolve(entity.attribution, changed=now)))
        ids = tuple(sorted((e.id for e, _ in changed), key=id_sort_key))
    return ids


def _check_preferable(e: Preferable) -> None:
    why = why_not_preferable(e)
    if why is None:
        return
    raise RodokmenError(
        "not_preferable",
        f"{e.id} je {why}, nemůže být preferovaný.",
        hint=f"vyber jiný, nebo ho nejdřív oprav: rodokmen edit {e.id}",
    )


def _rival_facts(store: Store, fact: NameFact | EventFact | AttributeFact) -> list[FactId]:
    name_kind = fact.value.name.kind if isinstance(fact, NameFact) else None
    if cardinality(fact.kind, name_kind) is not Cardinality.SINGLE:
        return []
    rows = store.conn.execute(
        "select id from fact where person = ? and kind = ? and name_kind is ? and preferred = 1 and id != ?",
        (fact.person, fact.kind.value, name_kind.value if name_kind else None, fact.id),
    )
    return [FactId(str(r[0])) for r in rows]


def _rival_parents(store: Store, link: ParentChild) -> list[RelationshipId]:
    """Only biological parents of a known sex form a group (as in the integrity rule)."""
    if link.kind is not ParentKind.BIOLOGICAL:
        return []
    rows = store.conn.execute(
        """select pc.id from parent_child pc join person p on p.id = pc.parent
           where pc.child = ? and pc.kind = ? and pc.preferred = 1 and pc.id != ?
             and p.sex != ? and p.sex = (select sex from person where id = ?)""",
        (link.child, link.kind.value, link.id, Sex.U.value, link.parent),
    )
    return [RelationshipId(str(r[0])) for r in rows]


def _of_pair(store: Store, persona: PersonaId, person: PersonId) -> IdentificationId | None:
    rows = store.conn.execute(
        "select id, state from identification where persona = ? and person = ?", (persona, person)
    )
    found = [(IdentificationId(str(id)), IdentificationState(state)) for id, state in rows]
    if not found:
        return None
    return min(found, key=lambda f: (_STATE_ORDER.index(f[1]), id_sort_key(f[0])))[0]


def _check_exists(store: Store, id: EntityId) -> None:
    """`not_found` that says where to look: `person find`, or the ID a merged one lives under now."""
    found = resolve_id(store, str(id))
    if found.redirected_from is not None:
        raise RodokmenError("not_found", f"{id} je sloučené do {found.id}.", hint=f"použij {found.id}")


def _accepted(
    store: Store, persona: PersonaId, but: IdentificationId | None
) -> tuple[IdentificationId, PersonId] | None:
    """An accepted identification of the persona other than `but`."""
    row = store.conn.execute(
        "select id, person from identification where persona = ? and id is not ? and state = ?",
        (persona, but, IdentificationState.ACCEPTED.value),
    ).fetchone()
    return None if row is None else (IdentificationId(str(row[0])), PersonId(str(row[1])))


def _is_taken(store: Store, persona: PersonaId) -> bool:
    row = store.conn.execute(
        "select 1 from identification where persona = ? and state != ?", (persona, IdentificationState.REJECTED.value)
    ).fetchone()
    return row is not None


def _check_free(store: Store, persona: PersonaId, id: IdentificationId | None) -> None:
    """K13: a persona is accepted once; `id` is the identification being accepted."""
    accepted = _accepted(store, persona, id)
    if accepted is not None:
        other, person = accepted
        raise RodokmenError(
            "integrity",
            f"Persona {persona} už je přijatě ztotožněná s {person} (K13).",
            hint=f"nejdřív zamítni {other}: rodokmen identify {other} --reject (fakty a vztahy, které na personě"
            " stojí, předtím uprav, jinak zamítnutí neprojde)",
        )


def _running_search(tx: Transaction, root: Path) -> SearchId | None:
    search = running_search(tx, root)
    return None if search is None else search.id


def _decision(tx: Transaction, id: IdentificationId, replaced: Identification | None = None) -> Decision:
    """Call inside the transaction, after the change."""
    current = tx.get(id)
    assert isinstance(current, Identification)
    return Decision(identification=current, replaced=replaced)


def _create(
    tx: Transaction,
    persona: PersonaId,
    person: PersonId,
    state: IdentificationState,
    certainty: Certainty,
    reason: str,
    search: SearchId | None,
    by: Agent,
    now: AwareDatetime,
) -> IdentificationId:
    with valid_draft({"reason": reason}):
        created = Identification(
            id=tx.new_id(IdentificationId),
            persona=persona,
            person=person,
            state=state,
            certainty=certainty,
            reason=reason,
            search=search,
            attribution=Attribution(by=by, at=now),
        )
    tx.put(created)
    return created.id


def _change(
    store: Store,
    tx: Transaction,
    id: IdentificationId,
    state: IdentificationState,
    certainty: Certainty | None,
    reason: str | None,
    now: AwareDatetime,
) -> Identification | None:
    """None = the value stays. Nothing is written when state, certainty and reason stay; the running search is
    noted when there was none or the state changes. Returns the record as it was when its decision was turned
    around."""
    current = tx.get(id)
    assert isinstance(current, Identification)
    if state is IdentificationState.PROPOSED and current.state is IdentificationState.ACCEPTED:
        raise RodokmenError(
            "already_decided",
            f"{id} je už {label(current.state)}, na návrh se nevrací.",
            hint=f"rodokmen identify {id} --accept|--reject",
        )
    flip = state is not current.state and current.state in _DECIDED
    if flip and (reason is None or reason == _given_text(current.reason)):  # the old one argues for the opposite
        raise RodokmenError(
            "missing_reason",
            f"{id} je {label(current.state)}: {_quoted_reason(current)}. Obrácení potřebuje nový důvod.",
            hint='přidej --reason "…"',
        )
    changes: dict[str, object] = {}
    if state is not current.state:
        changes["state"] = state
    if certainty is not None and certainty is not current.certainty:
        changes["certainty"] = certainty
    if reason is not None and reason != _given_text(current.reason):
        changes["reason"] = reason
    if not changes:
        return None
    if flip:  # they argued for the opposite; a new one comes with `edit`
        changes |= {"reasoning": None, "evidence_kind": None}
    if state is IdentificationState.ACCEPTED:
        _check_free(store, current.persona, id)
    search = _running_search(tx, store.root)
    if search is not None and (current.search is None or "state" in changes):
        changes["search"] = search
    basis = None if flip else current.attribution.reasoning
    changes["attribution"] = evolve(current.attribution, changed=now, reasoning=basis)
    with valid_draft(current.model_dump() | changes):
        tx.put(evolve(current, **changes))
    return current if flip else None


def _check_not_rejected(tx: Transaction, id: IdentificationId, persona: PersonaId, person: PersonId) -> None:
    current = tx.get(id)
    assert isinstance(current, Identification)
    if current.state is IdentificationState.REJECTED:
        raise RodokmenError(
            "already_decided",
            f"{id} je už zamítnuté: {_quoted_reason(current)}.",
            hint=f'rodokmen identify {persona} {person} --accept --reason "…"',
        )


def _quoted_reason(current: Identification) -> str:
    return f"„{current.reason}“" if current.reason else f"viz zdůvodnění {current.reasoning}"


def _given_text(text: str | None) -> str | None:
    """A blank text is no text."""
    return (text or "").strip() or None
