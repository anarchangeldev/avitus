"""The GEDCOM export of an invented project (plan 7, task 13): content, privacy and the command."""

import json
import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.commands import export_gedcom
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.build import ExportBuild, build_export, with_head
from rodokmen.exchange.export.data import load
from rodokmen.exchange.export.nodes import line
from rodokmen.exchange.export.options import ExportOptions
from rodokmen.gedcom.lines import GedNode, parse, serialize
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeValue, Couple, CoupleEvent, EventValue, NameValue, Person
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    DateModifier,
    DateQuality,
    FactKind,
    IdentificationState,
    LifeStatus,
    MediaKind,
    NameKind,
    PersonaRole,
    PrivacyOverride,
    RecordKind,
    Sex,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.ids import FactId, PersonId, RelationshipId
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.lists import IdRedirect
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import ExternalId, PersonName, PlaceRef, SourceLocator, Transcript
from rodokmen.project import load_project
from rodokmen.storage.store import Store
from tests.exchange import export_project as fx
from tests.factories import attr, parent_child
from tests.gitutil import init_repo
from tests.project import open_store
from tests.rights import deny

GOLDEN = Path(__file__).parents[1] / "data" / "gedcom" / "golden"
TODAY = date(2026, 12, 20)
V551, V7 = GedcomVersion.V551, GedcomVersion.V7

type Cli = Callable[[list[str]], Result]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = fx.export_project(tmp_path / "p").root
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def store(root: Path) -> Iterator[Store]:
    with open_store(load_project(root)) as store:
        yield store


def options(version: GedcomVersion = V551, **more: object) -> ExportOptions:
    return ExportOptions.model_validate({"today": TODAY, "version": version, **more})


def export_bytes(store: Store, opts: ExportOptions) -> bytes:
    return serialize(with_head(build_export(store, opts).records, opts), opts.version)


def exported(store: Store, version: GedcomVersion = V551, **more: object) -> str:
    return export_bytes(store, options(version, **more)).decode()


def person(store: Store, id: str, version: GedcomVersion = V551, **more: object) -> GedNode:
    records = build_export(store, options(version, **more)).records
    return next(r for r in records if r.xref == f"@I{int(id[3:])}@")


def child(node: GedNode, tag: str) -> GedNode:
    found = node.first(tag)
    assert found is not None
    return found


def put(store: Store, *es: Entity) -> None:
    with store.transaction() as tx:
        for e in es:
            tx.put(e)


def redirect(store: Store, old: str, new: str) -> None:
    with store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId(old), new=(PersonId(new),)))


@pytest.mark.parametrize(("version", "file"), [(V551, "basic_551.ged"), (V7, "basic_7.ged")])
def test_export_matches_golden(store: Store, version: GedcomVersion, file: str) -> None:
    assert export_bytes(store, options(version)) == (GOLDEN / file).read_bytes()


@pytest.mark.parametrize("version", [V551, V7])
def test_file_reads_back_with_the_same_people_names_and_events(store: Store, version: GedcomVersion) -> None:
    file = parse(export_bytes(store, options(version, living=True)))
    assert file.warnings == () and file.version is version
    people = [r for r in file.records if r.tag == "INDI"]
    kinds = [f.kind for f in (*fx.public_facts(), *fx.private_facts())]
    assert len(people) == 6
    # one birth name is not the preferred one, one birth is disproved
    assert sum(len(p.all("NAME")) for p in people) == kinds.count(FactKind.NAME) - 1
    assert sum(len(p.all("BIRT")) for p in people) == kinds.count(FactKind.BIRTH) - 1
    assert sum(len(p.all("DEAT")) for p in people) == kinds.count(FactKind.DEATH)
    assert sum(len(p.all("OCCU")) for p in people) == kinds.count(FactKind.OCCUPATION)


@pytest.mark.parametrize("version", [V551, V7])
def test_pointers_lead_to_records(store: Store, version: GedcomVersion) -> None:
    out = exported(store, version)
    xrefs = re.findall(r"^0 (@[^@\n]+@) ", out, re.M)
    assert len(xrefs) == len(set(xrefs))
    assert set(re.findall(r"^\d+ \w+ (@[^@\n]+@)$", out, re.M)) <= set(xrefs)


# --- privacy ---


@pytest.mark.parametrize("version", [V551, V7])
@pytest.mark.parametrize("root_person", [None, fx.DAUGHTER, fx.FATHER])
def test_no_trace_of_protected_people(store: Store, version: GedcomVersion, root_person: str | None) -> None:
    out = re.sub(r"^1 _?UID .*\n", "", exported(store, version, root=root_person), flags=re.M)
    secrets = fx.protected_strings(fx.entities())
    assert len(secrets) > 40
    assert [s for s in secrets if s in out] == []
    assert "TAJ" not in out


def test_labels_of_protected_people(store: Store) -> None:
    out = exported(store)
    assert out.count("1 NAME Žijící osoba\n") == 2 and out.count("1 NAME Chráněná osoba\n") == 1
    assert [c.tag for c in person(store, fx.DAUGHTER).children] == ["NAME", "SEX", "RESN", "_UID", "FAMC"]


def test_living_exports_everything(store: Store) -> None:
    out = exported(store, living=True)
    for text in ("TAJ-Marie /TAJ-Vzorná/", "TAJ-Lékařka", "TAJ-Přepis", "TAJ-Vyprávění", "TAJ-Skříň", "skrytá choroba"):
        assert text in out
    assert "NAME Žijící" not in out and "NAME Chráněná" not in out


def test_mark_to_a_protected_person_says_the_label(store: Store) -> None:
    out = exported(store)
    assert "sestřička Žijící osoba." in out  # „({os-0004:roky})“ leaves no empty brackets
    assert "vnučce Žijící osoba ne." in out
    assert "Mlel Anna Horská i synovi († 1899)" in out


def test_text_naming_a_protected_person_outside_a_mark_stays_home(store: Store) -> None:
    """The note, the cause, the author and the words of a date and a place; the rest of each fact goes out."""
    name = "TAJ-Marie TAJ-Vzorná"
    value = EventValue(
        cause=f"po hádce s {name}",
        date=GenDate(original=f"když se narodila {name}", start=PartialDate(year=1899)),
        place=PlaceRef(original=f"u {name}", house_number="7"),
    )
    put(
        store,
        fx.note(9, f"Dědeček, kterého {name} znala.", fx.GRANDFATHER),
        fx.event(6, fx.GRANDFATHER, FactKind.DEATH, fx.ev(1, 1), value),
        fx.source(1, SourceKind.PARISH_REGISTER, f"Kniha {name}", 1, author=name, note=name),
    )
    out, warnings = exported(store), build_export(store, options()).warnings
    assert "TAJ" not in out and "kterého" not in out and "1899" in out
    told = next(warning for warning in warnings if warning.startswith("Texty, kde je"))
    assert "tv-000006" in told and "po-0009" in told and "zd-0001" in told


