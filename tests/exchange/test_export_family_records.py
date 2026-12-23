"""`FAM`, `FAMC` and `FAMS` of the GEDCOM export (plan 7, task 14): content, privacy and the way back."""

import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from rodokmen.exchange.export.build import ExportBuild, build_export, with_head
from rodokmen.exchange.export.options import ExportOptions
from rodokmen.gedcom.lines import GedNode, parse, serialize
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, ParentChild
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    LifeStatus,
    ParentKind,
    PrivacyOverride,
    RecordKind,
    Sex,
)
from rodokmen.model.ids import RelationshipId
from rodokmen.model.kinds import Entity
from rodokmen.model.uids import entity_uid
from rodokmen.model.values import PersonName, PlaceRef
from rodokmen.storage.store import Store
from tests.exchange import export_project as fx
from tests.project import open_store

V551, V7 = GedcomVersion.V551, GedcomVersion.V7
MARRIAGE = CoupleEventKind.MARRIAGE
OLD_MAN, OLD_WOMAN, OLD_CHILD, OLD_WOMAN_2 = "os-0020", "os-0021", "os-0022", "os-0023"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with open_store(fx.export_project(tmp_path / "p")) as store:
        yield store


def put(store: Store, *es: Entity) -> None:
    with store.transaction() as tx:
        for e in es:
            tx.put(e)


def build(store: Store, version: GedcomVersion = V551, **more: object) -> ExportBuild:
    return build_export(store, options(version, **more))


def options(version: GedcomVersion = V551, **more: object) -> ExportOptions:
    return ExportOptions.model_validate({"today": date(2026, 12, 20), "version": version, **more})


def exported(store: Store, version: GedcomVersion = V551, **more: object) -> str:
    opts = options(version, **more)
    return serialize(with_head(build_export(store, opts).records, opts), version).decode()


def without_uids(out: str) -> str:
    return re.sub(r"^1 _?UID .*\n", "", out, flags=re.M)


def family(b: ExportBuild, *members: str) -> GedNode:
    """The family with exactly these partners."""
    wanted = {f"@I{int(m[3:])}@" for m in members}
    return next(
        r for r in b.records if r.tag == "FAM" and {n.value for n in (*r.all("HUSB"), *r.all("WIFE"))} == wanted
    )


def person(b: ExportBuild, id: str) -> GedNode:
    return next(r for r in b.records if r.xref == f"@I{int(id[3:])}@")


def tags(node: GedNode) -> list[tuple[str, str | None]]:
    return [(c.tag, c.value) for c in node.children]


def old(id: str, sex: Sex, fact: int, year: int = 1850) -> tuple[Entity, ...]:
    """Somebody long dead."""
    return (
        fx.human(id, sex),
        fx.name(fact, id, "Stará", f"Osoba{fact}", fx.ev(1)),
        fx.event(fact + 1, id, FactKind.BIRTH, fx.ev(1), EventValue(date=fx.day(year)), preferred=True),
    )


def old_family(store: Store) -> None:
    put(
        store,
        *old(OLD_MAN, Sex.M, 50),
        *old(OLD_WOMAN, Sex.F, 52),
        *old(OLD_CHILD, Sex.F, 54, 1875),
        *old(OLD_WOMAN_2, Sex.F, 56),
    )


def parent(id: int, parent: str, child: str, kind: ParentKind = ParentKind.BIOLOGICAL) -> ParentChild:
    link = fx.child_of(id, child, parent, 1)
    assert isinstance(link, ParentChild)
    return evolve(link, kind=kind, preferred=kind is ParentKind.BIOLOGICAL)


# --- content ---


@pytest.mark.parametrize("version", [V551, V7])
def test_family_with_events(store: Store, version: GedcomVersion) -> None:
    f = family(build(store, version), fx.GRANDFATHER, fx.GRANDMOTHER)
    uid = str(entity_uid(fx.NAMESPACE, RelationshipId("vz-000005")))
    # in the order of life; „Y“ of an event nobody knows more about is allowed only for `MARR` in 5.5.1
    assert tags(f) == [
        ("HUSB", "@I1@"),
        ("WIFE", "@I2@"),
        ("CHIL", "@I3@"),
        ("ENGA", "Y" if version is V7 else None),
        ("MARR", None),
        ("UID" if version is V7 else "_UID", uid),
    ]
    married = f.all("MARR")[0]
    assert [c.tag for c in married.children] == ["DATE", "PLAC", "NOTE", "SOUR"]
    assert (married.text("DATE"), married.text("PLAC")) == ("17 NOV 1863", "Lhota, okres Vzorov")
    assert married.text("NOTE") == "Šla i Žijící osoba."
    (source,) = married.all("SOUR")
    assert (source.value, source.text("QUAY")) == ("@S1@", "3")
    assert f.all("ENGA")[0].all("SOUR")[0].text("QUAY") == "1"


