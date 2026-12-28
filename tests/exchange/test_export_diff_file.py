"""The diff export for merging into an imported tree (plan 7, task 16): the file, the report and the command.

The invented tree zd-0001 knows os-0001 to os-0006: os-0001 and os-0004 are children of os-0002 and os-0003. New are
os-0010, the father of os-0005, and os-0011, a child of os-0006. What only our research says about the people of the
tree starts with NASE.
"""

import json
import re
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import BinaryIO

import pytest
from typer.testing import Result

from rodokmen import clock
from rodokmen.commands import export_gedcom
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.build import ExportBuild, build_export, with_head
from rodokmen.exchange.export.diff_report import diff_report
from rodokmen.exchange.export.media import write_folder
from rodokmen.exchange.export.options import ExportOptions, ExportTarget
from rodokmen.gedcom.lines import GedNode, parse, serialize
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeFact, AttributeValue, Couple, EventFact, EventValue
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    DetailKind,
    FactKind,
    IdentificationState,
    MediaKind,
    NameKind,
    ParentKind,
    PersonaRole,
    PrivacyOverride,
    RecordKind,
    RecordState,
    Restriction,
    Sex,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.ids import PersonId, RelationshipId, SourceId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import ImportCounts, ImportRun, Persona, Record
from rodokmen.model.values import (
    DateDetail,
    PersonaDetail,
    PersonaName,
    PlaceDetail,
    PlaceRef,
    SexDetail,
    SourceLocator,
)
from rodokmen.project import load_project
from tests.exchange import export_project as fx
from tests.exchange.test_export import TODAY, child, error
from tests.exchange.test_export_diff import child_of
from tests.factories import attr, parent_child, surname
from tests.gitutil import init_repo
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]

TREE = SourceId("zd-0001")
RUN = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
FIRST_RUN = RUN - timedelta(days=30)
LATE = evolve(attr(), at=RUN + timedelta(days=1))
OURS = 100  # the parish register of our research: records and personas from this number on


def when(year: int, month: int | None = None, day: int | None = None) -> GenDate:
    return GenDate(original=str(year), start=PartialDate(year=year, month=month, day=day))


def run(at: datetime, sha256: str | None = None) -> ImportRun:
    """Another file every time, unless `sha256` says otherwise."""
    counts = ImportCounts(
        records_new=0, records_updated=0, records_unchanged=0, records_removed=0, personas_new=0, surnames_new=0
    )
    return ImportRun(
        at=at,
        file="dokumenty/strom.ged",
        sha256=sha256 or f"{int(at.timestamp()):064x}",
        format="gedcom-5.5.1",
        counts=counts,
    )


def tree_source(*runs: datetime) -> Entity:
    return fx.source(
        1, SourceKind.FAMILY_TREE, "Strom", None, quality=SourceQuality.AUTHORED, imports=[*map(run, runs)]
    )


def in_tree(
    n: int, given: str, *parents: int, born: int | None = None, sex: Sex | None = Sex.M, married: bool = False
) -> tuple[Record, Persona]:
    """`@I50n@` of the tree; the surname is always Dubský, the married name Lípová."""
    record = fx.record(n, 1, RecordKind.FAMILY_TREE_PERSON, locator=SourceLocator(external_ref=f"@I{500 + n}@"))
    names = [PersonaName(original=f"{given} Dubský", given=given, surname="Dubský", surname_id=SurnameId("pj-0001"))]
    if married:
        names.append(
            PersonaName(
                original=f"{given} Lípová",
                kind=NameKind.MARRIED,
                given=given,
                surname="Lípová",
                surname_id=SurnameId("pj-0002"),
            )
        )
    details: list[PersonaDetail] = [SexDetail(kind=DetailKind.SEX, value=sex)] if sex is not None else []
    if born is not None:
        details.append(DateDetail(kind=DetailKind.BIRTH_DATE, value=when(born)))
    who = evolve(
        fx.persona(n, n, PersonaRole.PRINCIPAL, given),
        names=tuple(names),
        details=tuple(details),
        relations=child_of(*parents),
    )
    return record, who


def ours(n: int, given: str, born: int, sex: Sex = Sex.M, died: int | None = None) -> tuple[Entity, ...]:
    """Our person with a birth in the parish register."""
    tv = n * 10
    out: list[Entity] = [
        fx.human(f"os-{n:04}", sex),
        fx.name(tv, f"os-{n:04}", given, "Vzorný", fx.ev(OURS)),
        fx.event(tv + 1, f"os-{n:04}", FactKind.BIRTH, fx.ev(OURS), EventValue(date=when(born)), preferred=True),
    ]
    if died is not None:
        out.append(fx.event(tv + 2, f"os-{n:04}", FactKind.DEATH, fx.ev(OURS), EventValue(date=when(died))))
    return tuple(out)


def parent(n: int, who: int, child: int, kind: ParentKind = ParentKind.BIOLOGICAL) -> Entity:
    link = parent_child(
        f"vz-{n:06}", f"os-{who:04}", f"os-{child:04}", kind=kind, preferred=kind is ParentKind.BIOLOGICAL
    )
    return evolve(link, evidence=(fx.ev(OURS),))


def wedding(n: int, first: int, second: int, record: int = OURS) -> Couple:
    event = fx.couple_event(
        CoupleEventKind.MARRIAGE, record, date=when(1849, 3, 7), place=PlaceRef(original="NASE-Kostel")
    )
    return Couple(
        id=RelationshipId(f"vz-{n:06}"),
        partners=(PersonId(f"os-{first:04}"), PersonId(f"os-{second:04}")),
        events=(event,),
        certainty=Certainty.DOCUMENTED,
        evidence=(fx.ev(record),),
        attribution=attr(),
    )