def test_mark_to_a_merged_protected_person(store: Store) -> None:
    redirect(store, "os-0099", fx.DAUGHTER)
    put(store, fx.note(9, "Se sestrou {os-0099|TAJ-Mařenkou}.", fx.GRANDFATHER))
    assert "Se sestrou Žijící osoba." in exported(store)


def test_record_with_a_protected_persona_is_only_located(store: Store) -> None:
    job = child(person(store, fx.FATHER), "OCCU")
    assert job.value == "tesař"
    assert [(c.tag, c.value) for c in child(job, "SOUR").children] == [("PAGE", "snímek 7"), ("QUAY", "2")]


def test_proposed_identification_protects_the_record(store: Store) -> None:
    assert "Přípis faráře" in exported(store)
    put(store, fx.identified(50, fx.UNCLE, persona=5, state=IdentificationState.PROPOSED))
    out = exported(store)
    assert "Přípis faráře" not in out and "Křest Jana" not in out


def test_recent_person_without_notes_and_cause_of_death(store: Store) -> None:
    out = exported(store)
    assert "Josef /Vzorný/" in out and "8 JAN 1960" in out and "Úmrtí Josefa Vzorného" in out
    for text in ("skrytá", "skrytou", "nedávném", "Výřez úmrtí"):
        assert text not in out
    stats = build_export(store, options()).stats
    assert stats.causes_skipped == 2 and stats.notes_skipped == 2
    assert "zápal plic" in out  # an old death


def undated_mother_of(person: str, record: int) -> tuple[Entity, ...]:
    return (
        fx.human("os-0020", Sex.F),
        fx.name(40, "os-0020", "Dorota", "Stará", fx.ev(1)),
        fx.child_of(40, person, "os-0020", record),
    )


def test_undated_ancestor_is_estimated_from_the_whole_database(store: Store) -> None:
    put(store, *undated_mother_of(fx.GRANDFATHER, 1))
    assert "Dorota /Stará/" in exported(store)
    assert "Dorota /Stará/" in exported(store, root="os-0020")  # the dated child is outside the root


def test_estimate_does_not_publish_a_parent_of_somebody_open_born(store: Store) -> None:
    put(store, *undated_mother_of(fx.GRANDFATHER, 1))
    after = GenDate(original="po 1900", modifier=DateModifier.AFTER, start=PartialDate(year=1900))
    put(
        store,
        fx.human("os-0021", Sex.F),
        fx.event(41, "os-0021", FactKind.BIRTH, fx.ev(3), EventValue(date=after)),
        fx.child_of(41, "os-0021", "os-0020", 3),
    )
    assert "Dorota" not in exported(store)
    assert "Dorota" not in exported(store, root=fx.FATHER)


def test_manual_privacy_wins(store: Store) -> None:
    put(store, evolve(fx.human(fx.GRANDMOTHER, Sex.F), privacy=PrivacyOverride.HIDE))
    assert "Horská" not in exported(store)


def test_records_that_may_tell_of_a_recent_death(store: Store) -> None:
    """An obituary, a death record nobody transcribed as a persona, a newspaper the burial stands on."""
    out = exported(store)
    for title in ("Parte", "Matrika zemřelých", "Zpráva o pohřbu", "Černá kronika"):
        assert title in out
    for text in ("TAJ-Parte", "TAJ-Smutek", "TAJ-Choroba", "TAJ-Zpráva", "TAJ-Nehoda"):
        assert text not in out and text in exported(store, living=True)


@pytest.mark.parametrize(
    ("kind", "role", "closed"),
    [
        (RecordKind.INDEX, PersonaRole.DECEASED, True),
        (RecordKind.DOCUMENT, PersonaRole.DECEASED, True),
        (RecordKind.CASUALTY_LIST, PersonaRole.PRINCIPAL, True),
        (RecordKind.CASUALTY_LIST, PersonaRole.SOLDIER, True),
        (RecordKind.CENSUS, PersonaRole.PRINCIPAL, False),
        (RecordKind.NEWSPAPER, PersonaRole.MENTION, False),
    ],
)
def test_role_of_a_recent_person_in_a_record(store: Store, kind: RecordKind, role: PersonaRole, closed: bool) -> None:
    put(store, fx.record(20, 5, kind, title="Zápis", summary="Co se stalo"))
    put(store, fx.persona(20, 20, role, "Josef"), fx.identified(20, fx.FATHER))
    assert ("Co se stalo" not in exported(store)) is closed


def test_disproved_death_does_not_close_a_record(store: Store) -> None:
    """The death of a namesake long ago, once taken for the father's."""
    put(store, fx.record(20, 1, RecordKind.DEATH, title="Jiný Josef", summary="Zemřel stářím"))
    put(store, fx.persona(20, 20, PersonaRole.DECEASED, "Josef"), fx.identified(20, fx.GRANDFATHER))
    value = EventValue(date=fx.day(1850))
    put(store, fx.event(50, fx.FATHER, FactKind.DEATH, fx.ev(20), value, certainty=Certainty.DISPROVED))
    assert "Zemřel stářím" in exported(store)


def wedded(store: Store, partner: str, when: GenDate | None, partner_name: PersonName | None = None) -> Couple:
    """A couple with an unknown wife, on two records that a public fact makes exported."""
    put(store, fx.record(20, 1, RecordKind.MARRIAGE, title="Svatba", summary="Nevěsta v bílém"))
    put(store, fx.record(21, 1, RecordKind.BANNS, title="Ohlášky", summary="Třikrát ohlášeni"))
    fact = fx.attribute(50, fx.GRANDFATHER, FactKind.TITLE, fx.ev(20), AttributeValue(text="mistr"))
    wedding = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE, date=when, certainty=Certainty.DOCUMENTED, evidence=(fx.ev(21),)
    )
    couple = Couple(
        id=RelationshipId("vz-000050"),
        partners=(PersonId(partner),),
        partner_name=partner_name,
        events=(wedding,),
        certainty=Certainty.DOCUMENTED,
        evidence=(fx.ev(20),),
        attribution=attr(),
    )
    put(store, evolve(fact, evidence=(fx.ev(20), fx.ev(21))), couple)
    return couple