def test_every_kind_of_event_preferred_first(store: Store) -> None:
    old_family(store)
    events = [
        fx.couple_event(CoupleEventKind.ANNULMENT, 1, date=fx.day(1890)),
        fx.couple_event(CoupleEventKind.DIVORCE, 1),
        fx.couple_event(MARRIAGE, 1, date=fx.day(1871)),
        fx.couple_event(MARRIAGE, 1, date=fx.day(1872), preferred=True),
        fx.couple_event(MARRIAGE, 1, date=fx.day(1777), certainty=Certainty.DISPROVED),
        fx.couple_event(CoupleEventKind.BANNS, 1, date=fx.day(1870)),
    ]
    put(store, fx.couple(20, OLD_MAN, OLD_WOMAN, events=events))
    f = family(build(store), OLD_MAN, OLD_WOMAN)
    found = [(c.tag, c.value, c.text("DATE")) for c in f.children if c.tag not in ("HUSB", "WIFE", "_UID")]
    assert found == [
        ("MARB", None, "1870"),
        ("MARR", None, "1872"),
        ("MARR", None, "1871"),
        ("DIV", None, None),
        ("ANUL", None, "1890"),
    ]


def test_evidence_of_the_couple_itself(store: Store) -> None:
    old_family(store)
    put(store, fx.record(9, 1, RecordKind.MARRIAGE, title="Oddací zápis"), fx.couple(20, OLD_MAN, OLD_WOMAN, record=9))
    (source,) = family(build(store), OLD_MAN, OLD_WOMAN).all("SOUR")
    assert (source.text("PAGE"), source.text("QUAY")) == ("Oddací zápis", "3")
    put(store, fx.couple(20, OLD_MAN, OLD_WOMAN, record=9, events=[fx.couple_event(MARRIAGE, 9)]))
    f = family(build(store), OLD_MAN, OLD_WOMAN)
    assert f.all("SOUR") == () and len(f.all("MARR")[0].all("SOUR")) == 1  # once is enough


def test_source_cited_only_by_a_family_is_written(store: Store) -> None:
    old_family(store)
    put(store, fx.record(9, 4, RecordKind.MARRIAGE), fx.couple(20, OLD_MAN, OLD_WOMAN, record=9))
    assert "0 @S4@ SOUR\n" in exported(store)


def test_unknown_partner_is_a_note(store: Store) -> None:
    old_family(store)
    name = PersonName(given="Josefa", surname="Pokorná")
    put(store, fx.couple(20, OLD_MAN, partner_name=name, events=[fx.couple_event(MARRIAGE, 1, description="vdova")]))
    f = family(build(store), OLD_MAN)
    assert f.first("WIFE") is None
    assert [n.value for n in f.all("NOTE")] == ["Partner, který v rodokmenu není, podle pramene: Josefa Pokorná"]
    assert f.all("MARR")[0].text("NOTE") == "vdova"


@pytest.mark.parametrize(("version", "values"), [(V551, ("birth", "adopted")), (V7, ("BIRTH", "ADOPTED"))])
def test_pedigree(store: Store, version: GedcomVersion, values: tuple[str, str]) -> None:
    old_family(store)
    put(
        store,
        parent(40, OLD_WOMAN, OLD_CHILD),
        parent(41, OLD_MAN, OLD_CHILD, ParentKind.PUTATIVE),
        parent(42, OLD_WOMAN_2, OLD_CHILD, ParentKind.ADOPTIVE),
    )
    b = build(store, version)
    links = person(b, OLD_CHILD).all("FAMC")
    assert [(k.value, *tags(k)) for k in links] == [
        (family(b, OLD_MAN, OLD_WOMAN).xref, ("PEDI", values[0]), ("NOTE", "domnělý otec")),
        (family(b, OLD_WOMAN_2).xref, ("PEDI", values[1])),
    ]


def test_unknown_kind_of_parent_has_no_pedigree(store: Store) -> None:
    old_family(store)
    put(store, parent(40, OLD_WOMAN, OLD_CHILD, ParentKind.UNKNOWN))
    assert [k.children for k in person(build(store), OLD_CHILD).all("FAMC")] == [()]