def entities(*runs: datetime) -> tuple[Entity, ...]:
    death = (
        DateDetail(kind=DetailKind.DEATH_DATE, value=when(1999, 4, 5)),
        PlaceDetail(kind=DetailKind.EVENT_PLACE, value=PlaceRef(original="Strom-Lhota")),
    )
    fifth, cyril = in_tree(5, "Cyril", born=1920)
    born_at = PlaceDetail(kind=DetailKind.BIRTH_PLACE, value=PlaceRef(original="Strom-Brod", house_number="7"))
    return (
        surname("pj-0001", "Dubský", ("dubsk",)),
        surname("pj-0002", "Lípová", ("lip",)),
        tree_source(*(runs or (FIRST_RUN, RUN))),
        *in_tree(1, "Adam", 2, 3, born=1850),
        *in_tree(2, "Beneš", born=1820),
        *in_tree(3, "Cecilie", born=1825, sex=Sex.F, married=True),
        *in_tree(4, "David", 2, 3, born=1852),
        fifth,
        evolve(cyril, details=(*cyril.details, born_at, *death)),
        *in_tree(6, "Dora", born=1860, sex=Sex.F, married=True),
        fx.source(2, SourceKind.PARISH_REGISTER, "Matrika Lhota", None),
        fx.record(OURS, 2, RecordKind.BIRTH, title="Křest"),
        *ours(1, "Adam", 1850),
        *ours(2, "NASE-Benedikt", 1820),
        *ours(3, "Cecilie", 1825, Sex.F),
        *ours(4, "David", 1852),
        *ours(5, "NASE-Cyrus", 1920, died=1999),  # protected: died less than thirty years ago
        *ours(6, "NASE-Dorka", 1860, Sex.F),
        *(fx.identified(n, f"os-{n:04}") for n in range(1, 7)),
        *ours(10, "Emil", 1890),
        *ours(11, "Filip", 1885),
        parent(1, 2, 1),
        parent(2, 3, 1),
        parent(3, 2, 4),
        parent(4, 3, 4),
        wedding(5, 2, 3),
        parent(6, 10, 5),
        parent(7, 6, 11),
        fx.record(OURS + 1, 2, RecordKind.OTHER, title="NASE-Zápis", media=("so-000001",)),
        fx.picture(1, "NASE-Obrázek", kind=MediaKind.PHOTO),
        *(
            fx.attribute(
                n * 10 + 3, f"os-{n:04}", FactKind.OCCUPATION, fx.ev(OURS + 1), AttributeValue(text="NASE-Práce")
            )
            for n in (2, 3, 5, 6)
        ),
    )


type Project = Callable[..., Path]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    def make(*more: Entity, runs: tuple[datetime, ...] = (FIRST_RUN, RUN), without: tuple[str, ...] = ()) -> Path:
        """The project with `more` entities; one with a known ID replaces the old one."""
        new = {getattr(e, "id", None) for e in more} | {*without}
        kept = (e for e in entities(*runs) if getattr(e, "id", None) not in new)
        root = tmp_path / "p"
        make_project(root, *kept, *more, config=ProjectConfig(data_format=1, name="T", uid_namespace=fx.NAMESPACE))
        (root / "media").mkdir()
        for i in range(1, 6):
            (root / f"media/obrazek-{i}.jpg").write_bytes(fx.JPEG)
        monkeypatch.chdir(root)
        monkeypatch.setattr(clock, "now", lambda: datetime(TODAY.year, TODAY.month, TODAY.day, 9, tzinfo=UTC))
        return root

    return make


def built(project_root: Path, **more: object) -> ExportBuild:
    with open_store(load_project(project_root)) as store:
        return build_export(store, ExportOptions.model_validate({"today": TODAY, "diff": TREE, **more}))


def text_of(build: ExportBuild) -> str:
    return serialize(with_head(build.records, build.opts), build.opts.version).decode()


def people(build: ExportBuild) -> dict[str, GedNode]:
    return {(r.xref or "").strip("@"): r for r in build.records if r.tag == "INDI"}


def families_of(build: ExportBuild) -> list[list[tuple[str, str]]]:
    """Members of the written families."""
    return [
        [(c.tag, (c.value or "").strip("@")) for c in r.children if c.tag in ("HUSB", "WIFE", "CHIL")]
        for r in build.records
        if r.tag == "FAM"
    ]


def report_of(project_root: Path, **more: object) -> str:
    build = built(project_root, **more)
    assert build.diff is not None
    return diff_report(build.diff, build.opts, project_root / "pracovni/rozdil.zip")


# --- the file ---------------------------------------------------------------------------------------------------


def test_new_people_and_their_anchors(project: Project) -> None:
    build = built(project())
    assert build.warnings == ()
    assert list(people(build)) == ["I5", "I6", "I10", "I11"]
    assert families_of(build) == [[("WIFE", "I6"), ("CHIL", "I11")], [("HUSB", "I10"), ("CHIL", "I5")]]
    assert build.stats.persons == 4 and build.stats.living == build.stats.protected == 0
    assert child(people(build)["I10"], "NAME").value == "Emil /Vzorný/"