def born_in(store: Store, year: int) -> str:
    put(store, fx.human("os-0040", Sex.M))
    put(store, fx.event(90, "os-0040", FactKind.BIRTH, fx.ev(1), EventValue(date=fx.day(year))))
    return "os-0040"


OPEN_DATES = (
    GenDate(original="po 1850", modifier=DateModifier.AFTER, start=PartialDate(year=1850)),
    GenDate(original="za války"),
)


@pytest.mark.parametrize(
    ("partner", "when", "closed"),
    [
        ("born 1900", fx.day(1965), True),  # he is long dead by age, she may live
        ("born 1900", fx.day(1920), False),
        ("born 1885", None, True),  # privacy_born_from is 1915: a wife up to 30 years younger is protected
        ("born 1884", None, False),
        (fx.GRANDFATHER, fx.day(1850), False),
        (fx.GRANDFATHER, None, False),
        *((fx.GRANDFATHER, when, True) for when in OPEN_DATES),
        (fx.FATHER, fx.day(1905), False),  # he died within the last hundred years, but the wedding is older
        (fx.FATHER, None, True),
    ],
)
def test_records_of_a_couple_with_an_unknown_partner(
    store: Store, partner: str, when: GenDate | None, closed: bool
) -> None:
    couple = wedded(store, born_in(store, int(partner[5:])) if partner.startswith("born") else partner, when)
    out = exported(store)
    for text in ("Svatba", "Ohlášky", "Nevěsta v bílém", "Třikrát ohlášeni"):  # the title may name both
        assert (text not in out) is closed
    assert "1 TITL mistr" in out
    assert (couple.id in load(store, options(), born_from=1915).withheld_partner) is closed


def test_unknown_partner_of_somebody_with_an_estimated_birth(store: Store) -> None:
    """His child was born in 1925, so he about 1905, and his unknown wife may have been much younger."""
    put(store, fx.human("os-0041", Sex.M), fx.human("os-0042", Sex.F))
    put(store, fx.event(91, "os-0042", FactKind.BIRTH, fx.ev(1), EventValue(date=fx.day(1925))))
    put(store, fx.child_of(41, "os-0042", "os-0041", 1))
    couple = wedded(store, "os-0041", None)
    assert couple.id in load(store, options(), born_from=1930).withheld_partner
    assert couple.id not in load(store, options(), born_from=1936).withheld_partner


def test_note_about_a_withheld_couple_is_closed(store: Store) -> None:
    couple = wedded(store, fx.FATHER, fx.day(1965))
    put(store, fx.note(20, "Vzali se potají.", fx.GRANDFATHER, couple.id))
    assert "Vzali se potají." not in exported(store) and "Vzali se potají." in exported(store, living=True)
    put(store, evolve(couple, partners=(PersonId(fx.GRANDFATHER),), events=()))
    assert "Vzali se potají." in exported(store)


def test_known_couple_and_living_withhold_no_partner(store: Store) -> None:
    couple = wedded(store, fx.FATHER, fx.day(1965))
    assert load(store, options(living=True), born_from=1930).withheld_partner == frozenset()
    assert "Nevěsta v bílém" in exported(store, living=True)
    put(store, evolve(couple, partners=(PersonId(fx.GRANDMOTHER), PersonId(fx.FATHER))))
    assert "Nevěsta v bílém" in exported(store)  # both are known: their own data decide


def test_disproved_wedding_does_not_count(store: Store) -> None:
    couple = wedded(store, fx.GRANDFATHER, fx.day(1965))
    put(store, evolve(couple, events=(evolve(couple.events[0], certainty=Certainty.DISPROVED),)))
    assert "Nevěsta v bílém" in exported(store)


def test_name_of_a_withheld_partner_in_free_text(store: Store) -> None:
    wedded(store, fx.FATHER, fx.day(1965), PersonName(given="Zdena", surname="Tichá"))
    put(store, fx.note(20, "Vzal si Zdenu; Zdena Tichá pak odešla.", fx.GRANDFATHER))
    put(store, fx.note(21, "Svatba: {vz-000050|Zdena Tichá}.", fx.GRANDFATHER))
    (warning,) = [w for w in build_export(store, options()).warnings if "jméno" in w]
    assert "po-0020" in warning and "po-0021" not in warning
    assert "Svatba: vztah." in exported(store)


@pytest.mark.parametrize("given", ["?", "…"])
def test_unknown_given_name_is_not_looked_up(store: Store, given: str) -> None:
    """„? Tichá“ would be found wherever the surname alone is."""
    wedded(store, fx.FATHER, fx.day(1965), PersonName(given=given, surname="Tichá"))
    put(store, fx.note(20, "Mlýn paní Tiché držela potom Anna Tichá.", fx.GRANDFATHER))
    assert not [w for w in build_export(store, options()).warnings if "jméno" in w]


def test_gravestone_of_a_recent_person(store: Store) -> None:
    put(store, fx.record(20, 5, RecordKind.GRAVESTONE, title="Hrob", summary="TAJ-Nápis"))
    put(store, fx.persona(20, 20, PersonaRole.DEPICTED, "Josef"), fx.identified(20, fx.FATHER))
    assert "Hrob" in exported(store) and "TAJ-Nápis" not in exported(store)


@pytest.mark.parametrize(
    ("kind", "masked"),
    [
        *((k, True) for k in (SourceKind.WEB, SourceKind.FAMILY_TREE, SourceKind.PHOTO, SourceKind.OTHER)),
        *((k, False) for k in (SourceKind.CENSUS, SourceKind.INDEX, SourceKind.BOOK, SourceKind.ARCHIVAL_FOND)),
    ],
)
def test_source_with_a_hidden_record(store: Store, kind: SourceKind, masked: bool) -> None:
    informant = fx.GRANDFATHER if kind is SourceKind.FAMILY_TREE else None
    put(store, fx.source(6, kind, "Pramen se jménem", None, informant=informant))
    assert ("Pramen se jménem" not in exported(store)) is masked


