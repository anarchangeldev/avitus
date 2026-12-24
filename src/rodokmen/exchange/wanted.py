"""The records and personas a tree should have in the project, whatever is there already.

An individual is a record `family_tree_person` with
the persona `principal`, a family is a record `family_tree_family` with the personas `husband` and `wife`. Parents are
`child_of` relations between the principals.
"""

from rodokmen.exchange.persona_names import UnregisteredName
from rodokmen.exchange.persona_values import Partners, TreeCouple, TreePerson, person_values, relations
from rodokmen.gedcom.tree import GedMedia, GedTree
from rodokmen.model.base import Frozen
from rodokmen.model.enums import ParentKind, PersonaRelKind, PersonaRole, RecordKind
from rodokmen.model.values import PersonaDetail
from rodokmen.rules.privacy import LivingLimits

type PersonaKey = tuple[str, PersonaRole]  # xref of the record, role


class WantedRelation(Frozen):
    to: PersonaKey
    kind: PersonaRelKind
    pedigree: ParentKind | None = None


class WantedPersona(Frozen):
    role: PersonaRole
    person: str  # xref of the individual
    names: tuple[UnregisteredName, ...]
    details: tuple[PersonaDetail, ...] = ()
    relations: tuple[WantedRelation, ...] = ()
    note: str | None = None
    private: bool  # the person, or somebody of the couple, is living: nothing more may be stored
    restricted: bool = False  # the person is restricted by `RESN`: not even the year of birth
    died: bool = False  # see `Persona.died`


class WantedRecord(Frozen):
    xref: str
    uid: str | None
    kind: RecordKind
    personas: tuple[WantedPersona, ...]
    media: tuple[GedMedia, ...] = ()
    may_show_living: bool = False  # pictures of a family with a living child: none may be there


def wanted_records(tree: GedTree, *, limits: LivingLimits) -> tuple[WantedRecord, ...]:
    """Individuals, then families with at least one partner in the tree, in the order of the file."""
    partners = Partners(tree, limits=limits)
    people = {ind.xref: person_values(ind, tree, limits=limits, partners=partners) for ind in tree.individuals.values()}
    links = relations(tree, limits=limits, partners=partners)
    parents: dict[str, list[WantedRelation]] = {}
    for link in links.child_of:
        to = (link.parent, PersonaRole.PRINCIPAL)
        relation = WantedRelation(to=to, kind=PersonaRelKind.CHILD_OF, pedigree=link.pedigree)
        parents.setdefault(link.child, []).append(relation)
    individuals = [_individual(person, tuple(parents.get(person.xref, ()))) for person in people.values()]
    families = [
        _family(
            couple,
            people,
            private=not partners.are_dead(couple.xref),
            may_show_living=any(people[c].living for c in tree.families[couple.xref].children if c in people),
        )
        for couple in links.couples
    ]
    return (*individuals, *families)


def _individual(person: TreePerson, parents: tuple[WantedRelation, ...]) -> WantedRecord:
    persona = WantedPersona(
        role=PersonaRole.PRINCIPAL,
        person=person.xref,
        names=person.names,
        details=person.details,
        relations=parents,
        note=person.note,
        private=person.living,
        restricted=person.restricted,
        died=person.died,
    )
    return WantedRecord(
        xref=person.xref,
        uid=person.uid,
        kind=RecordKind.FAMILY_TREE_PERSON,
        personas=(persona,),
        media=person.media,
    )


def _family(couple: TreeCouple, people: dict[str, TreePerson], *, private: bool, may_show_living: bool) -> WantedRecord:
    """The marriage and the relation belong to the first partner of the family (see `relations`)."""
    members = [(PersonaRole.HUSBAND, couple.husband), (PersonaRole.WIFE, couple.wife)]
    present = [(role, xref) for role, xref in members if xref is not None]
    personas: list[WantedPersona] = []
    for n, (role, xref) in enumerate(present):
        others = [r for r, _ in present[1:]] if n == 0 else []
        personas.append(
            WantedPersona(
                role=role,
                person=xref,
                names=people[xref].names,
                details=couple.details if n == 0 else couple.wife_details,
                relations=tuple(WantedRelation(to=(couple.xref, r), kind=PersonaRelKind.SPOUSE_OF) for r in others),
                note=couple.note if n == 0 else None,
                private=private,
            )
        )
    return WantedRecord(
        xref=couple.xref,
        uid=couple.uid,
        kind=RecordKind.FAMILY_TREE_FAMILY,
        personas=tuple(personas),
        media=() if may_show_living else couple.media,
        may_show_living=may_show_living,
    )