def test_protected_anchor_says_only_what_the_tree_does(project: Project) -> None:
    anchor = people(built(project()))["I5"]
    assert [(c.tag, c.value) for c in anchor.children[:2]] == [("NAME", "Cyril /Dubský/"), ("SEX", "M")]
    birth, death = child(anchor, "BIRT"), child(anchor, "DEAT")
    assert [(c.tag, c.value) for c in birth.children] == [
        ("DATE", "1920"),
        ("PLAC", "Strom-Brod"),
        ("ADDR", "čp. 7"),
    ]
    assert [(c.tag, c.value) for c in death.children] == [("DATE", "5 APR 1999"), ("PLAC", "Strom-Lhota")]
    note = child(anchor, "NOTE").value or ""
    assert note.startswith("KOTVA pro sloučení") and "I505" in note
    assert [c.tag for c in anchor.children] == ["NAME", "SEX", "BIRT", "DEAT", "NOTE", "FAMC"]


@pytest.mark.parametrize("version", list(GedcomVersion))
@pytest.mark.parametrize("living", [False, True])
def test_nothing_of_our_facts_about_an_anchor(project: Project, version: GedcomVersion, living: bool) -> None:
    build = built(
        project(parent(20, 2, 12), parent(21, 3, 12), *ours(12, "Gita", 1855, Sex.F)), version=version, living=living
    )
    assert {"I2", "I3", "I5", "I6"} <= people(build).keys()
    out = text_of(build)
    assert "NASE" not in out and "OBJE" not in out and "1849" not in out
    assert dict(build.media) == {}


def test_married_name_of_an_anchor(project: Project) -> None:
    root = project()
    name = child(people(built(root))["I6"], "NAME")
    assert [(c.tag, c.value) for c in name.children] == [("GIVN", "Dora"), ("SURN", "Dubský"), ("_MARNM", "Lípová")]
    names = people(built(root, version=GedcomVersion.V7))["I6"].all("NAME")
    assert [(n.value, n.text("TYPE")) for n in names] == [("Dora /Dubský/", "BIRTH"), ("Dora /Lípová/", "MARRIED")]


def test_anchor_without_sex_in_the_tree_has_ours(project: Project) -> None:
    root = project(*in_tree(6, "Dora", sex=None))
    assert child(people(built(root))["I6"], "SEX").value == "F"


@pytest.mark.parametrize("version", list(GedcomVersion))
def test_our_reader_reads_the_file(project: Project, version: GedcomVersion) -> None:
    more = (parent(20, 2, 12), parent(21, 3, 12), *ours(12, "Gita", 1855, Sex.F))
    build = built(project(*more), version=version, with_changed=True)
    out = text_of(build)
    file = parse(out.encode())
    assert file.warnings == ()
    tree = read_tree(file)
    assert "missing_ref" not in tree.dropped and len(tree.individuals) == 9
    xrefs = set(re.findall(r"^0 (@[^@\n]+@) ", out, re.M))
    pointers = set(re.findall(r"^\d+ \w+ (@[^@\n]+@)$", out, re.M))
    assert pointers <= xrefs


def test_the_same_file_and_report_every_time(project: Project) -> None:
    root = project()
    first, second = built(root, with_changed=True), built(root, with_changed=True)
    assert text_of(first) == text_of(second)
    assert report_of(root) == report_of(root)


# --- families ---------------------------------------------------------------------------------------------------


def test_family_of_a_new_child(project: Project) -> None:
    """Both parents and the children the tree knows, but nothing about them as a couple."""
    build = built(project(parent(20, 2, 12), parent(21, 3, 12), *ours(12, "Gita", 1855, Sex.F)))
    (family,) = [r for r in build.records if r.tag == "FAM" and r.first("HUSB") and r.first("WIFE")]
    assert [(c.tag, c.value) for c in family.children] == [
        ("HUSB", "@I2@"),
        ("WIFE", "@I3@"),
        ("CHIL", "@I1@"),
        ("CHIL", "@I4@"),
        ("CHIL", "@I12@"),
    ]
    everybody = people(build)
    assert child(child(everybody["I12"], "FAMC"), "PEDI").value == "birth"
    assert child(everybody["I1"], "FAMC").children == ()  # ours to say, not the tree's


def test_putative_anchor_father_is_ours_to_say(project: Project) -> None:
    """The child of a new mother and of a father the tree has: that he is only putative is not for the tree."""
    build = built(
        project(*ours(12, "Gita", 1840, Sex.F), parent(20, 2, 6, ParentKind.PUTATIVE), parent(21, 12, 6)),
    )
    (link,) = people(build)["I6"].all("FAMC")
    assert link.children == () and "domněl" not in text_of(build)


def test_adoptive_anchor_father_is_ours_to_say(project: Project) -> None:
    couple = wedding(22, 2, 12)
    build = built(
        project(*ours(12, "Gita", 1840, Sex.F), parent(20, 2, 6, ParentKind.ADOPTIVE), parent(21, 12, 6), couple)
    )
    links = people(build)["I6"].all("FAMC")
    assert sorted(link.text("PEDI") or "" for link in links) == ["", "birth"]  # birth: with the new mother alone


def test_new_putative_father_of_an_anchor(project: Project) -> None:
    """His own link goes with him, but it says nothing about the mother the tree has."""
    build = built(project(parent(20, 10, 6, ParentKind.PUTATIVE), parent(21, 3, 6)))
    (link,) = people(build)["I6"].all("FAMC")
    assert [c.tag for c in link.children] == ["NOTE"]