def test_mark_to_a_masked_source_says_a_neutral_label(store: Store) -> None:
    assert "Podle soukromý pramen a soukromý pramen, uloženo: soukromá sbírka, přiřazení osoby." in exported(store)
    assert "Podle TAJ-Tety a TAJ-Stránka o dceři, uloženo: TAJ-U tety, TAJ-Mařenka z matriky." in exported(
        store, living=True
    )


def test_derivatives_of_hidden_pictures(store: Store) -> None:
    media = build_export(store, options()).media
    assert "media/so-000001.jpg" in media  # its page is hidden only because of another crop
    assert not {f"media/so-{i:06}.jpg" for i in (9, 10, 11)} & media.keys()
    assert "media/so-000011.jpg" in build_export(store, options(living=True)).media


def test_hidden_person_stays_hidden_with_living(store: Store) -> None:
    put(store, evolve(fx.human(fx.DAUGHTER, Sex.F, LifeStatus.LIVING, media=(6,)), privacy=PrivacyOverride.HIDE))
    build = build_export(store, options(living=True))
    out = exported(store, living=True)
    assert out.count("1 NAME Žijící osoba\n") == 1 and "TAJ-Petr" in out
    assert "TAJ-Marie" not in out and "TAJ-Lékařka" not in out and "TAJ-Přepis" not in out
    assert build.stats.living == 1
    assert any("1" in w and "--living" in w and "os-" not in w for w in build.warnings)


def test_warning_about_a_name_in_free_text(store: Store) -> None:
    assert not any("jméno" in w for w in build_export(store, options()).warnings)
    put(
        store,
        fx.note(20, "Sestra taj-marie  Taj-Vzorna přijela.", fx.GRANDFATHER),
        fx.note(21, "Přijela {os-0004|TAJ-Marie TAJ-Vzorná}.", fx.GRANDFATHER),  # marked: only the label goes out
        fx.note(22, "TAJ-Marie a TAJ-Vzorná jsou dvě slova.", fx.GRANDFATHER),
        fx.note(23, "TAJ-Marie TAJ-Vzorná", fx.DAUGHTER),  # not exported
        fx.note(24, "TAJ-Marie {os-0002} TAJ-Vzorná", fx.GRANDFATHER),
        fx.source(1, SourceKind.PARISH_REGISTER, "Matrika", 1, note="Opsal TAJ-Karel TAJ-Horský"),
    )
    (warning,) = [w for w in build_export(store, options()).warnings if "jméno" in w]
    assert "(2)" in warning and "po-0020" in warning and "zd-0001" in warning
    assert (
        "po-0021" not in warning and "po-0022" not in warning and "po-0023" not in warning and "po-0024" not in warning
    )
    assert "taj" not in warning.lower()
    assert not any("jméno" in w for w in build_export(store, options(living=True)).warnings)


def test_warning_knows_a_married_name_and_disproved_ones(store: Store) -> None:
    put(store, fx.name(70, fx.DAUGHTER, None, "TAJ-Nová", fx.ev(2, 2), NameKind.MARRIED, preferred=False))
    put(store, fx.name(71, fx.SON, "TAJ-Pavel", "TAJ-Jiný", fx.ev(3), certainty=Certainty.DISPROVED, preferred=False))
    put(store, fx.note(20, "TAJ-Marie TAJ-Nová", fx.GRANDFATHER), fx.note(21, "TAJ-Pavel TAJ-Jiný", fx.GRANDFATHER))
    (warning,) = [w for w in build_export(store, options()).warnings if "jméno" in w]
    assert "po-0020" in warning and "po-0021" in warning


def test_warning_knows_the_shown_name_and_the_prefix(store: Store) -> None:
    prefixed = NameValue(name=PersonName(given="TAJ-Marie", prefix="z", surname="TAJ-Vzorná"))
    put(store, evolve(fx.name(21, fx.DAUGHTER, "x", "y", fx.ev(2, 2)), value=prefixed))
    put(store, evolve(fx.human(fx.SON, Sex.M), display_name="Strýc Pepa"))
    put(store, evolve(fx.human(fx.UNCLE, Sex.M, LifeStatus.DECEASED), display_name="Mlynář"))  # one word is no name
    put(store, fx.note(20, "TAJ-Marie z TAJ-Vzorná", fx.GRANDFATHER), fx.note(21, "Strýc Pepa", fx.GRANDFATHER))
    put(store, fx.note(22, "Mlynář", fx.GRANDFATHER), fx.note(23, "TAJ-Marie TAJ-Vzorná", fx.GRANDFATHER))
    (warning,) = [w for w in build_export(store, options()).warnings if "jméno" in w]
    assert all(i in warning for i in ("po-0020", "po-0021", "po-0023")) and "po-0022" not in warning


def test_estimate_needs_a_preferred_link(store: Store) -> None:
    """A parent known only from a link nobody prefers is not made public by that child."""
    put(store, *undated_mother_of(fx.GRANDFATHER, 1))
    assert "Dorota" in exported(store)
    doubtful = evolve(parent_child("vz-000040", "os-0020", fx.GRANDFATHER, preferred=False), evidence=(fx.ev(1),))
    put(store, fx.human("os-0022", Sex.F), fx.child_of(42, fx.GRANDFATHER, "os-0022", 1), doubtful)
    assert "Dorota" not in exported(store)
    grandmother = (fx.human("os-0023", Sex.F), fx.name(43, "os-0023", "Rozálie", "Stará", fx.ev(1)))
    put(store, *grandmother, fx.child_of(43, "os-0020", "os-0023", 1))  # her only dated descendant is the doubtful one
    assert "Rozálie" not in exported(store)


# --- selection ---


def test_root_takes_only_ancestors(store: Store) -> None:
    build = build_export(store, options(root=fx.FATHER))
    assert [r.xref for r in build.records if r.tag == "INDI"] == ["@I1@", "@I2@", "@I3@"]
    assert build.stats.persons == 3 and build.stats.living == build.stats.protected == 0


def test_root_follows_a_redirect(store: Store) -> None:
    redirect(store, "os-0099", fx.FATHER)
    assert build_export(store, options(root="os-0099")).stats.persons == 3


# --- facts ---


def test_disproved_fact_not_exported(store: Store) -> None:
    out = exported(store, living=True)
    assert "1777" not in out and "Vyvrácenov" not in out


def test_preferred_fact_comes_first(store: Store) -> None:
    births = person(store, fx.GRANDFATHER).all("BIRT")
    assert [b.text("DATE") for b in births] == ["1 MAY 1840", "1841"]
    assert [s.text("QUAY") for b in births for s in b.all("SOUR")] == ["3", "1"]


