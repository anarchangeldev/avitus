"""Who the people of an imported family tree are in our genealogy: proposed identifications (plan 7, decision 5).

Only proposes. A relative counts in the score once accepted, so after some proposals are accepted another run
proposes more."""

from collections.abc import Iterator
from typing import Final

from rodokmen import clock
from rodokmen.defaults import DEFAULT_MARGIN
from rodokmen.errors import RodokmenError
from rodokmen.matching import PROPOSE_MIN, CandidateScore, ScoringCache, score_candidates
from rodokmen.model.base import Frozen
from rodokmen.model.enums import IdentificationState, PersonaRole, RecordKind, RecordState, SourceKind
from rodokmen.model.ids import Agent, IdentificationId, PersonaId, PersonId, SourceId, id_sort_key
from rodokmen.model.sources import Source
from rodokmen.queries.persona_links import PersonaLinks
from rodokmen.rules.integrity import id_key
from rodokmen.storage.store import Store
from rodokmen.write.conclusions import propose_pairs

_SHOWN: Final = 3  # candidates of an ambiguous persona
_BY: Final = Agent("claude")


type _Pair = tuple[PersonaId, PersonId, str]  # with the reason


class AmbiguousMatch(Frozen):
    persona: PersonaId
    candidates: tuple[CandidateScore, ...]  # two or three, the best first


class ClashingPersona(Frozen):
    persona: PersonaId
    state: IdentificationState


class Clash(Frozen):
    """Several people of the tree for one person: a duplicate in the tree, or at most one of them is right."""

    person: PersonId
    personas: tuple[ClashingPersona, ...]


class GivenDiffers(Frozen):
    """The persona has no other good candidate than somebody of a different given name (a sibling, mostly)."""

    persona: PersonaId
    person: PersonId  # the best one


class CompareResult(Frozen):
    proposed: tuple[IdentificationId, ...]
    ambiguous: tuple[AmbiguousMatch, ...]
    unmatched: int  # people of the tree without a candidate that is good enough
    given_differs: tuple[GivenDiffers, ...] = ()
    clashes: tuple[Clash, ...] = ()  # also from earlier runs, until all of a group are accepted or rejected


def compare_source(store: Store, source: SourceId, *, margin: int = DEFAULT_MARGIN) -> CompareResult:
    """Propose a person for every individual the tree still has who is neither accepted nor proposed yet.

    Proposed is the best candidate with at least `PROPOSE_MIN` points when the second one has at least `margin` less;
    otherwise the persona is `ambiguous`. A person known under a different given name is no candidate, however many
    relatives they share. When others of the tree have the same person, the reason names them. A partner in the
    record of a family is proposed as the person its individual is accepted as. A rejected pair is never proposed
    again."""
    if store.get_as(Source, source).kind is not SourceKind.FAMILY_TREE:
        raise RodokmenError(
            "compare_not_tree", f"{source} není rodinný strom.", hint="rodokmen compare zd-… importovaného stromu"
        )
    pairs: list[_Pair] = []
    ambiguous: list[AmbiguousMatch] = []
    given_differs: list[GivenDiffers] = []
    unmatched = 0
    with store.read():
        cache = ScoringCache()
        links = cache.refresh(store)
        for persona in _undecided(store, source, links, RecordKind.FAMILY_TREE_PERSON):
            scored = score_candidates(store, persona, cache)
            found = [c for c in scored if not c.given_differs]
            if not found or found[0].score < PROPOSE_MIN:
                if scored and scored[0].score >= PROPOSE_MIN:
                    given_differs.append(GivenDiffers(persona=persona, person=scored[0].person))
                else:
                    unmatched += 1
                continue
            rivals = [c for c in found if c.score > found[0].score - margin]
            if len(rivals) > 1:
                ambiguous.append(AmbiguousMatch(persona=persona, candidates=tuple(rivals[:_SHOWN])))
            else:
                pairs.append((persona, found[0].person, f"compare: {', '.join(found[0].reasons)}"))
        clashes = _clashes(store, source, links, pairs)
        pairs = _named_in_reasons(clashes, pairs)
        for persona in _undecided(store, source, links, RecordKind.FAMILY_TREE_FAMILY):
            individual = links.individual(persona)
            person = links.accepted(individual) if individual is not None else None
            if person is not None:
                reason = f"compare: v rodině stromu je to táž osoba jako přijatá {individual}"
                pairs.append((persona, person, reason))  # `propose_pairs` leaves out a rejected pair
    proposed = propose_pairs(store, pairs, _BY, clock.now())
    return CompareResult(
        proposed=proposed,
        ambiguous=tuple(ambiguous),
        unmatched=unmatched,
        given_differs=tuple(given_differs),
        clashes=clashes,
    )


def _clashes(store: Store, source: SourceId, links: PersonaLinks, new: list[_Pair]) -> tuple[Clash, ...]:
    """Persons with more individuals of the tree, at least one of them undecided; `new` are about to be proposed."""
    rows = store.conn.execute(  # `+`: as in `_undecided`
        """select i.person, i.persona, i.state from identification i cross join persona p on p.id = i.persona
           cross join record r on r.id = p.record where +r.source = ? and r.kind = ? and i.state != ?""",
        (source, RecordKind.FAMILY_TREE_PERSON.value, IdentificationState.REJECTED.value),
    )
    groups: dict[PersonId, dict[PersonaId, IdentificationState]] = {}
    for person, id, state in rows.fetchall():
        if links.record(persona := PersonaId(str(id))).state is RecordState.CURRENT:
            groups.setdefault(PersonId(str(person)), {})[persona] = IdentificationState(state)
    for persona, person, _ in new:
        groups.setdefault(person, {})[persona] = IdentificationState.PROPOSED
    return tuple(
        Clash(
            person=person,
            personas=tuple(ClashingPersona(persona=p, state=group[p]) for p in sorted(group, key=id_sort_key)),
        )
        for person, group in sorted(groups.items(), key=lambda g: id_sort_key(g[0]))
        if len(group) > 1 and IdentificationState.PROPOSED in group.values()
    )


def _named_in_reasons(clashes: tuple[Clash, ...], pairs: list[_Pair]) -> list[_Pair]:
    """The pairs whose person others have too say so in the reason."""
    groups = {c.person: c.personas for c in clashes}
    out: list[_Pair] = []
    for persona, person, reason in pairs:
        others = [
            f"{o.persona} (přijaté)" if o.state is IdentificationState.ACCEPTED else str(o.persona)
            for o in groups.get(person, ())
            if o.persona != persona
        ]
        out.append((persona, person, f"{reason}; pozor, tutéž osobu má i {', '.join(others)}" if others else reason))
    return out


def _undecided(store: Store, source: SourceId, links: PersonaLinks, kind: RecordKind) -> Iterator[PersonaId]:
    """Personas of the people on current records of `kind`, without an accepted or proposed identification."""
    rows = store.conn.execute(  # `+`: find the record by its ID, not among all of the source for every persona
        """select p.id from persona p cross join record r on r.id = p.record
           where +r.source = ? and r.kind = ?
             and not exists (select 1 from identification i where i.persona = p.id and i.state != ?)""",
        (source, kind.value, IdentificationState.REJECTED.value),
    )
    for id in sorted((str(r[0]) for r in rows), key=id_key):
        persona = links.persona(PersonaId(id))
        is_person = kind is RecordKind.FAMILY_TREE_FAMILY or persona.role is PersonaRole.PRINCIPAL
        if is_person and links.record(persona.id).state is RecordState.CURRENT:
            yield persona.id