def test_new_father_alone_brings_the_pedigree(project: Project) -> None:
    assert child(people(built(project(parent(20, 10, 6))))["I6"], "FAMC").text("PEDI") == "birth"


def test_anchor_without_a_name_in_the_tree(project: Project) -> None:
    record, dora = in_tree(6, "Dora", sex=Sex.F)
    root = project(record, evolve(dora, names=(PersonaName(original="(bez jména)"),)))
    build = built(root)
    assert not people(build)["I6"].all("NAME")
    assert any("bez jména" in w and "os-0006" in w and "@I506@" in w for w in build.warnings)


def test_new_partner_brings_the_wedding(project: Project) -> None:
    marriage = fx.record(OURS + 2, 2, RecordKind.MARRIAGE, title="Oddací zápis", media=("so-000002",))
    build = built(
        project(*ours(12, "Gita", 1855, Sex.F), wedding(20, 1, 12, record=OURS + 2), marriage, fx.picture(2, "Svatba")),
        target=ExportTarget.FTB,
    )
    (family,) = [r for r in build.records if r.tag == "FAM" and r.first("MARR")]
    assert (family.text("HUSB"), family.text("WIFE")) == ("@I1@", "@I12@")
    everybody = people(build)
    assert everybody["I12"].all("OBJE") and not everybody["I1"].all("OBJE")  # an anchor gets no picture


def test_portrait_of_an_anchor_stays_at_home(project: Project, tmp_path: Path) -> None:
    """Even when the record of a new person has the same picture."""
    root = project(
        evolve(fx.human("os-0005", Sex.M), media=("so-000003",), privacy=PrivacyOverride.PUBLISH),
        fx.picture(3, "Portrét", kind=MediaKind.PORTRAIT),
        fx.record(OURS + 2, 2, RecordKind.OTHER, title="Zápis", media=("so-000003",)),
        fx.attribute(900, "os-0010", FactKind.OCCUPATION, fx.ev(OURS + 2), AttributeValue(text="kovář")),
    )
    build = built(root, target=ExportTarget.FTB)
    assert list(build.media) == ["media/so-000003.jpg"]
    assert people(build)["I10"].all("OBJE") and not people(build)["I5"].all("OBJE")
    assert write_folder(build, tmp_path / "ven", absolute_paths=True).media_count == 1


def test_warnings_only_about_new_people(project: Project) -> None:
    disproved = [
        evolve(wedding(20, 1, 6), certainty=Certainty.DISPROVED),
        evolve(wedding(21, 1, 11), certainty=Certainty.DISPROVED),
    ]
    warnings = " ".join(built(project(*disproved)).warnings)
    assert "vz-000021" in warnings and "vz-000020" not in warnings


# --- privacy ----------------------------------------------------------------------------------------------------


def living_anchor() -> tuple[Entity, ...]:
    """os-0006 without a death and born late, so her new child too."""
    return (
        *ours(6, "NASE-Dorka", 1960, Sex.F),
        *ours(11, "NASE-Filípek", 1990),
        *in_tree(6, "Dora", born=1960, sex=Sex.F),
    )


def test_living_anchor_and_new_person(project: Project) -> None:
    root = project(*living_anchor())
    build = built(root)
    everybody = people(build)
    for xref in ("I6", "I11"):
        assert child(everybody[xref], "NAME").value == "Žijící osoba"
        assert not {"NOTE", "BIRT"} & {c.tag for c in everybody[xref].children}
    assert "Dora" not in text_of(build) and build.stats.living == 2
    anchor = people(built(root, living=True))["I6"]
    assert child(anchor, "NAME").value == "Dora /Dubský/" and child(anchor, "NOTE")


@pytest.mark.parametrize("living", [False, True])
def test_report_does_not_name_the_living(project: Project, living: bool) -> None:
    late = fx.event(70, "os-0006", FactKind.BIRTH, fx.ev(OURS), EventValue(date=when(1963)))
    twin = in_tree(7, "NASE-Filípek", born=1990)  # like os-0011, nobody is identified with it
    root = project(*living_anchor(), late, *twin, surname("pj-0001", "Dubský", ("dubsk", "vzorn")))
    report = report_of(root, living=living)
    for text in ("Dora", "Dorka", "Filípek", "1960", "1963", "1990"):
        assert text not in report
    assert "os-0006" in report and "@I506@" in report and "os-0011" in report and "@I507@" in report


def test_likeness_does_not_name_a_living_new_person(project: Project) -> None:
    """The dead namesake in the tree has the name of the living one."""
    record, twin = in_tree(7, "NASE-Filípek", born=1990)
    dead = DateDetail(kind=DetailKind.DEATH_DATE, value=when(1991))
    root = project(
        *living_anchor(),
        record,
        evolve(twin, details=(*twin.details, dead)),
        surname("pj-0001", "Dubský", ("dubsk", "vzorn")),
    )
    report = report_of(root)
    assert "@I507@" in report and "Filípek" not in report


def test_misread_year_does_not_make_a_tree_person_dead(project: Project) -> None:
    root = project(*in_tree(5, "Cyril", 7, born=1920), *in_tree(7, "Emilián", born=35))
    assert "@I507@" in report_of(root) and "Emilián" not in report_of(root)


def test_hidden_person_stays_hidden_with_living(project: Project) -> None:
    root = project(evolve(fx.human("os-0005", Sex.M), privacy=PrivacyOverride.HIDE))
    build = built(root, living=True)
    assert child(people(build)["I5"], "NAME").value == "Žijící osoba"
    assert "Cyril" not in report_of(root, living=True)