def test_undecided_facts_in_the_order_the_app_shows_them(store: Store) -> None:
    """Nobody marked one as preferred: the more certain first, then the one with the better source."""
    put(store, fx.source(9, SourceKind.BOOK, "Kronika", None, quality=SourceQuality.AUTHORED))
    put(store, fx.record(9, 9, RecordKind.OTHER))
    for id, year, record, certainty in (
        (50, 1851, 9, Certainty.PROBABLE),
        (51, 1852, 9, Certainty.DOCUMENTED),
        (52, 1853, 1, Certainty.DOCUMENTED),
    ):
        value = EventValue(date=fx.day(year))
        put(store, fx.event(id, fx.GRANDMOTHER, FactKind.BIRTH, fx.ev(record), value, certainty=certainty))
    assert person(store, fx.GRANDMOTHER).all("BIRT")[0].text("DATE") == "1853"


def test_undecided_birth_name_with_the_better_source(store: Store) -> None:
    put(store, fx.source(9, SourceKind.BOOK, "Kronika", None, quality=SourceQuality.AUTHORED))
    put(store, fx.record(9, 9, RecordKind.OTHER))
    put(store, fx.human("os-0030", Sex.F, LifeStatus.DECEASED))
    put(store, fx.event(60, "os-0030", FactKind.BIRTH, fx.ev(1), EventValue(date=fx.day(1850))))
    put(store, fx.name(61, "os-0030", "Bětka", "Malá", fx.ev(9), preferred=False))
    put(store, fx.name(62, "os-0030", "Alžběta", "Malá", fx.ev(1), preferred=False))
    assert [n.value for n in person(store, "os-0030").all("NAME")] == ["Alžběta /Malá/"]


def test_only_the_preferred_birth_name(store: Store) -> None:
    assert [n.value for n in person(store, fx.GRANDFATHER).all("NAME")] == ["Jan /Vzorný/"]


def test_married_name(store: Store) -> None:
    birth, married = person(store, fx.GRANDMOTHER).all("NAME")
    assert (birth.value, birth.text("_MARNM")) == ("Anna /Horská/", "Vzorná")
    assert (married.value, married.text("TYPE")) == ("Anna /Vzorná/", "married")
    assert "_MARNM" not in exported(store, V7)


def test_negated_event(store: Store) -> None:
    denied = child(person(store, fx.GRANDFATHER, V7), "NO")
    assert (denied.value, denied.text("DATE"), denied.text("NOTE")) == ("EMIG", "FROM 1870 TO 1880", "Amerika")
    old = person(store, fx.GRANDFATHER)
    assert old.first("EMIG") is None
    assert "Vyloučeno: vystěhování, mezi 1870 a 1880, Amerika" in [n.value for n in old.all("NOTE")]


@pytest.mark.parametrize(
    ("modifier", "expected"),
    [
        (DateModifier.EXACT, "FROM 1870 TO 1870"),
        (DateModifier.BEFORE, "TO 1870"),
        (DateModifier.AFTER, "FROM 1870"),
    ],
)
def test_negated_event_has_a_period(store: Store, modifier: DateModifier, expected: str) -> None:
    when = GenDate(original="x", modifier=modifier, start=PartialDate(year=1870))
    put(store, fx.event(10, fx.GRANDFATHER, FactKind.EMIGRATION, fx.ev(1, 1), EventValue(date=when), negated=True))
    assert child(person(store, fx.GRANDFATHER, V7), "NO").text("DATE") == expected


def test_place_at_the_date_with_house_and_map(store: Store) -> None:
    birth = child(person(store, fx.GRANDFATHER), "BIRT")
    place = child(birth, "PLAC")
    assert place.value == "Mehlhut, okres Vzorov"  # the name of 1840
    where = child(place, "MAP")
    assert (where.text("LATI"), where.text("LONG")) == ("N49.5000", "E15.2500")
    assert birth.text("ADDR") == "čp. 12"
    assert child(person(store, fx.GRANDFATHER), "DEAT").text("PLAC") == "Brod, okres Vzorov, Česko"


def test_house_in_place(store: Store) -> None:
    birth = child(person(store, fx.GRANDFATHER, house_in_place=True), "BIRT")
    assert birth.text("PLAC") == "Mehlhut čp. 12, okres Vzorov" and birth.text("ADDR") == "čp. 12"


def test_weeks_are_days_in_551(store: Store) -> None:
    ages = [child(person(store, fx.GRANDFATHER, version), "DEAT").text("AGE") for version in (V551, V7)]
    assert ages == ["60y 14d", "60y 2w"]


def test_text_shaped_like_a_pointer_stays_a_text(store: Store) -> None:
    assert "1 FACT @@chalupník@@" in exported(store)
    for version in (V551, V7):
        written = serialize([GedNode(tag="HEAD"), line("NOTE", "@x@"), GedNode(tag="TRLR")], version)
        note = parse(written).records[1]
        assert "@@x@" in written.decode() and (note.value or "").strip() == "@x@"


def test_date_nobody_could_read(store: Store) -> None:
    assert child(person(store, fx.GRANDFATHER), "FACT").text("DATE") == "(kolem žní)"
    when = child(child(person(store, fx.GRANDFATHER, V7), "FACT"), "DATE")
    assert (when.value, when.text("PHRASE")) == (None, "kolem žní")


def test_control_characters_do_not_break_lines() -> None:
    assert line("PAGE", "a\x00b\n c\x0bd").value == "a b c d"


def test_marks_in_every_free_text(store: Store) -> None:
    put(
        store,
        fx.event(6, fx.GRANDFATHER, FactKind.DEATH, fx.ev(1, 1), EventValue(cause="po hádce s {os-0004|TAJ-Mařkou}")),
        fx.attribute(
            7, fx.GRANDFATHER, FactKind.OCCUPATION, fx.ev(1, 1), AttributeValue(text="mlynář u {os-0004|TAJ-Mařky}")
        ),
        fx.source(
            1, SourceKind.PARISH_REGISTER, "Kniha {os-0004|TAJ-M}", 1, author="{os-0004|TAJ-M}", note="{os-0004|TAJ-M}"
        ),
        fx.picture(5, "Jan a {os-0004|TAJ-Mařka}", kind=MediaKind.PHOTO),
        fx.record(1, 1, RecordKind.BIRTH, transcript=Transcript(original="{os-0004|TAJ-M}", czech="{os-0004|TAJ-M}")),
    )
    out = exported(store)
    assert "TAJ" not in out and "{" not in out
    assert "2 CAUS po hádce s Žijící osoba" in out and "1 AUTH Žijící osoba" in out


