from datetime import time
from pathlib import Path

from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.gedcom.tree import GedAssociation, GedEvent, GedFamilyLink, GedIndividual, GedMedia, GedTree
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.enums import AgeQualifier, DateModifier, NameKind, ParentKind, Sex
from rodokmen.model.values import ExternalId

DATA = Path(__file__).parent.parent / "data" / "gedcom"


def fixture(name: str) -> GedTree:
    return read_tree(parse((DATA / name).read_bytes()))


def tree(*lines: str, version: str = "5.5.1") -> GedTree:
    head = ("0 HEAD", "1 GEDC", f"2 VERS {version}")
    return read_tree(parse("\n".join((*head, *lines, "0 TRLR")).encode()))


def person(*lines: str, version: str = "5.5.1") -> GedIndividual:
    return tree("0 @I1@ INDI", *lines, version=version).individuals["@I1@"]


def dropped(*lines: str, version: str = "5.5.1") -> dict[str, int]:
    return dict(tree("0 @I1@ INDI", *lines, version=version).dropped)


# ---------------------------------------------------------------- the fixtures


def test_reads_family_tree() -> None:
    t = fixture("family_551.ged")
    assert len(t.individuals) == 15 and t.individuals["@I3@"].names[0].married == "Nováková"
    assert t.individuals["@I9@"].famc[0].pedigree is ParentKind.ADOPTIVE
    assert len(t.families) == 6 and all(f.husband and f.wife for f in t.families.values())
    assert t.individuals["@I5@"].fams == ("@F3@", "@F4@")
    josef = t.individuals["@I1@"]
    assert josef.uid == "00000000-0000-4000-8000-000000000001" and josef.sex is Sex.M
    assert [e.tag for e in josef.events] == ["BIRT", "DEAT", "OCCU", "RESI", "EVEN"]
    birth, death, job, home, census = josef.events
    assert birth.place == "Horní Vzorová"
    assert birth.notes == ("Zdroj ve stromu: Strom rodiny Vzorových (Vzorný Autor), str. 12",)
    assert death.cause == "stáří" and death.age is not None and death.age.years == 74
    assert job.value == "truhlář" and job.date is not None and job.date.modifier is DateModifier.FROM_TO
    assert (home.place, home.house_number, census.type) == ("Dolní Vzorová", "12", "sčítání lidu")
    assert josef.notes == ("Podle vyprávění přišli z hor.\nNikdo to neověřil.",) == t.families["@F1@"].notes
    assert josef.media == (GedMedia(file="fotky/josef.jpg", title="Josef v dílně", form="jpg"),)
    assert josef.external_ids == (ExternalId(system="https://example.org/strom", value="4711"),)


def test_header() -> None:
    header = fixture("family_551.ged").header
    assert header.version is GedcomVersion.V551 and header.program == "MyHeritage Family Tree Builder"
    assert header.file_name == "Vymysleny strom"
    assert header.exported is not None and header.exported.time == time(10, 20, 30)
    assert fixture("family_7.ged").header.version is GedcomVersion.V7


def test_contacts_never_read() -> None:
    for name in ("family_551.ged", "family_7.ged"):
        t = fixture(name)
        dump = t.model_dump_json()
        assert "@example.org" not in dump and "+420" not in dump and t.dropped["contact"] == 3
        assert [e.tag for e in t.individuals["@I8@"].events] == ["BIRT"]


def test_551_and_7_give_same_tree() -> None:
    old, new = fixture("family_551.ged"), fixture("family_7.ged")
    negated = {
        xref: [(e.tag, e.negated) for e in record.events if e.negated]
        for xref, record in {**new.individuals, **new.families}.items()
    }
    assert {xref: found for xref, found in negated.items() if found} == {
        "@I14@": [("EMIG", True)],
        "@F1@": [("DIV", True)],
    }
    # 5.5.1 cannot say that an event did not happen, everything else is the same
    individuals = {x: evolve(i, events=[e for e in i.events if not e.negated]) for x, i in new.individuals.items()}
    families = {x: evolve(f, events=[e for e in f.events if not e.negated]) for x, f in new.families.items()}
    assert individuals == old.individuals and families == old.families
    assert new.dropped == old.dropped == {"contact": 3, "unknown_tag:QUAY": 1}


