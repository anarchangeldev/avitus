from rodokmen.gedcom.names import split_slashes
from rodokmen.gedcom.tree import (
    GedEvent,
    GedFamily,
    GedFamilyLink,
    GedHeader,
    GedIndividual,
    GedMedia,
    GedName,
    GedTree,
)
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import NameKind, ParentKind, Sex
from rodokmen.model.values import Age, ExternalId


def test_defaults_of_a_brief_tree() -> None:
    person = GedIndividual(xref="@I1@")
    assert person.sex is Sex.U and person.uid is None and person.names == () and person.restricted is False
    event = GedEvent(tag="BIRT")
    assert event.date is None and event.negated is False and event.notes == ()
    assert GedHeader().version is None  # a Family Tree Builder backup is not GEDCOM
    assert GedFamily(xref="@F1@").children == ()


def test_whole_tree_survives_json() -> None:
    date = GenDate(original="kdysi")
    person = GedIndividual(
        xref="@I1@",
        uid="U1",
        names=(GedName(original="Anna Nováková", given="Anna", surname="Nováková", kind=NameKind.BIRTH),),
        sex=Sex.F,
        events=(GedEvent(tag="DEAT", type="x", date=date, age=Age(original="5y", years=5), notes=("a",)),),
        famc=(GedFamilyLink(family="@F1@", pedigree=ParentKind.ADOPTIVE),),
        fams=("@F2@",),
        media=(GedMedia(file="a.jpg"),),
        external_ids=(ExternalId(system="s", value="v"),),
    )
    tree = GedTree(
        header=GedHeader(version=GedcomVersion.V7, program="P", exported=date, file_name="t.ged"),
        individuals={person.xref: person},
        families={"@F1@": GedFamily(xref="@F1@", children=("@I1@",), events=(GedEvent(tag="MARR"),))},
        dropped={"contact": 1},
    )
    assert GedTree.model_validate_json(tree.model_dump_json()) == tree


def test_split_slashes() -> None:
    assert split_slashes("Anna /Nováková/") == ("Anna", "Nováková")
    assert split_slashes("Anna") == (None, None)