def test_quality_of_a_period(store: Store) -> None:
    about = GenDate(original="asi 1865", quality=DateQuality.ABOUT, start=PartialDate(year=1865))
    period = Period(start=about, end=fx.day(1870))
    put(
        store,
        fx.attribute(8, fx.GRANDFATHER, FactKind.RESIDENCE, fx.ev(1, 1), AttributeValue(text="mlýn", period=period)),
    )
    put(store, fx.event(10, fx.GRANDFATHER, FactKind.EMIGRATION, fx.ev(1, 1), EventValue(date=about), negated=True))
    old = child(person(store, fx.GRANDFATHER), "RESI")
    assert old.text("DATE") == "FROM 1865 TO 1870" and "období: asi 1865 – d" in [n.value for n in old.all("NOTE")]
    denied = child(child(person(store, fx.GRANDFATHER, V7), "NO"), "DATE")
    assert (denied.value, denied.text("PHRASE")) == ("FROM 1865 TO 1865", "asi 1865")


def test_record_date_nobody_could_read(store: Store) -> None:
    put(store, fx.record(1, 1, RecordKind.BIRTH, date=GenDate(original="o žních")))
    for version, expected in ((V551, ("(o žních)", None)), (V7, (None, "o žních"))):
        birth = child(person(store, fx.GRANDFATHER, version), "BIRT")
        date = child(child(child(birth, "SOUR"), "DATA"), "DATE")
        assert (date.value, date.text("PHRASE")) == expected


def test_y_only_where_551_allows_it(store: Store) -> None:
    empty = EventValue()
    put(store, fx.event(3, fx.GRANDFATHER, FactKind.BIRTH, fx.ev(1, 1), empty, preferred=True))
    put(store, fx.event(80, fx.GRANDFATHER, FactKind.BURIAL, fx.ev(1, 1), empty))
    for version, buried in ((V551, None), (V7, "Y")):
        grandfather = person(store, fx.GRANDFATHER, version)
        assert child(grandfather, "BIRT").value == "Y" and child(grandfather, "BURI").value == buried


def test_picture_format_of_551(store: Store) -> None:
    assert "FORM jpg" in exported(store) and "FORM jpeg" not in exported(store)
    assert "FORM image/jpeg" in exported(store, V7)


def test_name_without_words(store: Store) -> None:
    """It is not written beside a real name; alone it gives way to the shown name, else the person has none."""
    put(store, fx.name(12, fx.GRANDMOTHER, None, None, fx.ev(1, 5), preferred=False))
    assert [n.value for n in person(store, fx.GRANDMOTHER).all("NAME")] == ["Anna /Horská/"]
    assert not any("bez jména" in w for w in build_export(store, options()).warnings)
    with store.transaction() as tx:
        tx.delete(FactId("tv-000011"))
    assert person(store, fx.GRANDMOTHER).all("NAME") == ()
    assert f"Osoby bez jména: {fx.GRANDMOTHER}." in build_export(store, options()).warnings
    put(store, evolve(fx.human(fx.GRANDMOTHER, Sex.F, LifeStatus.DECEASED), display_name="Babička z Lhoty"))
    assert [n.value for n in person(store, fx.GRANDMOTHER).all("NAME")] == ["Babička z Lhoty"]
    assert not any("bez jména" in w for w in build_export(store, options()).warnings)


# --- contacts ---


@pytest.mark.parametrize("version", [V551, V7])
@pytest.mark.parametrize("living", [False, True])
def test_contacts_in_our_texts_stay_at_home(store: Store, version: GedcomVersion, living: bool) -> None:
    contacts = ("pepa@example.org", "+420 777 123 456", "00420/777123457")
    christening = next(e for e in fx.records() if isinstance(e, Record) and e.id == "ci-000001")
    put(
        store,
        fx.note(9, f"Ví to teta, {contacts[0]}, taky {contacts[1]}.", fx.GRANDFATHER),
        evolve(christening, note=f"Ověřit: {contacts[2]}"),
        fx.picture(5, f"Ve mlýně ({contacts[0]})", kind=MediaKind.PHOTO),
    )
    build = build_export(store, options(version, living=living))
    out = exported(store, version, living=living)
    assert not any(c in out for c in contacts) and "Ví to teta, (kontakt vynechán), taky (kontakt" in out
    (told,) = [w for w in build.warnings if "ontakt" in w]
    assert "(3)" in told and all(id in told for id in ("po-0009", "ci-000001", "so-000005"))
    assert not any(c in told for c in contacts)


def test_no_contact_no_warning(store: Store) -> None:
    assert not any("ontakt" in w for w in build_export(store, options()).warnings)


def test_call_numbers_and_years_are_not_contacts(store: Store) -> None:
    text = (
        "NAD 1234, inv. č. 00421, kart. 420, sign. IV/12-34, fol. 120v–121r, str. 420/777, *1801 +1870/71, DGS 0042012"
    )
    put(store, fx.note(9, text, fx.GRANDFATHER))
    assert text in exported(store).replace("\n2 CONC ", "")
    assert not any("ontakt" in w for w in build_export(store, options()).warnings)


@pytest.mark.parametrize("version", [V551, V7])
def test_external_id_that_is_a_contact(store: Store, version: GedcomVersion) -> None:
    grandfather = next(e for e in fx.entities() if isinstance(e, Person) and e.id == fx.GRANDFATHER)
    ids = (ExternalId(system="strom", value="pepa@example.org"), ExternalId(system="+420777123456", value="1"))
    put(store, evolve(grandfather, external_ids=(*grandfather.external_ids, *ids)))
    written = person(store, fx.GRANDFATHER, version)
    assert [n.value for tag in ("REFN", "EXID") for n in written.all(tag)] == ["77"]
    (told,) = [w for w in build_export(store, options(version)).warnings if "ontakt" in w]
    assert fx.GRANDFATHER in told


# --- sources and pictures ---


def test_only_cited_sources(store: Store) -> None:
    build = build_export(store, options(root=fx.GRANDMOTHER))
    assert [r.xref for r in build.records if r.tag in ("SOUR", "REPO")] == ["@S1@", "@R1@"]
    assert "nikdo necituje" not in exported(store)