def test_html_note_to_text() -> None:
    assert person("1 NOTE Karol&iacute;na<br />x").notes == ("Karolína\nx",)
    assert fixture("family_551.ged").individuals["@I8@"].notes == (
        "Rodina se stěhovala do Vzorova\na pak zase zpátky.\nDál nic.",
    )


# ---------------------------------------------------------------- names


def test_surname_with_nee_stays_as_written() -> None:
    t = fixture("family_551.ged")
    assert t.individuals["@I2@"].names[0].surname == "Nováková, r.Krátká"
    assert t.individuals["@I6@"].names[0].married == "Svobodová, r.Nováková"


def test_name_parts_come_from_tags_then_from_slashes() -> None:
    names = person("1 NAME Jan  Karel /Novák/ ml.", "1 NAME J. /N./", "2 GIVN Jan", "2 SURN Novák").names
    assert (names[0].original, names[0].given, names[0].surname) == ("Jan Karel Novák ml.", "Jan  Karel", "Novák")
    assert (names[1].original, names[1].given, names[1].surname) == ("J. N.", "Jan", "Novák")


def test_name_kinds() -> None:
    def kinds(*types: str, version: str) -> list[NameKind]:
        lines = [line for t in types for line in ("1 NAME Jan /Novák/", *t.split("\n"))]
        return [n.kind for n in person(*lines, version=version).names]

    assert kinds("2 TYPE maiden", "2 TYPE married", "2 TYPE aka", "2 TYPE birth", version="5.5.1") == [
        NameKind.BIRTH,
        NameKind.MARRIED,
        NameKind.ALIAS,
        NameKind.BIRTH,
    ]
    assert kinds("2 TYPE MARRIED", "2 TYPE OTHER\n3 PHRASE maiden", "2 TYPE OTHER\n3 PHRASE aka", version="7.0") == [
        NameKind.MARRIED,
        NameKind.BIRTH,
        NameKind.ALIAS,
    ]


def test_unknown_name_type_is_an_alias_and_counted() -> None:
    lines = ("1 NAME Jan /Novák/", "2 TYPE podle domu")
    assert person(*lines).names[0].kind is NameKind.ALIAS and dropped(*lines) == {"unknown_tag:TYPE": 1}


def test_nickname_and_affixes() -> None:
    lines = ("1 NAME Ing. Jan /Novák/", "2 NPFX Ing.", "2 NSFX ml.", "2 NICK Honza")
    assert [(n.original, n.kind) for n in person(*lines).names] == [
        ("Ing. Jan Novák", NameKind.BIRTH),
        ("Honza", NameKind.NICKNAME),
    ]
    assert dropped(*lines) == {"unknown_tag:NSFX": 1}  # the prefix is in the name, the suffix is not


# ---------------------------------------------------------------- contacts


def test_address_gives_only_the_house_number() -> None:
    def home(*address: str) -> tuple[str | None, int]:
        t = tree("0 @I1@ INDI", "1 RESI", "2 PLAC Vzorov", *address)
        return t.individuals["@I1@"].events[0].house_number, t.dropped.get("contact", 0)

    assert home("2 ADDR č. 12") == home("2 ADDR č.p. 12") == home("2 ADDR čp.12") == ("12", 0)
    assert home("2 ADDR", "3 ADR1 čp. 12") == ("12", 0)
    assert home("2 ADDR Vzorov č. 7a, 100 00") == ("7a", 1)
    assert home("2 ADDR Vymyšlená 5") == (None, 1)
    assert home("2 ADDR čp. 12", "3 CITY Vzorov") == ("12", 1)
    assert home("2 ADDR čp. 12", "3 ADR1 čp. 12") == home("2 ADDR dům č. 12") == ("12", 0)
    assert home("2 ADDR čp. 12, čp. 13") == ("12", 1)  # the second number is lost
    assert home("2 ADDR čp. 1234/12b") == ("1234/12b", 0)


def test_residence_with_only_contacts_is_left_out() -> None:
    lines = ("1 RESI", "2 ADDR Vymyšlená 5", "2 EMAIL a@@example.org", "1 RESI <Address1>x</Address1>")
    assert person(*lines).events == () and dropped(*lines) == {"contact": 3}
    kept = person("1 RESI", "2 DATE 1950", "2 PHON 000").events
    assert len(kept) == 1 and kept[0].date is not None


