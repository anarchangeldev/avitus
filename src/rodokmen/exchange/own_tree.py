"""The user's own tree in an empty project: everybody in it becomes a person at once.

A tree is otherwise only compared with the people the project has, so an empty one would stay empty. Here nothing has to
be decided: every individual is a new person, and the partners of the families are the same individuals. What the tree
says about them is then taken over the usual way (`adopt_source`), as the word of the family.
"""

from collections.abc import Iterator
from typing import Final

from pydantic import AwareDatetime, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.exchange.adopt import adopt_source
from rodokmen.exchange.foreign import as_json, foreign
from rodokmen.exchange.persona_life import is_sign_of_death, persona_may_live
from rodokmen.exchange.stored_tree import StoredTree
from rodokmen.gedcom.tree import GedIndividual, GedTree
from rodokmen.model.base import Frozen
from rodokmen.model.enums import (
    Certainty,
    DetailKind,
    FactKind,
    IdentificationState,
    LifeStatus,
    PersonaRole,
    RecordState,
    RepositoryKind,
    Sex,
)
from rodokmen.model.ids import Agent, PersonId, RecordId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona
from rodokmen.model.values import DateDetail, SexDetail
from rodokmen.project import load_project, set_root_person
from rodokmen.queries.facts import candidate_facts
from rodokmen.rules.privacy import LivingLimits, limits_of
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize
from rodokmen.write.apply import apply_finding
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding

_CLAUDE: Final = Agent("claude")
_SHOWN: Final = 10  # people of the same name in a message
_ARCHIVE: Final = "@ar"


class OwnTree(Frozen):
    """What became of the tree."""

    root: PersonId
    name: str  # of the root person
    persons: int
    facts: int
    relations: int  # parents and couples
    not_taken: tuple[str, ...]  # Czech: identifications that could not be taken over, and why


def has_people(store: Store) -> bool:
    return store.conn.execute("select 1 from person limit 1").fetchone() is not None


def check_empty(store: Store) -> None:
    if has_people(store):
        raise RodokmenError(
            "own_not_empty",
            "V rodokmenu už osoby jsou, --own zakládá osoby jen v prázdném.",
            hint="importuj strom bez --own, pak rodokmen compare zd-… navrhne, kdo je kdo",
        )


def find_owner(tree: GedTree, text: str) -> str:
    """The xref of the individual the user means: a number of the tree, or a name in any order of its words and
    without regard to case and diacritics, optionally with the year of birth."""
    number = f"@{text.strip().strip('@')}@"
    if number in tree.individuals:
        return number
    words = set(normalize(text).split())
    years = {w for w in words if w.isdecimal()}
    names = words - years
    found = [i for i in tree.individuals.values() if names and _is_called(i, names) and years <= {_birth_year(i)}]
    if len(found) == 1:
        return found[0].xref
    if not found:
        raise RodokmenError(
            "own_unknown",
            f"Ve stromu není nikdo, kdo by odpovídal „{text.strip()}“; nic se nezapsalo.",
            hint='napiš jméno a příjmení, jak je ve stromu, třeba --own "Petr Vrána 1980"',
        )
    more = f" a {len(found) - _SHOWN} dalších" if len(found) > _SHOWN else ""
    raise RodokmenError(
        "own_ambiguous",
        f"Ve stromu jich odpovídá {len(found)}: {'; '.join(map(_label, found[:_SHOWN]))}{more}. Nic se nezapsalo.",
        hint="přidej rok narození, nebo místo jména napiš číslo ze závorky",
    )