def test_record_without_a_fact_is_cited_by_the_person(store: Store) -> None:
    with store.transaction() as tx:
        tx.delete(FactId("tv-000017"))  # the only thing the daughter's record said about the father
    cited = next(c for c in person(store, fx.FATHER, living=True).all("SOUR") if c.value == "@S3@")
    assert "Osoba je v zápisu jiné události (např. dítěte nebo rodičů)." in [n.value for n in cited.all("NOTE")]


def test_pictures(store: Store) -> None:
    build = build_export(store, options())
    assert build.media == {
        "media/so-000001.jpg": "media/obrazek-1.jpg",
        "media/so-000005.jpg": "media/obrazek-5.jpg",
    }
    assert build.warnings[0] == "Obrázky, které na disku chybí, jsem vynechal: so-000007."


def test_hidden_picture_is_nowhere(store: Store) -> None:
    """The whole page also shows the record of a living person, so the public record on it goes without it."""
    christening = next(e for e in fx.records() if isinstance(e, Record) and e.id == "ci-000001")
    put(store, evolve(christening, media=("so-000001", "so-000003")))
    assert "TAJ-Celá strana" not in exported(store, with_scans=True)
    assert "TAJ-Celá strana" in exported(store, with_scans=True, living=True)


@pytest.mark.parametrize("version", [V551, V7])
@pytest.mark.parametrize("kind", [MediaKind.SCAN, MediaKind.PAGE, MediaKind.FRAME])
def test_whole_pages_only_on_request(store: Store, version: GedcomVersion, kind: MediaKind) -> None:
    """A page shows entries of other people; the crop of the record says enough."""
    christening = next(e for e in fx.records() if isinstance(e, Record) and e.id == "ci-000001")
    put(store, fx.picture(20, "Celá strana", kind=kind), fx.picture(21, "Ztracená strana", kind=kind))
    put(store, evolve(christening, media=("so-000001", "so-000020", "so-000021")))
    (store.root / "media/obrazek-20.jpg").write_bytes(fx.JPEG)
    build = build_export(store, options(version))
    assert "media/so-000020.jpg" not in build.media and "Celá strana" not in exported(store, version)
    (told,) = [w for w in build.warnings if "--with-scans" in w]
    assert "(2)" in told and not any("so-000021" in w for w in build.warnings)
    everything = build_export(store, options(version, with_scans=True))
    assert everything.media.keys() == build.media.keys() | {"media/so-000020.jpg"}
    assert not any("--with-scans" in w for w in everything.warnings)
    assert not any("--with-scans" in w for w in build_export(store, options(version, with_media=False)).warnings)


@pytest.mark.parametrize("version", [V551, V7])
def test_caption_with_a_withheld_name_is_left_out(store: Store, version: GedcomVersion) -> None:
    assert "Jan ve mlýně" in exported(store, version)
    put(store, fx.picture(5, "Jan ve mlýně, za ním Taj-Marie Taj-Vzorna", kind=MediaKind.PHOTO))
    build = build_export(store, options(version))
    out = exported(store, version)
    assert "Jan ve mlýně" not in out and "Marie" not in out and "media/so-000005.jpg" in out
    told = [w for w in build.warnings if "so-000005" in w]
    assert len(told) == 1 and "(1)" in told[0] and "Popisky" in told[0]  # not among the texts to be checked too
    assert "Taj" not in "".join(build.warnings)
    everything = build_export(store, options(version, living=True))
    assert "Taj-Marie" in exported(store, version, living=True)
    assert not any("so-000005" in w for w in everything.warnings)


def test_without_pictures(store: Store) -> None:
    build = build_export(store, options(with_media=False))
    assert build.media == {} and not any("Obrázky" in w for w in build.warnings)
    assert "OBJE" not in exported(store, with_media=False)


# --- command ---


def error(result: Result) -> str:
    assert result.exit_code == 2, result.stdout
    return json.loads(result.stdout)["error"]