def test_contact_as_a_type_of_event() -> None:
    lines = ("1 EVEN tajné", "2 TYPE SSN", "1 IDNO 000", "1 WWW example.org")
    assert person(*lines).events == () and dropped(*lines) == {"contact": 3}


def test_contact_named_in_words() -> None:
    lines = ("1 FACT 000 000", "2 TYPE Telefon", "1 EVEN x", "2 TYPE E-mail")
    assert person(*lines).events == () and dropped(*lines) == {"contact": 2}


def test_contacts_as_identifiers() -> None:
    lines = ("1 REFN 000", "2 TYPE SSN", "1 REFN 1", "2 TYPE Telefon", "1 REFN 2", "2 TYPE jan@@example.org")
    assert person(*lines).external_ids == (ExternalId(system="(kontakt vynechán)", value="2"),)
    assert dropped(*lines) == {"contact": 3}


def test_identifier_that_is_only_a_contact() -> None:
    lines = ("1 REFN jan@@example.org", "1 EXID +420 000 000 000", "2 TYPE https://www.example.org/web")
    assert person(*lines).external_ids == () and dropped(*lines) == {"contact": 2}
    kept = person("1 EXID 1", "2 TYPE https://www.example.org/web").external_ids
    assert kept == (ExternalId(system="https://www.example.org/web", value="1"),)


def test_file_paths_that_only_look_like_contacts() -> None:
    lines = ("1 OBJE", "2 FILE tel:000/602", "1 OBJE", "2 FILE a/foto@2x.jpg")
    assert [m.file for m in person(*lines).media] == ["a/foto@2x.jpg"] and dropped(*lines) == {"contact": 1}


def test_contacts_in_file_paths() -> None:
    lines = (
        *("1 OBJE", "2 FILE /foto/jan@@example.org/a.jpg", "1 OBJE", "2 FILE C:\\jan@@example.org\\b.jpg"),
        *("1 OBJE", "2 FILE mailto:jan@@example.org", "1 OBJE", "2 FILE https://example.org/c?u=jan%40example.org"),
        *("1 OBJE", "2 FILE mailto:jan", "1 OBJE", "2 FILE https://example.org/d.jpg"),
    )
    assert [m.file for m in person(*lines).media] == ["a.jpg", "b.jpg", "https://example.org/d.jpg"]
    assert dropped(*lines) == {"contact": 5}


def test_contacts_in_free_texts_are_scrubbed() -> None:
    lines = ("1 NOTE Piš na jan@@example.org", "1 OCCU kovář, +420 000 000 000", "1 BIRT", "2 PLAC x@@example.org")
    found = person(*lines)
    assert found.notes == ("Piš na (kontakt vynechán)",)
    assert found.events[0].value == "kovář, (kontakt vynechán)" and found.events[1].place == "(kontakt vynechán)"
    assert dropped(*lines) == {"contact": 3}


def test_contact_in_a_shared_note_is_counted_once() -> None:
    t = tree(
        "0 @I1@ INDI", "1 NOTE @N1@", "0 @I2@ INDI", "1 NOTE @N1@", "0 @N1@ NOTE volat +420 000 000 000", "1 ZZZ 1"
    )
    assert t.individuals["@I2@"].notes == ("volat (kontakt vynechán)",)
    assert t.dropped == {"contact": 1, "unknown_tag:ZZZ": 1}


# ---------------------------------------------------------------- events


def test_other_events_are_kept_as_even() -> None:
    events = person("1 CREM", "2 DATE 1950", "1 DSCR vysoký").events
    assert [(e.tag, e.type, e.value) for e in events] == [
        ("EVEN", "kremace", None),
        ("EVEN", "popis osoby", "vysoký"),
    ]


def test_residence_with_a_type_is_kept() -> None:
    event = person("1 RESI", "2 TYPE přechodné", "2 EMAIL a@@example.org").events
    assert event == (GedEvent(tag="RESI", type="přechodné"),)


def test_restricted_event_is_left_out() -> None:
    lines = ("1 BIRT", "2 RESN locked", "1 EVEN tajné", "2 RESN confidential", "2 TYPE x")
    assert [e.tag for e in person(*lines).events] == ["BIRT"] and dropped(*lines) == {"restricted_event": 1}


