"""Facts with a private or confidential restriction (`Fact.restriction`): which facts an export leaves out because of
them, and what else would tell what they say.

Left out is the fact itself and with it:

- another fact of the kind that says the same, and one whose date was counted from it; also from one left out so;
- a baptism beside a withheld birth and a burial beside a withheld death: a few days apart, they are the date;
- the content of the records these facts stand on (with their pictures), and the records at the people in them;
- in the same way the other records of a withheld birth or death the person was found in (`Restricted.beside`);
- ages at a person's events when the birth is withheld;
- at a child with a withheld birth, adoption or legitimation the kinds of the parents and the order by age;
- names in captions (see `NameFinder`), and the shown name of the person unless an open fact says it.

A text that tells it in its own words nobody finds. A `locked` fact is not withheld.
"""

from collections.abc import Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from typing import Final

from rodokmen.exchange.export.withheld import full_names
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import NameFact, Person
from rodokmen.model.enums import Certainty, FactKind, PersonaRole, RecordKind
from rodokmen.model.ids import FactId, PersonId, RecordId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, Record
from rodokmen.queries.facts import AnyFact, value_key
from rodokmen.rules.privacy import BIRTHS, DEATHS, is_withheld
from rodokmen.text_norm import normalize

_TOLD_BY: Final[Mapping[FactKind, FactKind]] = {
    FactKind.BAPTISM: FactKind.BIRTH,
    FactKind.BURIAL: FactKind.DEATH,
}
_DEAD_IN: Final[Mapping[RecordKind, tuple[PersonaRole, ...]]] = {  # who is the dead one there, besides `deceased`
    RecordKind.DEATH: (PersonaRole.PRINCIPAL,),
    RecordKind.CASUALTY_LIST: (PersonaRole.PRINCIPAL, PersonaRole.SOLDIER),
}
_OF_THE_DEAD: Final = (RecordKind.OBITUARY, RecordKind.GRAVESTONE)
_BORN_IN: Final[Mapping[RecordKind, tuple[PersonaRole, ...]]] = {  # a register of births is one of baptisms too
    RecordKind.BIRTH: (PersonaRole.CHILD, PersonaRole.PRINCIPAL),
    RecordKind.INDEX: (PersonaRole.CHILD,),
}
_OF_A_CHILD: Final = (FactKind.BIRTH, FactKind.ADOPTION, FactKind.LEGITIMATION)


@dataclass(frozen=True)
class Restricted:
    facts: Set[FactId] = frozenset()
    own: Set[FactId] = frozenset()  # those of `facts` with a restriction of their own
    of_person: Mapping[PersonId, Set[FactId]] = field(default_factory=dict[PersonId, Set[FactId]])  # not disproved
    records: Set[RecordId] = frozenset()  # what `facts` stand on, and `beside`
    # other records of the withheld birth or death of a person
    beside: Mapping[PersonId, Set[RecordId]] = field(default_factory=dict[PersonId, Set[RecordId]])
    ageless: Set[PersonId] = frozenset()
    guarded: Set[PersonId] = frozenset()  # children whose family links say no more than those of a private person
    names: Sequence[str] = ()  # which no open fact says
    renamed: Mapping[PersonId, Person] = field(default_factory=dict[PersonId, Person])  # without the shown name


def restricted_facts(
    people: Mapping[PersonId, Person],
    facts: Mapping[PersonId, Sequence[AnyFact]],
    found_in: Mapping[PersonId, Sequence[tuple[Persona, Record]]],
) -> Restricted:
    """`found_in`: the personas a person was, or may have been, found as."""
    own = {f.id for theirs in facts.values() for f in theirs if is_withheld(f)}
    if not own:
        return Restricted()
    out = _with_telling(facts, own)
    beside: dict[PersonId, Set[RecordId]] = {}
    of_person: dict[PersonId, Set[FactId]] = {}
    ageless: set[PersonId] = set()
    guarded: set[PersonId] = set()
    names: list[str] = []
    renamed: dict[PersonId, Person] = {}
    for who, theirs in facts.items():
        withheld = [f for f in theirs if f.id in own]
        found = [f for f in theirs if f.id in out]
        if found:
            of_person[who] = {f.id for f in found if f.certainty is not Certainty.DISPROVED}
        kinds = {f.kind for f in withheld if not f.negated}
        if FactKind.BIRTH in kinds:
            ageless.add(who)
        if not kinds.isdisjoint(_OF_A_CHILD):
            guarded.add(who)
        born, died = not kinds.isdisjoint(BIRTHS), not kinds.isdisjoint(DEATHS)
        if telling := {
            record.id
            for persona, record in found_in.get(who, ())
            if (born and _is_of_birth(persona, record)) or (died and is_of_death(persona, record))
        }:
            beside[who] = telling
        if FactKind.NAME in kinds and who in people:
            bare = evolve(people[who], display_name=None)
            shown = _spelled(bare, [f for f in theirs if f.id not in out])
            names += [name for key, name in _spelled(bare, theirs).items() if key not in shown]
            if normalize(people[who].display_name or "") not in shown:
                renamed[who] = bare
    records = {e.record for f in out.values() for e in f.evidence if isinstance(e, EvidenceRef)}
    return Restricted(
        facts=out.keys(),
        own=own,
        of_person=of_person,
        records=records.union(*beside.values()),
        beside={who: more for who, ids in beside.items() if (more := ids - records)},
        ageless=ageless,
        guarded=guarded,
        names=names,
        renamed=renamed,
    )


def is_of_death(persona: Persona, record: Record) -> bool:
    """Whether the record is about the death or the burial of this persona."""
    died = persona.role is PersonaRole.DECEASED or persona.role in _DEAD_IN.get(record.kind, ())
    return died or record.kind in _OF_THE_DEAD


def _is_of_birth(persona: Persona, record: Record) -> bool:
    """Or tells it by the way, as a grave does."""
    return persona.role in _BORN_IN.get(record.kind, ()) or record.kind in _OF_THE_DEAD


def _with_telling(facts: Mapping[PersonId, Sequence[AnyFact]], own: Set[FactId]) -> dict[FactId, AnyFact]:
    """The withheld facts and everything that tells them; what tells one of those is found in the next round."""
    out = {f.id: f for theirs in facts.values() for f in theirs if f.id in own}
    grew = True
    while grew:
        grew = False
        for theirs in facts.values():
            hidden = [f for f in theirs if f.id in out]
            more = {f.id: f for f in theirs if f.id not in out and _tells(f, hidden, out.keys())}
            out.update(more)
            grew = grew or bool(more)
    return out


def _tells(fact: AnyFact, withheld: Iterable[AnyFact], hidden: Set[FactId]) -> bool:
    """Whether `fact` says what one of the `withheld` facts of the same person does, or its date was counted from any
    of the `hidden` ones."""
    date = None if isinstance(fact, NameFact) else fact.value.date
    if date is not None and date.derived_from in hidden:
        return True
    return any(
        (fact.kind is f.kind and value_key(fact) == value_key(f)) or _TOLD_BY.get(fact.kind) is f.kind
        for f in withheld
        if not f.negated
    )


def _spelled(person: Person, facts: Iterable[AnyFact]) -> dict[str, str]:
    return {normalize(name): name for name in full_names([person], {person.id: facts})}
