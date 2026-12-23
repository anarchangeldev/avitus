"""An invented foreign tree (zd-0009) beside an invented genealogy, in the shape the import writes.

Person `n` of the tree is `@In@` / `ci-50000n` / `vy-50000n`, family `n` is `@Fn@` / `ci-60000n` with the personas
`vy-6000n1` (husband) and `vy-6000n2` (wife). Our person `n` is `os-000n` with the facts `tv-0000n1` (name),
`tv-0000n2` (birth).
"""

from rodokmen.model.base import evolve
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import EventValue, Identification, NameValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    DetailKind,
    FactKind,
    IdentificationState,
    NameKind,
    ParentKind,
    PersonaRelKind,
    PersonaRole,
    RecordKind,
    RecordState,
    RepositoryKind,
    Sex,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.ids import Agent, IdentificationId, PersonaId, PersonId, RecordId, RepositoryId, SourceId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Persona, Record, Repository
from rodokmen.model.values import (
    Age,
    AgeDetail,
    Attribution,
    DateDetail,
    PersonaDetail,
    PersonaName,
    PersonaRelation,
    PersonName,
    PlaceDetail,
    PlaceRef,
    SexDetail,
    SourceLocator,
    TextDetail,
)
from rodokmen.stem import surname_stem
from tests.factories import attr, evidence_chain, fact, identification, person, record, source, surname

TREE = SourceId("zd-0009")
_REGISTER = {"novotn": "pj-0001", "dvorak": "pj-0002", "vesl": "pj-0003"}
REGISTER: tuple[Surname, ...] = (
    surname("pj-0001", "Novotný", ("novotn",)),
    surname("pj-0002", "Dvořák", ("dvorak",)),
    surname("pj-0003", "Veselý", ("vesl",)),
)


def tree_source(*, held_by: str | None = None) -> tuple[Entity, ...]:
    """The source; `held_by` = the tree a member of the family keeps (decision 4)."""
    tree = evolve(source(TREE), kind=SourceKind.FAMILY_TREE, quality=SourceQuality.AUTHORED, title="Strom Testovských")
    if held_by is None:
        return (tree,)
    holder = Repository(
        id=RepositoryId("ar-0009"),
        kind=RepositoryKind.PRIVATE,
        name="Doma",
        person=PersonId(held_by),
        attribution=attr(),
    )
    return (holder, evolve(tree, repository=holder.id))


def tree_name(given: str, surname: str | None, kind: NameKind = NameKind.BIRTH) -> PersonaName:
    return PersonaName(
        original=" ".join(x for x in (given, surname) if x),
        kind=kind,
        given=given,
        surname=surname,
        surname_id=SurnameId(_REGISTER[surname_stem(surname)]) if surname else None,
    )


def vy(n: int) -> PersonaId:
    return PersonaId(f"vy-{500000 + n:06d}")


def in_tree(
    n: int,
    given: str,
    surname: str | None,
    *details: PersonaDetail,
    married: str | None = None,
    parents: tuple[int, ...] = (),
    pedigree: ParentKind | None = None,
    note: str | None = None,
    state: RecordState = RecordState.CURRENT,
) -> tuple[Record, Persona]:
    kind = RecordKind.FAMILY_TREE_PERSON
    rec = evolve(record(f"ci-{500000 + n:06d}", TREE, kind, external_ref=f"@I{n}@"), state=state)
    names = [tree_name(given, surname)]
    if married is not None:
        names.append(tree_name(given, married, NameKind.MARRIED))
    child_of = PersonaRelKind.CHILD_OF
    who = Persona(
        id=vy(n),
        record=rec.id,
        role=PersonaRole.PRINCIPAL,
        names=tuple(names),
        details=details,
        relations=tuple(PersonaRelation(to=vy(p), kind=child_of, pedigree=pedigree) for p in parents),
        note=note,
        attribution=Attribution(by=Agent(f"import:{TREE}")),
    )
    return rec, who