def test_restricted_family_is_left_out() -> None:
    t = tree(
        *("0 @I1@ INDI", "1 FAMS @F1@", "1 FAMS @F2@", "0 @I2@ INDI", "1 FAMC @F1@", "2 NOTE tajné"),
        *("0 @F1@ FAM", "1 RESN privacy", "1 HUSB @I1@", "1 CHIL @I2@", "0 @F2@ FAM", "1 RESN locked", "1 HUSB @I1@"),
    )
    assert list(t.families) == ["@F2@"] and t.individuals["@I1@"].fams == ("@F2@",)
    assert t.individuals["@I2@"] == GedIndividual(xref="@I2@") and t.dropped == {"restricted_family": 1}


def test_unreadable_time_is_counted() -> None:
    assert dropped("1 BIRT", "2 DATE 1 JAN 1900", "3 TIME ráno") == {"unknown_tag:TIME": 1}


def test_negated_event() -> None:
    lines = ("1 NO EMIG", "2 DATE TO 1920", "2 NOTE podle kroniky", "1 NO NESMYSL")
    event = person(*lines, version="7.0").events
    assert len(event) == 1 and event[0].tag == "EMIG" and event[0].negated and event[0].value is None
    assert event[0].notes == ("podle kroniky",) and dropped(*lines, version="7.0") == {"unknown_tag:NO": 1}


def test_date_and_age_phrases() -> None:
    birth, death, burial = person(
        *("1 BIRT", "2 DATE 1850", "3 PHRASE rok před povodní"),
        *("1 DEAT", "2 DATE", "3 PHRASE na jaře", "2 AGE > 70y", "3 PHRASE přes sedmdesát"),
        *("1 BURI", "2 DATE", "2 AGE", "3 PHRASE stařec"),
        version="7.0",
    ).events
    assert birth.date is not None and birth.date.start is not None
    assert (birth.date.original, birth.date.start.year) == ("rok před povodní", 1850)
    assert death.date is not None and (death.date.original, death.date.start) == ("na jaře", None)
    assert death.age is not None
    assert (death.age.original, death.age.years, death.age.qualifier) == ("přes sedmdesát", 70, AgeQualifier.MORE_THAN)
    assert burial.date is None and burial.age is not None and burial.age.original == "stařec"


def test_phrase_does_not_replace_an_unread_date() -> None:
    event = person("1 BIRT", "2 DATE HEBREW 5 TSH 5600", "3 PHRASE podle matriky", version="7.0").events[0]
    assert event.date is not None and event.date.original == "HEBREW 5 TSH 5600 (podle matriky)"


# ---------------------------------------------------------------- notes, sources, media


def test_shared_note_in_a_loop() -> None:
    t = tree(
        *("0 @I1@ INDI", "1 SNOTE @N1@", "0 @N1@ SNOTE první", "1 SNOTE @N2@", "1 SNOTE @N1@"),
        *("0 @N2@ SNOTE druhá", "1 SNOTE @N1@"),
        version="7.0",
    )
    assert t.individuals["@I1@"].notes == ("první", "druhá") and t.dropped == {}


def test_long_chain_of_shared_notes() -> None:
    chain = [line for i in range(3000) for line in (f"0 @N{i}@ NOTE {i}", f"1 NOTE @N{i + 1}@")]
    t = tree("0 @I1@ INDI", "1 NOTE @N0@", *chain, "0 @N3000@ NOTE konec")
    assert len(t.individuals["@I1@"].notes) == 3001 and t.individuals["@I1@"].notes[-1] == "konec"


def test_text_of_a_citation() -> None:
    lines = (
        *("1 SOUR @S1@", "2 PAGE str. 3", "2 DATA", "3 DATE 5 DEC 2020", "3 TEXT Jan&nbsp;Novák<br>jan@@example.org"),
        *("1 SOUR @S1@", "2 DATA", "3 TEXT první", "3 TEXT druhý", "1 SOUR @S2@", "1 SOUR @S2@", "2 DATA", "3 TEXT x"),
        *("0 @S1@ SOUR", "1 TITL Kronika", "0 @S2@ SOUR"),
    )
    assert person(*lines).notes == (
        "Zdroj ve stromu: Kronika, str. 3, 5. 12. 2020: Jan Novák\n(kontakt vynechán)",
        "Zdroj ve stromu: Kronika: první\ndruhý",
        "Zdroj ve stromu: ?",
        "Zdroj ve stromu: ?: x",
    )
    assert dropped(*lines) == {"contact": 1}