# --- changed ----------------------------------------------------------------------------------------------------


def news(n: int) -> tuple[Entity, ...]:
    """A record of os-`n` since the last import."""
    return (
        evolve(fx.record(OURS + 10 + n, 2, RecordKind.OTHER, title=f"Nový zápis {n}"), attribution=LATE),
        fx.attribute(
            n * 10 + 5, f"os-{n:04}", FactKind.OCCUPATION, fx.ev(OURS + 10 + n), AttributeValue(text=f"krejčí {n}")
        ),
    )


def test_changed_people_only_on_request(project: Project) -> None:
    root = project(*news(1))
    assert "I1" not in people(built(root))
    assert "v souboru nejsou" in report_of(root) and "os-0001" in report_of(root)
    build = built(root, with_changed=True)
    changed = people(build)["I1"]
    assert [n.value for n in changed.all("NAME")] == ["Adam /Dubský/", "Adam /Vzorný/"]  # the tree's one first
    assert "krejčí 1" in text_of(build)
    assert any(
        (n.value or "").startswith("ZMĚNA pro sloučení") and "I501" in (n.value or "") for n in changed.all("NOTE")
    )
    assert not changed.all("FAMC") and not changed.all("FAMS")
    assert "v souboru nejsou" not in report_of(root, with_changed=True)


def test_changed_anchor(project: Project) -> None:
    """Full on request; a protected one stays an anchor."""
    root = project(*news(6), *news(5))
    plain = people(built(root))
    assert not plain["I6"].all("OCCU") and not plain["I5"].all("OCCU")
    full = people(built(root, with_changed=True))
    assert "krejčí 6" in [c.value for c in full["I6"].all("OCCU")] and full["I6"].all("FAMS")
    assert not full["I5"].all("OCCU") and "KOTVA" in (child(full["I5"], "NOTE").value or "")


def test_changed_protected_person_is_only_in_the_report(project: Project) -> None:
    died = fx.event(12, "os-0001", FactKind.DEATH, fx.ev(OURS), EventValue(date=when(2010)))
    root = project(*news(1), died)
    assert "I1" not in people(built(root, with_changed=True))
    assert re.search(r"os-0001.*chráněn", report_of(root, with_changed=True))


def test_withheld_fact_is_no_news_and_no_conflict(project: Project) -> None:
    """The report says neither what is withheld, nor that there is something."""

    def withheld(found: Iterable[Entity]) -> list[Entity]:
        limit = Restriction.PRIVACY
        return [evolve(e, restriction=limit) if isinstance(e, EventFact | AttributeFact) else e for e in found]

    death = fx.event(23, "os-0002", FactKind.DEATH, fx.ev(OURS), EventValue(date=when(1870)))
    tree = evolve(in_tree(2, "Beneš")[1], details=(DateDetail(kind=DetailKind.DEATH_DATE, value=when(1880)),))
    root = project(*withheld((*news(1), death, *ours(10, "Emil", 1889))), tree)
    assert "os-0001" not in about(report_of(root), "3.") and "I1" not in people(built(root, with_changed=True))
    report = report_of(root)
    assert "1870" not in report and "1889" not in report and "Emil Vzorný" in report
    opened = report_of(root, restricted=True)
    assert "1870" in opened and "1889" in opened and "os-0001" in about(opened, "3.")


def test_report_says_how_changes_are_counted(project: Project) -> None:
    """What is newer than the last import; a date overrides it."""
    root = project(*news(1))

    def third(**more: object) -> str:
        return about(report_of(root, **more), "3.")

    twice = third()
    assert "18. 12. 2026" in twice and "--changed-since" in twice and "os-0002" not in twice
    asked = third(changed_since=date(2026, 12, 19))
    assert "19. 12. 2026" in asked and "18. 12. 2026" not in asked and "os-0001" in asked
    assert "os-0001" not in third(changed_since=date(2026, 12, 21))


def test_report_after_the_first_import_counts_everything(project: Project) -> None:
    once = about(report_of(project(*news(1), runs=(RUN,))), "3.")
    assert "nejvýš jednu" in once and "--changed-since" in once and "os-0002" in once


# --- the report -------------------------------------------------------------------------------------------------


def test_pairs_of_ids(project: Project) -> None:
    report = report_of(project())
    assert "ID 1 × ID 505 (@I505@)" in report and "ID 2 × ID 506 (@I506@)" in report
    assert "ve stromu Cyril Dubský (* 1920)" in report  # what to look for in the program
    assert re.search(r"Emil Vzorný.*ID 3", report) and "Merge into project" in report
    assert "zd-0001" in report and "18. 12. 2026" in report


def test_what_needs_a_decision(project: Project) -> None:
    root = project(
        *in_tree(5, "Cyril", 7, born=1920),
        *in_tree(7, "Emilián", born=1889),  # stands where os-0010 would
        *in_tree(8, "Filip", born=1885),  # looks like os-0011
        *in_tree(9, "Adam", born=1851),  # os-0001 for the second time
        fx.identified(9, "os-0001"),
        surname("pj-0001", "Dubský", ("dubsk", "vzorn")),
        fx.event(23, "os-0002", FactKind.DEATH, fx.ev(OURS), EventValue(date=when(1870))),
        evolve(in_tree(2, "Beneš")[1], details=(DateDetail(kind=DetailKind.DEATH_DATE, value=when(1880)),)),
    )
    report = report_of(root)
    warnings = report[report.index("## POZOR") : report.index("## 1.")]
    lines = [line for line in warnings.splitlines() if line.startswith("- ")]

    def about(who: str) -> str:
        return next(line for line in lines if who in line)

    assert "@I507@" in about("os-0010") and "Emilián" in about("os-0010") and "vy-000007" in about("os-0010")
    assert "ožná" in about("os-0011") and "@I508@" in about("os-0011") and "vy-000008" in about("os-0011")
    assert "@I501@" in about("os-0001") and "@I509@" in about("os-0001")
    assert "1870" in about("os-0002") and "1880" in about("os-0002")
    with open_store(load_project(root)):
        assert "1870" not in text_of(built(root))