def test_marriages_in_the_order_of_the_person(store: Store) -> None:
    old_family(store)
    order = (RelationshipId("vz-000021"), RelationshipId("vz-000020"))
    put(
        store,
        fx.couple(20, OLD_MAN, OLD_WOMAN, events=[fx.couple_event(MARRIAGE, 1, date=fx.day(1870))]),
        fx.couple(21, OLD_MAN, OLD_WOMAN_2, events=[fx.couple_event(MARRIAGE, 1, date=fx.day(1880))]),
    )
    put(store, evolve(fx.human(OLD_MAN, Sex.M), couple_order=order))
    b = build(store)
    wives = [family(b, OLD_MAN, w).xref for w in (OLD_WOMAN_2, OLD_WOMAN)]
    assert [k.value for k in person(b, OLD_MAN).all("FAMS")] == wives


# --- privacy ---


@pytest.mark.parametrize("version", [V551, V7])
@pytest.mark.parametrize("root", [None, fx.FATHER, fx.DAUGHTER, fx.UNCLE])
def test_no_trace_of_private_families(store: Store, version: GedcomVersion, root: str | None) -> None:
    put(store, fx.couple(8, fx.FATHER, fx.DAUGHTER, events=[fx.couple_event(MARRIAGE, 3, date=fx.day(1978, 6, 5))]))
    out = without_uids(exported(store, version, root=root))
    secrets = fx.protected_strings((*fx.entities(), *fx.couples()))
    assert {"14 APR 1977", "TAJ-Svatba"} <= secrets
    assert [s for s in (*secrets, "5 JUN 1978") if s in out] == [] and "TAJ" not in out


def test_family_with_a_private_partner_is_only_links(store: Store) -> None:
    f = family(build(store), fx.GRANDMOTHER, fx.UNCLE)
    assert [c.tag for c in f.children] == ["HUSB", "WIFE", "_UID"]
    f = family(build(store, living=True), fx.GRANDMOTHER, fx.UNCLE)
    assert f.all("MARR")[0].text("DATE") == "14 APR 1977"


def test_private_partner_outside_the_selection_silences_the_family(store: Store) -> None:
    """With `--root` the uncle is not in the file at all; that the grandmother married him is still about him."""
    f = family(build(store, root=fx.FATHER), fx.GRANDMOTHER)
    assert [c.tag for c in f.children] == ["WIFE", "_UID"]


def test_public_partner_outside_the_selection_does_not(store: Store) -> None:
    old_family(store)
    put(store, fx.couple(20, fx.GRANDFATHER, OLD_WOMAN, events=[fx.couple_event(MARRIAGE, 1, date=fx.day(1860))]))
    b = build(store, root=fx.FATHER)
    assert family(b, fx.GRANDFATHER).all("MARR")[0].text("DATE") == "1860"
    assert any("vz-000020" in w and OLD_WOMAN in w for w in b.warnings)


def test_unknown_partner_who_may_live_is_not_named(store: Store) -> None:
    """The father died in 1960, his wife may be alive; also the description of the wedding can name her."""
    b = build(store)
    f = next(r for r in b.records if r.tag == "FAM" and r.all("MARR") and r.text("HUSB") == "@I3@")
    assert [c.tag for c in f.children] == ["HUSB", "MARR", "_UID"]
    assert [c.tag for c in f.all("MARR")[0].children] == ["DATE", "SOUR"]
    assert any("vz-000006" in w and "může žít" in w for w in b.warnings)
    out = exported(store, living=True)
    assert "TAJ-Růžena TAJ-Cizí" in out and "TAJ-S Růženou" in out


NAMED = PersonName(given="TAJ-Božena", surname="TAJ-Jiná")


@pytest.mark.parametrize(
    ("known", "name", "year"),
    [
        (fx.FATHER, None, 1936),  # nobody wrote her name into the couple, only into the description
        (OLD_MAN, NAMED, 1965),  # he is long dead, but she married in our time
        (OLD_MAN, None, 1965),
    ],
)
def test_partner_who_may_live_in_other_ways(store: Store, known: str, name: PersonName | None, year: int) -> None:
    old_family(store)
    wedding = fx.couple_event(MARRIAGE, 1, date=fx.day(year), description="TAJ-S Boženou")
    put(store, fx.couple(20, known, partner_name=name, events=[wedding]))
    b = build(store)
    f = next(r for r in b.records if r.tag == "FAM" and r.first("MARR") and r.all("MARR")[0].text("DATE") == str(year))
    assert f.first("NOTE") is None and f.all("MARR")[0].first("NOTE") is None
    assert any("vz-000020" in w and "může žít" in w for w in b.warnings)
    assert "TAJ-" not in exported(store)
    assert "TAJ-S Boženou" in exported(store, living=True)