def test_sources_become_notes() -> None:
    lines = (
        *("1 SOUR @S1@", "2 PAGE str. 3", "2 NOTE nejisté", "1 SOUR Ústní podání", "1 SOUR @S9@", "2 PAGE str. 4"),
        *("1 NAME Jan /Novák/", "2 SOUR @S1@"),
        *("0 @S1@ SOUR", "1 TITL Kronika", "2 CONT obce"),
    )
    assert person(*lines).notes == (
        "Zdroj ve stromu: Kronika obce, str. 3",
        "nejisté",
        "Zdroj ve stromu: Ústní podání",
        "Zdroj ve stromu: str. 4",
        "Zdroj ve stromu: Kronika obce",
    )
    assert dropped(*lines) == {"missing_ref": 1}


def test_media() -> None:
    lines = (
        *("1 OBJE", "2 FORM JPEG", "2 FILE a.jpg", "2 _PRIM Y", "2 _PLACE Vzorov", "1 OBJE", "2 TITL bez souboru"),
        *("1 BIRT", "2 OBJE @M1@", "3 TITL list", "1 OBJE @M9@"),
        *("0 @M1@ OBJE", "1 FILE b.png", "2 FORM image/png", "2 TITL jinak", "1 FILE c.pdf"),
    )
    assert person(*lines).media == (
        GedMedia(file="a.jpg", form="jpg"),
        GedMedia(file="b.png", title="list", form="png"),
        GedMedia(file="c.pdf", title="list"),
    )
    assert dropped(*lines) == {"missing_ref": 1, "unknown_tag:OBJE": 1, "unknown_tag:_PLACE": 1}


# ---------------------------------------------------------------- persons, links, what is left out


def test_value_of_an_inline_object_is_counted() -> None:
    lines = ("1 OBJE svatba", "2 FILE a.jpg")
    assert len(person(*lines).media) == 1 and dropped(*lines) == {"unknown_tag:OBJE": 1}


def test_blank_uid_and_name_parts() -> None:
    found = person("1 _UID  ", "1 UID B", "1 NAME Jan /Novák/", "2 GIVN", "2 SURN")
    assert found.uid == "B" and (found.names[0].given, found.names[0].surname) == ("Jan", "Novák")
    assert person("1 _UID  ").uid is None


def test_restriction_sex_and_ids() -> None:
    assert person("1 RESN confidential").restricted and person("1 RESN LOCKED, PRIVACY", version="7.0").restricted
    assert not person("1 RESN locked").restricted  # only says that the record is not to be edited
    assert person("1 SEX X", version="7.0").sex is Sex.U
    found = person("1 UID B", "1 EXID 7", "2 TYPE https://example.org/x", "1 AFN 8", version="7.0")
    assert found.uid == "B" and found.external_ids == (
        ExternalId(system="https://example.org/x", value="7"),
        ExternalId(system="AFN", value="8"),
    )


def test_links_of_one_side_are_completed() -> None:
    t = tree(
        *("0 @I1@ INDI", "1 SEX F", "1 FAMS @F1@", "0 @I2@ INDI", "0 @I3@ INDI"),
        *("0 @I4@ INDI", "1 FAMC @F1@", "2 PEDI foster"),
        *("0 @F1@ FAM", "1 HUSB @I2@", "1 CHIL @I3@"),
    )
    family = t.families["@F1@"]
    assert (family.husband, family.wife, family.children) == ("@I2@", "@I1@", ("@I3@", "@I4@"))
    assert t.individuals["@I2@"].fams == ("@F1@",)
    assert t.individuals["@I3@"].famc == (GedFamilyLink(family="@F1@"),)
    assert t.individuals["@I4@"].famc == (GedFamilyLink(family="@F1@", pedigree=ParentKind.FOSTER),)
    assert t.dropped == {}