def test_place_perhaps_taken_is_worded_softly(project: Project) -> None:
    root = project(*in_tree(5, "Cyril", 7, born=1920), *in_tree(7, "Emilián", born=1889, sex=None))
    line = next(x for x in report_of(root).splitlines() if x.startswith("- ") and "@I507@" in x)
    assert "ožná" in line and "os-0010" in line


def test_rejected_likeness_is_not_repeated(project: Project) -> None:
    more = (*in_tree(8, "Filip", born=1885), surname("pj-0001", "Dubský", ("dubsk", "vzorn")))
    rejected = fx.identified(8, "os-0011", state=IdentificationState.REJECTED)
    assert "@I508@" not in report_of(project(*more, rejected))


def test_undecided_proposal_is_a_likeness(project: Project) -> None:
    """Whatever the names say: somebody (or `compare`, by the relatives) proposed it and nobody has decided yet."""
    proposed = fx.identified(8, "os-0011", state=IdentificationState.PROPOSED)
    report = report_of(project(*in_tree(8, "Ferdinand", born=1884), proposed))
    line = next(x for x in report.splitlines() if "@I508@" in x)
    assert "os-0011" in line and "možná" in line


@pytest.mark.parametrize(
    ("born", "died", "sex", "found"),
    [
        (None, None, Sex.M, True),
        (None, 1950, None, True),
        (None, None, Sex.F, False),
        (None, 1800, Sex.M, False),  # before os-0011 was born
        (1892, None, Sex.M, False),
    ],
)
def test_namesake_without_a_year(
    project: Project, born: int | None, died: int | None, sex: Sex | None, found: bool
) -> None:
    record, twin = in_tree(8, "Filip", born=born, sex=sex)
    dates = () if died is None else (DateDetail(kind=DetailKind.DEATH_DATE, value=when(died)),)
    root = project(
        record,
        evolve(twin, details=(*twin.details, *dates)),
        surname("pj-0001", "Dubský", ("dubsk", "vzorn")),
    )
    line = next((x for x in report_of(root).splitlines() if "@I508@" in x), None)
    assert (line is not None) is found
    assert line is None or ("os-0011" in line and "možná" in line)


def test_person_removed_from_the_tree_is_new_but_not_silently(project: Project) -> None:
    record, david = in_tree(4, "David", 2, 3, born=1852)
    root = project(evolve(record, state=RecordState.REMOVED_IN_SOURCE), david)
    build = built(root)
    assert "KOTVA" not in str(people(build)["I4"])
    assert any("os-0004" in w and "@I504@" in w for w in build.warnings)
    report = report_of(root)
    pozor = report[report.index("## POZOR") : report.index("## 1.")]
    assert "os-0004" in pozor and "@I504@" in pozor


def test_steps_for_a_zip_and_for_gedcom_7(project: Project) -> None:
    build = built(project())
    assert build.diff is not None
    packed = diff_report(build.diff, build.opts, Path("/ven/rozdil.zip"))
    assert f"Rozbal `{Path('/ven/rozdil.zip')}`" in packed and "`rodokmen.ged`" in packed
    assert "Rozbal" not in diff_report(build.diff, build.opts, Path("/ven/rozdil.ged"))
    seven = evolve(build.opts, version=GedcomVersion.V7)
    report = diff_report(build.diff, seven, Path("/ven/rozdil.zip"))
    assert "Merge into project" not in report and "Kontrola duplicit" not in report
    assert "nepřečte" in report and "--version" in report and "ID 1 × ID 505 (@I505@)" in report


def about(report: str, heading: str) -> str:
    """The text of the section."""
    return next(s for s in report.split("\n## ") if s.startswith(heading))


def test_new_people_without_a_link_to_the_tree(project: Project) -> None:
    """Also when they are a family of their own; who is linked through somebody new is not listed."""
    root = project(
        *ours(12, "Gustav", 1850),
        *ours(13, "Hugo", 1880),
        parent(20, 12, 13),
        *ours(14, "Ivan", 1860),
        *ours(15, "Karel", 1865),
        parent(21, 15, 10),  # the grandfather of os-0005
    )
    check = about(report_of(root), "Zkontroluj před sloučením (3)")
    assert all(p in check for p in ("os-0012", "os-0013", "os-0014"))
    assert not any(p in check for p in ("os-0010", "os-0011", "os-0015"))
    build = built(root)
    assert build.diff is not None and build.diff.unlinked == ("os-0012", "os-0013", "os-0014")