def found_people(store: Store, source: SourceId, owner: str, now: AwareDatetime) -> OwnTree:
    """Make a person of every individual of the imported tree and take over what the tree says. `owner` (an xref) is
    who the family tree is for: the root person, and the one who keeps the tree."""
    check_empty(store)
    tree = StoredTree(store, source)
    individuals = {
        r.id: p for r in tree.records if r.state is RecordState.CURRENT and (p := tree.principal(r)) is not None
    }
    owner_record = next(r.id for r in tree.records if r.locator.external_ref == owner and r.id in individuals)
    name = individuals[owner_record].names[0].original
    drafts = (
        *_person_drafts(individuals, limits_of(load_project(store.root).config)),
        *_partner_drafts(tree, individuals),
        Draft(
            kind=EntityKind.REPOSITORY,
            key=_ARCHIVE,
            data={
                "kind": RepositoryKind.PRIVATE.value,
                "name": foreign(f"Soukromý archiv – {name}"),
                "person": _key(owner_record),
            },
        ),
    )
    keeps = Update(id=source, set={"repository": _ARCHIVE})
    created = apply_finding(store, Finding(drafts=drafts, updates=(keeps,)), _CLAUDE, now).created
    root = PersonId(created[_key(owner_record)])
    set_root_person(store.root, root)
    try:
        taken = adopt_source(store, source)
    except RodokmenError as err:
        raise RodokmenError(
            err.code,
            f"{err.message} Osoby už jsou založené, chybí jen jejich údaje.",
            hint=f"{err.hint or 'oprav příčinu'}; pak rodokmen adopt --source {source} --all",
        ) from err
    births = tuple(_missing_births(store, {r: PersonId(created[_key(r)]) for r in individuals}, individuals))
    if births:
        apply_finding(store, Finding(drafts=births), _CLAUDE, now)
    return OwnTree(
        root=root,
        name=name,
        persons=len(individuals),
        facts=taken.facts_new + len(births),
        relations=taken.relations_new,
        not_taken=tuple(f"{f.identification}: {f.reason}" for f in taken.failed),
    )


def _person_drafts(individuals: dict[RecordId, Persona], limits: LivingLimits) -> Iterator[Draft]:
    for record, persona in individuals.items():
        sex = next((d.value for d in persona.details if isinstance(d, SexDetail)), Sex.U)
        data: dict[str, JsonValue] = {"sex": sex.value, "life": _life(persona, limits).value}
        yield Draft(kind=EntityKind.PERSON, key=_key(record), data=data)
        yield _identification(persona, record, "osoba založená z vlastního stromu")


def _missing_births(
    store: Store, people: dict[RecordId, PersonId], individuals: dict[RecordId, Persona]
) -> Iterator[Draft]:
    """The year of birth of the living. Nothing about them is taken over from a tree, but the user's own tree is where
    the user keeps it; the tree has no more than the year stored, and the website does not show it."""
    for record, person in people.items():
        persona = individuals[record]
        born = next(
            (d.value for d in persona.details if isinstance(d, DateDetail) and d.kind is DetailKind.BIRTH_DATE), None
        )
        if born is None or candidate_facts(store, person, FactKind.BIRTH):
            continue
        data: dict[str, JsonValue] = {
            "kind": FactKind.BIRTH.value,
            "person": str(person),
            "value": {"date": as_json(born)},
            "certainty": Certainty.FAMILY.value,
            "evidence": [{"record": str(record), "persona": str(persona.id)}],
        }
        yield Draft(kind=EntityKind.FACT, data=data)


def _partner_drafts(tree: StoredTree, individuals: dict[RecordId, Persona]) -> Iterator[Draft]:
    for family in tree.records:
        for role, persona in tree.personas(family.id).items():
            if role is PersonaRole.PRINCIPAL or family.state is not RecordState.CURRENT:
                continue
            record = tree.record_of_partner(persona)
            if record is not None and record in individuals:
                yield _identification(persona, record, "táž osoba téhož stromu")


def _identification(persona: Persona, record: RecordId, reason: str) -> Draft:
    data: dict[str, JsonValue] = {
        "persona": str(persona.id),
        "person": _key(record),
        "state": IdentificationState.ACCEPTED.value,
        "certainty": Certainty.FAMILY.value,
        "reason": reason,
    }
    return Draft(kind=EntityKind.IDENTIFICATION, data=data)


def _life(persona: Persona, limits: LivingLimits) -> LifeStatus:
    """Dead only when the tree says so; anybody else is judged by the dates, like everywhere."""
    says_dead = persona.died or any(map(is_sign_of_death, persona.details))
    return LifeStatus.DECEASED if says_dead and not persona_may_live(persona, limits) else LifeStatus.UNKNOWN


def _key(record: RecordId) -> str:
    return f"@p{record.partition('-')[2]}"


def _is_called(individual: GedIndividual, words: set[str]) -> bool:
    return any(
        words <= set(normalize(" ".join((n.original, n.surname or "", n.married or ""))).split())
        for n in individual.names
    )


def _birth_year(individual: GedIndividual) -> str | None:
    dates = (e.date for e in individual.events if e.tag == "BIRT" and not e.negated)
    return next((str(d.start.year) for d in dates if d is not None and d.start is not None), None)


def _label(individual: GedIndividual) -> str:
    name = individual.names[0].original if individual.names else "beze jména"
    year = _birth_year(individual)
    return f"{name}, * {year} ({individual.xref})" if year else f"{name} ({individual.xref})"