def test_third_partner_does_not_fit() -> None:
    t = tree(
        *("0 @I1@ INDI", "0 @I2@ INDI", "0 @I3@ INDI", "1 FAMS @F1@"),
        *("0 @F1@ FAM", "1 HUSB @I1@", "1 WIFE @I2@"),
    )
    assert t.individuals["@I3@"].fams == () and t.dropped == {"extra_partner": 1}


def test_broken_references_are_counted() -> None:
    t = tree(
        *("0 @I1@ INDI", "1 FAMC @F9@", "1 FAMS @F8@", "1 NOTE @N9@"),
        *("0 @F1@ FAM", "1 HUSB @I9@", "1 WIFE @VOID@", "1 CHIL @I8@", "1 CHIL @VOID@"),
        version="7.0",
    )
    assert t.individuals["@I1@"] == GedIndividual(xref="@I1@")
    assert t.families["@F1@"].husband is None and t.families["@F1@"].children == ()
    assert t.dropped == {"missing_ref": 5}


def test_nothing_is_dropped_silently() -> None:
    lines = (
        *("1 _UPD 1", "1 CHAN", "2 DATE 1 JAN 2020", "1 RIN 1", "1 SEX M", "1 SEX F", "1 ASSO @VOID@", "1 BIRT"),
        *("2 PLAC Vzorov", "3 MAP", "4 LATI N1", "0 @I1@ INDI", "0 @N1@ NOTE nikde", "0 @R1@ REPO", "0 @U1@ SUBM"),
    )
    assert dropped(*lines) == {
        "duplicate_xref": 1,
        "unknown_tag:ASSO": 1,
        "unknown_tag:MAP": 1,
        "unknown_tag:REPO": 1,
        "unknown_tag:SEX": 1,
        "unused_record:NOTE": 1,
    }


def test_empty_event_is_kept() -> None:
    assert person("1 BIRT", "1 DEAT Y").events == (GedEvent(tag="BIRT"), GedEvent(tag="DEAT", value="Y"))


def test_phone_as_a_residence_is_a_contact() -> None:
    lines = ("1 RESI 602 123 456", "2 TYPE Telefon")
    assert person(*lines).events == () and dropped(*lines) == {"contact": 1}


def test_death_that_did_not_happen() -> None:
    """Some programs write `N` where GEDCOM knows only `Y`."""
    death, burial, job = person("1 DEAT N", "1 BURI n", "1 OCCU N").events
    assert (death.negated, death.value) == (burial.negated, burial.value) == (True, None)
    assert (job.negated, job.value) == (False, "N")


# ---------------------------------------------------------------- weddings


def test_wedding_with_ages_witnesses_and_pictures() -> None:
    t = tree(
        *("0 @I1@ INDI", "0 @I2@ INDI", "1 ASSO @I1@", "2 TYPE INDI", "2 RELA kmotr", "2 NOTE soused"),
        *(
            "0 @F1@ FAM",
            "1 HUSB @I1@",
            "1 MARR",
            "2 HUSB",
            "3 AGE 24y",
            "2 WIFE",
            "3 AGE 20y",
            "2 OBJE",
            "3 FILE a.jpg",
        ),
        *("2 ASSO @VOID@", "3 PHRASE Karel Dub", "3 ROLE WITN", "2 ASSO @I2@", "3 ROLE OTHER", "4 PHRASE družička"),
        *("1 OBJE", "2 FILE b.jpg", "1 ASSO Petr Lom", "2 RELA svědek"),
    )
    family = t.families["@F1@"]
    (wedding,) = family.events
    assert wedding.husband_age is not None and wedding.husband_age.years == 24
    assert wedding.wife_age is not None and wedding.wife_age.years == 20
    assert wedding.associations == (
        GedAssociation(name="Karel Dub", role="WITN"),
        GedAssociation(person="@I2@", role="družička"),
    )
    assert family.associations == (GedAssociation(name="Petr Lom", role="svědek"),)
    assert {m.file for m in family.media} == {"a.jpg", "b.jpg"}
    assert t.individuals["@I2@"].associations == (GedAssociation(person="@I1@", role="kmotr", notes=("soused",)),)
    assert t.dropped == {}


def test_association_with_nobody_is_counted() -> None:
    assert dropped("1 ASSO @I7@", "2 RELA kmotr", "1 ASSO @VOID@") == {"missing_ref": 1, "unknown_tag:ASSO": 2}