def test_candidate_parents(project: Project) -> None:
    root = project(
        *ours(12, "Gustav", 1850),
        *ours(13, "Hugo", 1855),
        *ours(14, "Ivan", 1860),
        parent(24, 14, 11),
        parent(20, 12, 11, ParentKind.PUTATIVE),
        evolve(parent(21, 13, 11), preferred=False),
        evolve(parent(22, 4, 1), preferred=False),  # both are in the tree, the file does not say it
        evolve(parent(23, 12, 10), preferred=False, certainty=Certainty.DISPROVED),
    )
    check = about(report_of(root), "Zkontroluj před sloučením (3)")
    lines = [x for x in check.splitlines() if x.startswith("- ") and "os-0011" in x]
    assert [("os-0012" in x, "os-0013" in x) for x in lines] == [(True, False), (False, True)]
    assert "domněl" in lines[0] and "není" in lines[1]
    assert "os-0004" not in check


def test_nothing_to_check(project: Project) -> None:
    assert "Zkontroluj před sloučením" not in report_of(project())


def test_unlinked_living_person_is_not_named(project: Project) -> None:
    report = report_of(project(*ours(12, "Gustav", 1990)))
    assert "os-0012" in about(report, "Zkontroluj před sloučením (1)") and "Gustav" not in report


def test_report_offers_the_ancestors_only(project: Project) -> None:
    root = project()
    assert "`--root os-…`" in report_of(root)
    assert "`--root os-…`" not in report_of(root, root=PersonId("os-0005"))


def test_nothing_needs_a_decision(project: Project) -> None:
    assert "## POZOR" not in report_of(project())


@pytest.mark.parametrize(("days", "warned"), [(7, False), (8, True)])
def test_old_tree(project: Project, days: int, warned: bool) -> None:
    day = datetime(TODAY.year, TODAY.month, TODAY.day, 12, tzinfo=UTC) - timedelta(days=days)
    root = project(runs=(day - timedelta(days=90), day))
    assert any("naposledy" in w for w in built(root).warnings) is warned
    assert ("naposledy importovaný před" in report_of(root)) is warned


def test_day_of_the_import_is_the_local_one(project: Project) -> None:
    late = datetime(TODAY.year, TODAY.month, TODAY.day, 23, 30, tzinfo=UTC) - timedelta(days=8)  # past midnight here
    root = project(runs=(late,))
    assert not any("naposledy" in w for w in built(root).warnings)
    day = late + timedelta(days=1)
    assert f"importovaný {day.day}. {day.month}. {day.year}" in report_of(root)


def test_tree_never_imported(project: Project) -> None:
    root = project(tree_source())
    assert any("není zapsaný žádný import" in w for w in built(root).warnings)


# --- the command ------------------------------------------------------------------------------------------------

DIFF = ["export", "gedcom", "--diff", "zd-0001"]


def test_cli_writes_the_file_and_the_report(cli: Cli, project: Project) -> None:
    root = project()
    r = cli(DIFF)
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    folder = root / "pracovni"
    assert out["out"] == (folder / "rozdil.zip").resolve().as_posix() and out["persons"] == 4
    assert sorted(p.name for p in folder.iterdir()) == ["rozdil.zip", "rozdil_zmeny.md"]
    assert out["diff"] == {
        "source": "zd-0001",
        "report": (folder / "rozdil_zmeny.md").resolve().as_posix(),
        "new": 2,
        "anchors": 2,
        "changed": 0,
        "changed_in_file": 0,
        "to_decide": 0,
        "to_check": 0,
    }
    assert "rozdil_zmeny.md" in out["next_step"]


@pytest.mark.parametrize(
    ("more", "name"),
    [
        (["--no-media"], "rozdil.ged"),
        (["--no-media", "--version", "7", "--living"], "rozdil.ged"),
        (["--target", "ftb", "--house-in-place", "--with-changed"], "rozdil"),
        (["--root", "os-0005"], "rozdil.zip"),
    ],
)
def test_cli_combinations(cli: Cli, project: Project, more: list[str], name: str) -> None:
    root = project()
    r = cli([*DIFF, *more])
    assert r.exit_code == 0, r.stdout
    assert sorted(p.name for p in (root / "pracovni").iterdir()) == [name, "rozdil_zmeny.md"]


def test_cli_root_limits_the_diff(cli: Cli, project: Project) -> None:
    project()
    out = json.loads(cli([*DIFF, "--root", "os-0005", "--out", "x.ged"]).stdout)
    assert (out["persons"], out["diff"]["new"], out["diff"]["anchors"]) == (2, 1, 1)


def test_cli_changed_since(cli: Cli, project: Project) -> None:
    project(*news(1))
    for day, count in (("2026-12-19", 1), ("2026-12-20", 0)):
        out = json.loads(cli([*DIFF, "--changed-since", day, "--overwrite"]).stdout)
        assert out["diff"]["changed"] == count


def test_cli_does_not_overwrite_the_report(cli: Cli, project: Project) -> None:
    root = project()
    report = root / "x_zmeny.md"  # beside the file it is about, and named after it
    report.write_text("moje", encoding="utf-8")
    assert error(cli([*DIFF, "--out", "x.ged"])) == "file_exists"
    assert report.read_text(encoding="utf-8") == "moje" and not (root / "x.ged").exists()
    assert cli([*DIFF, "--out", "x.ged", "--overwrite"]).exit_code == 0
    assert report.read_text(encoding="utf-8").startswith("# ") and not (root / "pracovni").exists()