def test_partner_married_long_ago_is_named(store: Store) -> None:
    """The date of the wedding decides, not that the known partner died within the last hundred years."""
    wedding = fx.couple_event(MARRIAGE, 1, date=fx.day(1905), description="S Boženou")
    put(store, fx.couple(20, fx.FATHER, partner_name=PersonName(given="Božena", surname="Jiná"), events=[wedding]))
    b = build(store)
    (f,) = [r for r in b.records if r.tag == "FAM" and any("Božena Jiná" in (n.value or "") for n in r.all("NOTE"))]
    assert f.all("MARR")[0].text("NOTE") == "S Boženou"
    assert not any("vz-000020" in w for w in b.warnings)


def test_partner_nobody_said_anything_about_gives_no_warning(store: Store) -> None:
    old_family(store)
    put(store, fx.couple(20, OLD_MAN, events=[fx.couple_event(MARRIAGE, 1, date=fx.day(1965))]))
    assert not any("vz-000020" in w for w in build(store).warnings)


def test_name_of_a_private_person_in_a_wedding_is_reported(store: Store) -> None:
    """Texts of the couple are searched like those of people; the warning names the couple."""
    old_family(store)
    put(store, evolve(fx.human(fx.DAUGHTER, Sex.F, LifeStatus.LIVING), display_name="Zdena Tichá"))
    place = PlaceRef(original="u Zdena Tichá")
    put(store, fx.couple(20, OLD_MAN, OLD_WOMAN, events=[fx.couple_event(MARRIAGE, 1, place=place)]))
    put(store, fx.couple(21, OLD_MAN, OLD_WOMAN_2, events=[fx.couple_event(MARRIAGE, 1, description="Zdena Tichá")]))
    (warning,) = [w for w in build(store).warnings if "jméno" in w]
    assert "vz-000020" in warning and "vz-000021" in warning


@pytest.mark.parametrize("kind", [ParentKind.ADOPTIVE, ParentKind.FOSTER, ParentKind.PUTATIVE, ParentKind.UNKNOWN])
def test_pedigree_of_a_private_child_is_not_told(store: Store, kind: ParentKind) -> None:
    """Also not `birth`: its absence would tell. Nor that there is another family (R22)."""
    old_family(store)
    put(store, parent(40, OLD_WOMAN, fx.DAUGHTER, kind))
    b = build(store)
    (link,) = person(b, fx.DAUGHTER).all("FAMC")
    assert link.children == ()
    named = [r for r in b.records if r.tag == "FAM" and "@I4@" in [c.value for c in r.all("CHIL")]]
    assert [r.xref for r in named] == [link.value]
    adopted = kind in (ParentKind.ADOPTIVE, ParentKind.FOSTER)
    assert (named[0].first("HUSB") is None) is adopted and named[0].text("WIFE") == "@I21@"


@pytest.mark.parametrize("kind", [ParentKind.PUTATIVE, ParentKind.ADOPTIVE])
def test_child_with_a_private_family_has_no_pedigree_anywhere(store: Store, kind: ParentKind) -> None:
    """R24: a pedigree at the public family would tell what the private one is."""
    old_family(store)
    put(store, parent(40, fx.UNCLE, OLD_CHILD, kind), parent(41, OLD_MAN, OLD_CHILD), parent(42, OLD_WOMAN, OLD_CHILD))
    links = person(build(store), OLD_CHILD).all("FAMC")
    assert len(links) == 2 and all(k.children == () for k in links)
    links = person(build(store, living=True), OLD_CHILD).all("FAMC")
    assert all(k.first("PEDI") is not None for k in links)


@pytest.mark.parametrize(("sex", "note"), [(Sex.M, "domnělý otec"), (Sex.F, "domnělá matka"), (Sex.U, "domnělý rodič")])
def test_putative_parent_by_sex(store: Store, sex: Sex, note: str) -> None:
    old_family(store)
    put(store, *old("os-0024", sex, 58), parent(40, "os-0024", OLD_CHILD, ParentKind.PUTATIVE))
    (link,) = person(build(store), OLD_CHILD).all("FAMC")
    assert tags(link) == [("PEDI", "birth"), ("NOTE", note)]


