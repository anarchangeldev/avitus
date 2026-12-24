"""The typed family tree: what a reader (GEDCOM, Family Tree Builder backup) gives the rest of the project.

It is a foreign tree as written in the file, not the project's data. Contacts (`ADDR` outside an event, `EMAIL`,
`PHON`, `WWW`, `FAX`, `IDNO`, `SSN`) are never stored in any of these types; `GedTree.dropped` only counts them.
"""

from collections.abc import Mapping

from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import Frozen
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import NameKind, ParentKind, Sex
from rodokmen.model.values import Age, ExternalId


class GedName(Frozen):
    """One `NAME` of a person, split into its parts."""

    original: str  # the NAME line without the slashes
    given: str | None = None
    surname: str | None = None
    married: str | None = None
    kind: NameKind


class GedAssociation(Frozen):
    """Somebody who took part (`ASSO`): a witness, a godparent…; `person` or `name` is there."""

    person: str | None = None  # xref
    name: str | None = None  # of somebody who is not in the file
    role: str | None = None  # `RELA` as written, or the code of `ROLE` (its own text when it has one)
    notes: tuple[str, ...] = ()


class GedEvent(Frozen):
    """An event or attribute of a person or a family."""

    tag: str  # the GEDCOM tag: BIRT, DEAT, MARR, OCCU, RESI, EVEN, FACT…
    type: str | None = None  # the raw `TYPE` text
    value: str | None = None
    date: GenDate | None = None
    place: str | None = None
    house_number: str | None = None  # the only thing taken from `ADDR`
    age: Age | None = None
    husband_age: Age | None = None  # this one and the next: of an event of a family
    wife_age: Age | None = None
    cause: str | None = None
    negated: bool = False  # GEDCOM 7 `NO`: the event did not happen
    notes: tuple[str, ...] = ()
    associations: tuple[GedAssociation, ...] = ()


class GedMedia(Frozen):
    """A file attached to a person or a family (`OBJE`); only its reference, not its content."""

    file: str
    title: str | None = None
    form: str | None = None


class GedFamilyLink(Frozen):
    """The family a person is a child of (`FAMC`)."""

    family: str  # xref of the family
    pedigree: ParentKind | None = None  # `PEDI`


class GedIndividual(Frozen):
    """A person (`INDI`) of the tree."""

    xref: str
    uid: str | None = None
    names: tuple[GedName, ...] = ()
    sex: Sex = Sex.U
    events: tuple[GedEvent, ...] = ()
    famc: tuple[GedFamilyLink, ...] = ()
    fams: tuple[str, ...] = ()  # xrefs of the families where the person is a partner
    notes: tuple[str, ...] = ()
    media: tuple[GedMedia, ...] = ()
    associations: tuple[GedAssociation, ...] = ()
    restricted: bool = False  # `RESN`
    external_ids: tuple[ExternalId, ...] = ()


class GedFamily(Frozen):
    """A family (`FAM`): partners and children as xrefs of individuals."""

    xref: str
    uid: str | None = None
    husband: str | None = None
    wife: str | None = None
    children: tuple[str, ...] = ()
    events: tuple[GedEvent, ...] = ()
    notes: tuple[str, ...] = ()
    media: tuple[GedMedia, ...] = ()
    associations: tuple[GedAssociation, ...] = ()


class GedHeader(Frozen):
    """Where the tree comes from."""

    version: GedcomVersion | None = None  # None = not GEDCOM: a Family Tree Builder backup (`.ftb`)
    program: str | None = None
    exported: GenDate | None = None
    file_name: str | None = None


class GedTree(Frozen):
    """A whole tree of one file; individuals and families are keyed by their xref."""

    header: GedHeader
    individuals: Mapping[str, GedIndividual]
    families: Mapping[str, GedFamily]
    dropped: Mapping[str, int]  # what was left out and how many times: `contact`, `unknown_tag:<TAG>`…
    complete: bool = True  # False = the file is cut off or damaged, somebody may be missing