def husband(n: int) -> PersonaId:
    return PersonaId(f"vy-{600000 + 10 * n + 1:06d}")


def wife(n: int) -> PersonaId:
    return PersonaId(f"vy-{600000 + 10 * n + 2:06d}")


def family(
    n: int,
    he: tuple[Record, Persona] | None,
    she: tuple[Record, Persona] | None,
    *details: PersonaDetail,
    numbered: bool = True,
) -> tuple[Entity, ...]:
    """The record of a family; the relation and the marriage are at the husband, without one at the wife. The
    personas have the numbers of their individuals, unless `numbered` is off (older imports)."""
    rec = record(f"ci-{600000 + n:06d}", TREE, RecordKind.FAMILY_TREE_FAMILY, external_ref=f"@F{n}@")
    out: list[Entity] = [rec]
    if he is not None:
        spouse = (PersonaRelation(to=wife(n), kind=PersonaRelKind.SPOUSE_OF),) if she is not None else ()
        out.append(_partner(he, rec.id, husband(n), PersonaRole.HUSBAND, details, spouse, numbered))
    if she is not None:
        out.append(_partner(she, rec.id, wife(n), PersonaRole.WIFE, details if he is None else (), (), numbered))
    return tuple(out)


def _partner(
    individual: tuple[Record, Persona],
    rec: RecordId,
    id: PersonaId,
    role: PersonaRole,
    details: tuple[PersonaDetail, ...],
    relations: tuple[PersonaRelation, ...],
    numbered: bool,
) -> Persona:
    main_record, main = individual
    number = SourceLocator(external_ref=main_record.locator.external_ref) if numbered else None
    return Persona(
        id=id,
        record=rec,
        role=role,
        names=main.names,
        details=details,
        relations=relations,
        locator=number,
        attribution=main.attribution,
    )


def on(kind: DetailKind, text: str) -> DateDetail:
    return DateDetail.model_validate({"kind": kind, "value": parse_cs(text)})


def at(kind: DetailKind, place: str) -> PlaceDetail:
    return PlaceDetail.model_validate({"kind": kind, "value": PlaceRef(original=place)})


def says(kind: DetailKind, text: str) -> TextDetail:
    return TextDetail.model_validate({"kind": kind, "value": text})


def aged(years: int) -> AgeDetail:
    return AgeDetail(kind=DetailKind.AGE, value=Age(original=f"{years} let", years=years))


def sexed(sex: Sex) -> SexDetail:
    return SexDetail(kind=DetailKind.SEX, value=sex)


def born(text: str) -> DateDetail:
    return on(DetailKind.BIRTH_DATE, text)


def ours(
    n: int,
    given: str | None,
    surname: str,
    birth: str | None = None,
    *,
    sex: Sex = Sex.M,
    place: str | None = None,
    certainty: Certainty = Certainty.DOCUMENTED,
    preferred: bool = True,
) -> tuple[Entity, ...]:
    id = f"os-{n:04d}"
    name = NameValue(name=PersonName(given=given, surname=surname))
    out: list[Entity] = [
        *evidence_chain(id),
        person(id, sex),
        fact(FactKind.NAME, f"tv-{10 * n + 1:06d}", id, value=name, certainty=certainty, preferred=preferred),
    ]
    if birth is not None:
        value = EventValue(date=parse_cs(birth), place=PlaceRef(original=place) if place else None)
        out.append(
            fact(FactKind.BIRTH, f"tv-{10 * n + 2:06d}", id, value=value, certainty=certainty, preferred=preferred)
        )
    return tuple(out)


def linked(
    n: int, persona: PersonaId, person: int, state: IdentificationState = IdentificationState.ACCEPTED
) -> Identification:
    return identification(f"zt-{9000 + n}", persona, f"os-{person:04d}", state)


def zt(n: int) -> IdentificationId:
    return IdentificationId(f"zt-{9000 + n}")