def test_cli_old_report_never_stays_beside_a_new_file(
    cli: Cli, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its pairs would point to other people."""
    root = project()
    file, report = root / "pracovni/rozdil.ged", root / "pracovni/rozdil_zmeny.md"
    assert cli([*DIFF, "--no-media"]).exit_code == 0
    file.write_text("starý", encoding="utf-8")
    real, seen = export_gedcom.replace_file, list[bool]()

    def failing(target: Path, write: Callable[[BinaryIO], object], *, overwrite: bool) -> None:
        if target.suffix == ".md":
            raise RodokmenError("cannot_write", "disk je plný")
        seen.append(report.exists())
        real(target, write, overwrite=overwrite)

    monkeypatch.setattr(export_gedcom, "replace_file", failing)
    r = cli([*DIFF, "--no-media", "--overwrite"])
    assert error(r) == "cannot_write"
    message = json.loads(r.stdout)["message"]
    assert "rozdil.ged" in message and "bez přehledu" in message and "disk je plný" in message
    assert seen == [False]  # gone before the file is replaced: also a kill in between leaves none
    assert file.read_text(encoding="utf-8").startswith("0 HEAD") and not report.exists()


@pytest.mark.parametrize("more", [["--no-media"], [], ["--target", "ftb"]])
def test_cli_failed_export_leaves_the_old_pair(
    cli: Cli, project: Project, monkeypatch: pytest.MonkeyPatch, more: list[str]
) -> None:
    root = project()
    assert cli([*DIFF, *more]).exit_code == 0
    folder = root / "pracovni"

    def content() -> dict[str, bytes]:
        return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}

    (folder / "rozdil_zmeny.md").write_text("staré dvojice", encoding="utf-8")
    before = content()

    def failing(*_: object, **__: object) -> None:
        raise RodokmenError("cannot_write", "disk je plný")

    for name in ("replace_file", "write_zip", "write_folder"):
        monkeypatch.setattr(export_gedcom, name, failing)
    assert error(cli([*DIFF, *more, "--overwrite"])) == "cannot_write"
    assert content() == before


def test_cli_report_outside_the_project(cli: Cli, project: Project, tmp_path: Path) -> None:
    root = project()
    outside = tmp_path / "ven"
    outside.mkdir()
    warnings = json.loads(cli([*DIFF, "--out", str(outside / "x.ged")]).stdout)["warnings"]
    (told,) = [w for w in warnings if "x_zmeny.md" in w]
    assert "mimo projekt" in told and "jména" in told
    assert not any("mimo projekt" in w for w in json.loads(cli(DIFF).stdout)["warnings"]) and root.is_dir()


def test_cli_folder_of_the_report_is_a_file(cli: Cli, project: Project) -> None:
    root = project()
    (root / "pracovni").write_text("moje", encoding="utf-8")
    assert error(cli(DIFF)) == "not_a_directory"
    assert (root / "pracovni").read_text(encoding="utf-8") == "moje"


def test_cli_gedcom_7_is_not_for_the_builder(cli: Cli, project: Project) -> None:
    project()
    r = cli([*DIFF, "--target", "ftb", "--version", "7"])
    assert error(r) == "usage" and "5.5.1" in r.stdout
    out = json.loads(cli([*DIFF, "--version", "7"]).stdout)
    assert "Merge into project" not in out["next_step"] and "rozdil_zmeny.md" in out["next_step"]


def test_cli_refuses_what_makes_no_sense(cli: Cli, project: Project) -> None:
    root = project()
    assert error(cli(["export", "gedcom", "--with-changed"])) == "usage"
    assert error(cli(["export", "gedcom", "--changed-since", "2026-12-01"])) == "usage"
    assert error(cli([*DIFF, "--changed-since", "1. 12. 2026"])) == "usage"
    assert error(cli(["export", "gedcom", "--diff", "os-0001"])) == "usage"
    assert error(cli(["export", "gedcom", "--diff", "zd-0099"])) == "not_found"
    assert error(cli(["export", "gedcom", "--diff", "zd-0002"])) == "not_a_family_tree"
    assert error(cli([*DIFF, "--target", "ftb", "--version", "7"])) == "usage"
    assert not (root / "pracovni").exists()
    (root / "web").mkdir()
    (root / "pracovni").symlink_to(root / "web")
    assert error(cli(DIFF)) == "forbidden_path"
    assert list((root / "web").iterdir()) == []


def test_cli_nobody_identified(cli: Cli, project: Project) -> None:
    root = project(without=tuple(f"zt-{n:04}" for n in range(1, 7)))
    r = cli(DIFF)
    assert error(r) == "nobody_identified"
    assert "compare zd-0001" in json.loads(r.stdout)["hint"]
    assert not (root / "pracovni").exists()


def test_cli_nothing_new(cli: Cli, project: Project) -> None:
    project(without=("os-0010", "os-0011", "vz-000006", "vz-000007", *(f"tv-{n:06}" for n in (100, 101, 110, 111))))
    out = json.loads(cli(DIFF).stdout)
    assert out["persons"] == 0 and any("nikdo není" in w for w in out["warnings"])


def test_cli_warns_when_git_may_take_the_report(cli: Cli, project: Project) -> None:
    root = project()
    init_repo(root)
    assert not any("gitignore" in w for w in json.loads(cli(DIFF).stdout)["warnings"])
    (root / ".gitignore").write_text(".rodokmen/\n", encoding="utf-8")
    warnings = json.loads(cli([*DIFF, "--overwrite"]).stdout)["warnings"]
    assert any("rozdil_zmeny.md" in w and "gitignore" in w for w in warnings)


def test_plain_export_has_no_diff(cli: Cli, project: Project) -> None:
    root = project()
    assert json.loads(cli(["export", "gedcom", "--no-media"]).stdout)["diff"] is None
    assert [p.name for p in (root / "pracovni").iterdir()] == ["rodokmen.ged"]