def test_order_does_not_tell_when_private_people_were_born(store: Store) -> None:
    put(
        store,
        *old(OLD_CHILD, Sex.F, 54, 1990 - 100),
        parent(40, fx.FATHER, OLD_CHILD),
        fx.event(60, fx.SON, FactKind.BIRTH, fx.ev(3), EventValue(date=fx.day(1940))),
    )
    f = next(r for r in build(store).records if r.tag == "FAM" and "@I22@" in [c.value for c in r.all("CHIL")])
    assert [c.value for c in f.all("CHIL")] == ["@I22@", "@I4@", "@I5@"]


@pytest.mark.parametrize("version", [V551, V7])
def test_yes_when_neither_date_nor_place_is_written(store: Store, version: GedcomVersion) -> None:
    """A date nobody wrote down gives no `DATE` line, so the event needs its „Y“."""
    old_family(store)
    empty = GenDate(original=" ")
    put(store, fx.couple(20, OLD_MAN, OLD_WOMAN, events=[fx.couple_event(MARRIAGE, 1, date=empty)]))
    put(store, fx.event(61, OLD_MAN, FactKind.DEATH, fx.ev(1), EventValue(date=empty)))
    put(store, evolve(fx.human(OLD_MAN, Sex.M), privacy=PrivacyOverride.PUBLISH))  # such a death protects
    b = build(store, version)
    assert family(b, OLD_MAN, OLD_WOMAN).text("MARR") == "Y"
    assert person(b, OLD_MAN).text("DEAT") == "Y"


@pytest.mark.parametrize("root", [None, fx.FATHER])
def test_warnings_name_only_public_people(store: Store, root: str | None) -> None:
    b = build(store, root=root)
    assert not any(p in w for w in b.warnings for p in (*fx.PRIVATE, "vz-000007"))
    assert any("soukrom" in w for w in b.warnings)  # but they are counted


# --- the way back ---


@pytest.mark.parametrize("version", [V551, V7])
def test_reader_finds_the_same_families(store: Store, version: GedcomVersion) -> None:
    old_family(store)
    put(
        store,
        parent(40, OLD_WOMAN, OLD_CHILD),
        parent(41, OLD_MAN, OLD_CHILD, ParentKind.ADOPTIVE),
        parent(42, OLD_WOMAN_2, OLD_CHILD, ParentKind.FOSTER),
        fx.couple(20, OLD_MAN, OLD_WOMAN, events=[fx.couple_event(MARRIAGE, 1, date=fx.day(1870))]),
        fx.couple(21, OLD_WOMAN, OLD_WOMAN_2, events=[fx.couple_event(CoupleEventKind.DIVORCE, 1, date=fx.day(1880))]),
    )
    file = parse(exported(store, version).encode())
    tree = read_tree(file)
    assert file.warnings == () and tree.dropped.get("missing_ref") is None and "extra_partner" not in tree.dropped
    written = [r for r in build(store, version).records if r.tag == "FAM"]
    assert list(tree.families) == [r.xref for r in written]
    for r in written:
        f = tree.families[r.xref or ""]
        assert (f.husband, f.wife, f.uid) == (r.text("HUSB"), r.text("WIFE"), r.text("UID") or r.text("_UID"))
        assert f.children == tuple(c.value for c in r.all("CHIL"))
        for partner in filter(None, (f.husband, f.wife)):
            assert f.xref in tree.individuals[partner].fams
    events = {
        f.xref: [(e.tag, e.date.start.year if e.date and e.date.start else None) for e in f.events]
        for f in tree.families.values()
    }
    pair = {frozenset(filter(None, (f.husband, f.wife))): f.xref for f in tree.families.values()}
    assert events[pair[frozenset(("@I1@", "@I2@"))]] == [("ENGA", None), ("MARR", 1863)]
    assert events[pair[frozenset(("@I20@", "@I21@"))]] == [("MARR", 1870)]
    assert events[pair[frozenset(("@I21@", "@I23@"))]] == [("DIV", 1880)]
    grandparents = tree.families[pair[frozenset(("@I1@", "@I2@"))]]
    assert grandparents.events[1].place == "Lhota, okres Vzorov" and grandparents.children == ("@I3@",)
    assert [(k.family, k.pedigree) for k in tree.individuals["@I22@"].famc] == [
        (pair[frozenset(("@I21@",))], ParentKind.BIOLOGICAL),
        (pair[frozenset(("@I20@", "@I21@"))], ParentKind.ADOPTIVE),
        (pair[frozenset(("@I21@", "@I23@"))], ParentKind.FOSTER),
    ]