def test_cli_writes_the_file(cli: Cli, root: Path) -> None:
    r = cli(["export", "gedcom", "--no-media"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    target = root / "pracovni" / "rodokmen.ged"
    assert out["out"] == target.resolve().as_posix() and target.read_bytes().startswith(b"0 HEAD\n")
    assert (out["persons"], out["protected"], out["living_included"]) == (6, 3, False)
    assert out["uid_namespace_created"] is False and out["warning_living"] is None
    assert [p.name for p in target.parent.iterdir()] == ["rodokmen.ged"]


def test_cli_options(cli: Cli, root: Path) -> None:
    r = cli(["export", "gedcom", "--version", "7", "--living", "--root", fx.DAUGHTER, "--no-media", "--out", "x.ged"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["persons"] == 4 and out["living_included"] is True and "každá služba" in out["warning_living"]
    text = (root / "x.ged").read_text(encoding="utf-8")
    assert "2 VERS 7.0" in text and "TAJ-Marie" in text and "OBJE" not in text


def test_cli_wrong_values(cli: Cli, root: Path) -> None:
    assert error(cli(["export", "gedcom", "--version", "6"])) == "usage"
    assert error(cli(["export", "gedcom", "--root", "x"])) == "usage"
    assert error(cli(["export", "gedcom", "--root", "os-7777"])) == "not_found"
    assert not (root / "pracovni").exists()


def test_cli_creates_the_namespace_once(cli: Cli, root: Path) -> None:
    config = root / "rodokmen.toml"
    config.write_text(re.sub(r"uid_namespace.*\n", "", config.read_text(encoding="utf-8")), encoding="utf-8")
    assert json.loads(cli(["export", "gedcom"]).stdout)["uid_namespace_created"] is True
    first = (root / "pracovni/rodokmen.zip").read_bytes()
    assert json.loads(cli(["export", "gedcom", "--overwrite"]).stdout)["uid_namespace_created"] is False
    assert (root / "pracovni/rodokmen.zip").read_bytes() == first


def write_during_the_build(monkeypatch: pytest.MonkeyPatch, root: Path, times: int) -> list[int]:
    """Another process adds a note at the end of each of the first `times` builds, after its people were read."""
    real, builds = export_gedcom.build_export, list[int]()

    def slow(store: Store, opts: ExportOptions) -> ExportBuild:
        build = real(store, opts)
        builds.append(len(builds) + 1)
        if len(builds) <= times:
            with open_store(load_project(root)) as other:
                put(other, fx.note(50 + len(builds), f"Doplněno {len(builds)}.", fx.GRANDFATHER))
        return build

    monkeypatch.setattr(export_gedcom, "build_export", slow)
    return builds


@pytest.mark.parametrize("times", [1, 2])
def test_cli_exports_one_state(cli: Cli, root: Path, monkeypatch: pytest.MonkeyPatch, times: int) -> None:
    """What somebody writes meanwhile makes a new build, never a mixture of two states."""
    builds = write_during_the_build(monkeypatch, root, times)
    assert cli(["export", "gedcom", "--no-media"]).exit_code == 0
    assert len(builds) == times + 1
    text = (root / "pracovni/rodokmen.ged").read_text(encoding="utf-8")
    assert all(f"Doplněno {n}." in text for n in range(1, times + 1))


def test_cli_last_build_keeps_the_writers_out(cli: Cli, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, inside = export_gedcom.build_export, list[bool]()

    def slow(store: Store, opts: ExportOptions) -> ExportBuild:
        inside.append(store.conn.in_transaction)
        if not inside[-1]:
            with open_store(load_project(root)) as other:
                put(other, fx.note(50 + len(inside), "Doplněno.", fx.GRANDFATHER))
        return real(store, opts)

    monkeypatch.setattr(export_gedcom, "build_export", slow)
    assert cli(["export", "gedcom", "--no-media"]).exit_code == 0
    assert inside[-1] and not any(inside[:-1]) and len(inside) > 2


def test_cli_error_of_a_disturbed_build_is_not_final(cli: Cli, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Something it had read a reference to was deleted meanwhile."""
    real, calls = export_gedcom.build_export, list[int]()

    def torn(store: Store, opts: ExportOptions) -> ExportBuild:
        calls.append(1)
        if len(calls) == 1:
            with open_store(load_project(root)) as other:
                put(other, fx.note(51, "Doplněno.", fx.GRANDFATHER))
            raise RodokmenError("not_found", "po-9999 neexistuje")
        return real(store, opts)

    monkeypatch.setattr(export_gedcom, "build_export", torn)
    assert cli(["export", "gedcom", "--no-media"]).exit_code == 0


def test_cli_with_scans(cli: Cli, root: Path) -> None:
    with open_store(load_project(root)) as store:
        put(store, fx.picture(5, "Strana", kind=MediaKind.PAGE))
    assert json.loads(cli(["export", "gedcom"]).stdout)["media"] == 1
    assert json.loads(cli(["export", "gedcom", "--with-scans", "--overwrite"]).stdout)["media"] == 2


def test_cli_refuses_overwrite(cli: Cli, root: Path) -> None:
    mine = root / "strom.ged"
    mine.write_text("moje", encoding="utf-8")
    assert error(cli(["export", "gedcom", "--out", "strom.ged"])) == "file_exists"
    assert mine.read_text(encoding="utf-8") == "moje"
    assert cli(["export", "gedcom", "--out", "strom.ged", "--overwrite"]).exit_code == 0
    assert mine.read_bytes().startswith(b"0 HEAD")


def test_cli_refuses_web_and_data(cli: Cli, root: Path) -> None:
    (root / "web").mkdir()
    (root / "odkaz").symlink_to(root / "web")
    (root / "odkaz.ged").symlink_to(root / "data" / "x.ged")
    inside = ("web/x.ged", "web/a/x.ged", "data/x.ged", "log/x.ged", "soukrome/x.ged", ".rodokmen/x.ged")
    around = ("media/../web/x.ged", "odkaz/x.ged", "odkaz.ged", str(root / "data" / "x.ged"))
    for bad in (*inside, *around):
        assert error(cli(["export", "gedcom", "--out", bad, "--overwrite"])) == "forbidden_path", bad
    assert list((root / "web").iterdir()) == [] and not (root / "data/x.ged").exists()
    (root / "pracovni").symlink_to(root / "web")
    assert error(cli(["export", "gedcom"])) == "forbidden_path"


def test_cli_refuses_other_files_and_missing_folders(cli: Cli, root: Path) -> None:
    before = (root / "rodokmen.toml").read_bytes()
    assert error(cli(["export", "gedcom", "--out", "rodokmen.toml", "--overwrite"])) == "usage"
    assert (root / "rodokmen.toml").read_bytes() == before
    assert error(cli(["export", "gedcom", "--out", "neni/x.ged"])) == "not_a_directory"


def test_cli_target_folder_cannot_be_used(cli: Cli, root: Path) -> None:
    (root / "pracovni").write_text("soubor", encoding="utf-8")
    assert error(cli(["export", "gedcom"])) == "cannot_write"
    locked = root / "zamceno"
    locked.mkdir()
    deny(locked, 0o500)
    r = cli(["export", "gedcom", "--out", "zamceno/x.ged"])
    assert error(r) == "cannot_write" and json.loads(r.stdout)["hint"]


def test_cli_takes_the_day_from_the_clock(cli: Cli, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("rodokmen.clock.now", lambda: datetime(2031, 5, 6, tzinfo=UTC))
    assert cli(["export", "gedcom", "--no-media"]).exit_code == 0
    assert b"1 DATE 6 MAY 2031" in (root / "pracovni/rodokmen.ged").read_bytes()


def test_cli_warns_about_living_people_in_git(cli: Cli, root: Path, tmp_path: Path) -> None:
    def warned(*more: str) -> bool:
        r = cli(["export", "gedcom", "--overwrite", *more])
        assert r.exit_code == 0, r.stdout
        return any(".gitignore" in w for w in json.loads(r.stdout)["warnings"])

    assert not warned("--living", "--out", "x.ged")  # no repository
    init_repo(root)
    assert warned("--living", "--out", "x.ged")
    assert not warned("--out", "x.ged")
    assert not warned("--living")  # `init` ignores pracovni/
    assert not warned("--living", "--target", "ftb") and warned("--living", "--target", "ftb", "--out", "ven")
    assert not warned("--living", "--out", str(tmp_path / "x.ged"))


def test_number_in_a_tree_does_not_hide_the_place_in_the_record(store: Store) -> None:
    before = exported(store)
    personas = [e for e in store.iter(EntityKind.PERSONA) if isinstance(e, Persona) and e.locator is None]
    assert personas and "12" in before
    put(store, *(evolve(p, locator=SourceLocator(external_ref="@I1@")) for p in personas))
    assert exported(store) == before
