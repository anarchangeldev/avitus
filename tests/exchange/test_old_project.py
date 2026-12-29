"""`rodokmen import skill`: a whole project of the original skill moves into an empty one."""

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import Result

from rodokmen.commands.import_skill import ImportSkillOutput
from rodokmen.exchange.old_project import read_old_project, sections
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Couple, EventFact, ParentChild
from rodokmen.model.enums import (
    Certainty,
    FactKind,
    LeadKind,
    LeadState,
    MediaKind,
    NoteKind,
    PersonaRole,
    SearchResult,
)
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Lead, Search
from rodokmen.model.sources import Persona, Record
from rodokmen.project import Project, load_project
from rodokmen.queries.facts import candidate_facts
from rodokmen.storage.store import Store
from tests.exchange.test_tree_end_to_end import family, ged, individual, lived
from tests.factories import person
from tests.project import make_project, open_store

Cli = Callable[[list[str]], Result]

TREE = ged(
    individual(1, "Petr /Vrána/", "M", "1 BIRT", "2 DATE 1980", "1 FAMC @F1@"),
    individual(2, "Karel /Vrána/", "M", *lived(1850, 1910), "1 FAMC @F2@"),
    individual(3, "Marie /Králová/", "F", *lived(1855, 1911)),
    individual(4, "Jan /Vrána/", "M", *lived(1820, 1890)),
    individual(5, "Anna /Malá/", "F", *lived(1825, 1880)),
    family(1, 2, 3, 1880, 1),
    family(2, 4, 5, 1848, 2),
)
PEOPLE = """
P = {
    1: dict(n="Petr Vrána", y="* 1980", st="fam"),
    2: dict(n="Karel Vrána", y="1850–1910", st="doc", f=["truhlář v Horní Lhotě"], r=["krest_karel", "svatba"],
            note="Vyprávěl o něm děda."),
    3: dict(n="Marie Králová", y="1855–1911", st="prob", r=["svatba"]),
    4: dict(n="Jan Vrána", y="1820–1890", st="doc", r=["krest_karel", "chybi"]),
    5: dict(n="Anna Malá", y="1825–1880", st="doc", r=["krest_karel"]),
    6: dict(n="otec neuveden", st="unk"),
}
SAME = {9: 4}
LINES = {4: ("Vránové", "Truhláři z Horní Lhoty.")}
SIDE = [dict(k=9, n="Josef Vrána", t="bratr", r=["krest_karel"])]
ISSUES = [("Kde se narodil Jan?", "Zatím nevíme."), ("Kdo byla Anna?", "Vyřešeno: dcera mlynáře.")]
HYPOTEZY = [dict(rod=4, nadpis="Mlýn", text="Snad měli mlýn.", polozky=[("dům 3", "gruntovní kniha")], zaznamy=[])]
"""
TOOL = """
import sys, pathlib
out = sys.argv[sys.argv.index("--vystup") + 1]
pathlib.Path(out).write_bytes((pathlib.Path(__file__).parent / "strom.ged").read_bytes())
"""
RECORDS = [
    {"klic": "krest_karel", "svazek": "kniha 5", "snimek": "12", "druh": "N", "datum": "3. 5. 1850",
     "nazev": "Křest Karla", "shrnuti": "Otec Jan, matka Anna.", "odkaz": "https://archiv.example/5/12"},
    {"klic": "svatba", "svazek": "kniha 6", "snimek": None, "druh": "O", "datum": "7. 2. 1880", "nazev": "Svatba"},
]  # fmt: skip
DIARY = """
| # | datum | zdroj | rozsah | hledáno | výsledek | citace |
|---|---|---|---|---|---|---|
| 1 | 2026-05-01 | kniha 5 | 1849–1851 | křest Karla | Nalezen. | krest_karel |
| 2 | 2. 5. 2026 | kniha 7 | 1820 | křest Jana | Nenalezen. | — |
| rozbitý řádek |
"""


@pytest.fixture
def old(tmp_path: Path) -> Path:
    folder = tmp_path / "stary"
    data = {
        "zaznamy": RECORDS,
        "svazky": {
            "kniha 5": {"archiv": "Archiv Zkušební", "svazek": "Křty 1840–1860", "url": "https://archiv.example/5"}
        },
        "prepisy": {"krest_karel": {"orig": "Karl {der} Sohn", "cs": "Karel, syn"}},
        "zvyrazneni": {"krest_karel": {"boxes": [[0.1, 0.1, 0.5, 0.5]]}},
        "mista": {"Horní Lhota": {"osm": "Horní Lhota, 123 45, Česko", "lat": 50.1, "lon": 15.2}},
        "dokumenty": [{"img": "portret_jan", "popis": "Jan v neděli", "osoby": [4]}],
        "web": {
            "nazev": "Rodokmen Vránových",
            "prihlaseni": {"odpoved": "tajneheslo"},
            "uvod": {"odstavce": ["Vítej."]},
        },
    }
    for sub in ("data", "tools", "vyrezy", "zdroje"):
        (folder / sub).mkdir(parents=True)
    for name, content in data.items():
        (folder / "data" / f"{name}.json").write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    texts = {
        "data/osoby.py": PEOPLE,
        "data/research_log.md": DIARY,
        "data/zajimavosti.md": "## Truhlář\n[Karel](/osoba/karel-vrana-1850/) a [nikdo](/osoba/nikdo/).\n",
        "data/archivni_dotazy.md": "## Matrika 1920\nNapsat na úřad.\n",
        "data/udaje_od_rodiny.md": "# Údaje\n\nDěda vyprávěl.\n",
        "tools/ged_export.py": TOOL,
        "tools/strom.ged": TREE,
    }
    for name, text in texts.items():
        (folder / name).write_text(text, encoding="utf-8")
    Image.new("RGB", (40, 30), "white").save(folder / "vyrezy" / "krest_karel.jpg")
    Image.new("RGB", (400, 300), "grey").save(folder / "zdroje" / "krest_karel.jpg")
    Image.new("RGB", (50, 60), "black").save(folder / "vyrezy" / "portret_jan.jpg")
    return folder


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    project = make_project(tmp_path / "novy")
    monkeypatch.chdir(project.root)
    return project


@pytest.fixture
def moved(cli: Cli, project: Project, old: Path) -> ImportSkillOutput:
    r = cli(["import", "skill", str(old)])
    assert r.exit_code == 0, r.stdout
    return ImportSkillOutput.model_validate_json(r.stdout)


@pytest.fixture
def store(moved: ImportSkillOutput, project: Project) -> Iterator[Store]:
    with open_store(project) as store:
        yield store


def record(store: Store, key: str) -> Record:
    found = [r for r in store.iter(EntityKind.RECORD) if isinstance(r, Record) and r.locator.external_ref == key]
    return found[0]


def test_everything_is_counted(moved: ImportSkillOutput) -> None:
    counts = {m.what: (m.old, m.new) for m in moved.moved}
    assert counts.pop("řádky deníku") == (3, 2)
    assert all(before == after for before, after in counts.values())
    assert (counts["osoby"], counts["zápisy"], counts["vazby osoba–zápis"]) == ((5, 5), (2, 2), (5, 5))


def test_what_is_lost_is_said(moved: ImportSkillOutput) -> None:
    lost = "\n".join(moved.lost)
    assert "Jan Vrána: zápis chybi" in lost
    assert "rozbitý řádek" in lost
    assert "/osoba/nikdo/" in lost
    assert "svazek „kniha 6“" in lost


def test_a_record_keeps_its_texts_and_pictures(store: Store) -> None:
    found = record(store, "krest_karel")
    assert (found.title, found.summary, found.locator.frame) == ("Křest Karla", "Otec Jan, matka Anna.", "12")
    assert found.url == "https://archiv.example/5/12"
    assert found.transcript is not None and found.transcript.czech == "Karel, syn"
    crop, frame = (store.get_as(MediaFile, m) for m in found.media)
    assert (crop.kind, frame.kind, frame.derived_from) == (MediaKind.CROP, MediaKind.FRAME, crop.id)
    assert Image.open(store.root / crop.path).width == 400  # the full resolution has precedence


def test_who_is_who_in_a_baptism(store: Store) -> None:
    baptism = record(store, "krest_karel").id
    roles = [p.role for p in store.iter(EntityKind.PERSONA) if isinstance(p, Persona) and p.record == baptism]
    assert sorted(roles) == sorted([PersonaRole.CHILD, PersonaRole.FATHER, PersonaRole.MOTHER])


def test_only_what_a_record_is_about_is_documented(store: Store) -> None:
    def certainty(who: str, kind: FactKind) -> Certainty:
        (fact,) = (f for f in candidate_facts(store, PersonId(who), kind) if isinstance(f, EventFact))
        return fact.certainty

    assert certainty("os-0002", FactKind.BIRTH) is Certainty.DOCUMENTED
    assert certainty("os-0002", FactKind.DEATH) is Certainty.PROBABLE  # no record of the death
    assert certainty("os-0003", FactKind.BIRTH) is Certainty.PROBABLE
    assert certainty("os-0001", FactKind.BIRTH) is Certainty.FAMILY
    links = {
        (x.parent, x.child): x.certainty for x in store.iter(EntityKind.PARENT_CHILD) if isinstance(x, ParentChild)
    }
    assert links[PersonId("os-0004"), PersonId("os-0002")] is Certainty.DOCUMENTED
    assert links[PersonId("os-0002"), PersonId("os-0001")] is Certainty.FAMILY
    weddings = {frozenset(c.partners): c for c in store.iter(EntityKind.COUPLE) if isinstance(c, Couple)}
    couple = weddings[frozenset((PersonId("os-0002"), PersonId("os-0003")))]
    assert couple.certainty is Certainty.PROBABLE and couple.events[0].evidence  # she is only probable


def test_wording_relatives_leads_diary_and_stories(store: Store) -> None:
    notes = [n for n in store.iter(EntityKind.NOTE) if isinstance(n, Note)]
    assert any("truhlář v Horní Lhotě" in n.text and "stav doc" in n.text for n in notes if n.kind is NoteKind.WORKING)
    assert any("Josef Vrána" in n.text and "{ci-" in n.text and n.about == ("os-0004",) for n in notes)
    leads = {x.title: (x.kind, x.state) for x in store.iter(EntityKind.LEAD) if isinstance(x, Lead)}
    assert leads["Kdo byla Anna?"] == (LeadKind.RESEARCH_QUESTION, LeadState.CONFIRMED)
    assert leads["Mlýn"] == (LeadKind.HYPOTHESIS, LeadState.NEW)
    results = [s.result for s in store.iter(EntityKind.SEARCH) if isinstance(s, Search)]
    assert results == [SearchResult.FOUND, SearchResult.NOT_FOUND]
    (story,) = (a for a in store.iter(EntityKind.ARTICLE) if isinstance(a, Article))
    assert story.text == "{os-0002|Karel} a nikdo."


def test_the_login_stays_behind_and_the_old_project_as_it_was(cli: Cli, project: Project, old: Path) -> None:
    before = {f: f.read_bytes() for f in old.rglob("*") if f.is_file()}
    assert cli(["import", "skill", str(old)]).exit_code == 0
    assert {f: f.read_bytes() for f in old.rglob("*") if f.is_file()} == before
    written = b"".join(f.read_bytes() for f in project.root.rglob("*") if f.is_file())
    assert b"tajneheslo" not in written
    site = load_project(project.root).config.site
    assert site is not None and site.title == "Rodokmen Vránových"


def test_text_output_says_what_to_look_at(cli: Cli, project: Project, old: Path) -> None:
    r = cli(["--text", "import", "skill", str(old)])
    assert "Petr Vrána (os-0001)" in r.stdout and "Není tak, jak to bylo" in r.stdout


@pytest.mark.parametrize(
    ("file", "text", "code"),
    [
        ("data/osoby.py", None, "old_project_missing"),
        ("data/osoby.py", "P = {", "old_project_unreadable"),
        ("data/zaznamy.json", "[{", "old_project_unreadable"),
        ("data/zaznamy.json", "{}x", "old_project_unreadable"),
        ("tools/ged_export.py", None, "old_project_outdated"),
        ("tools/ged_export.py", "raise SystemExit('chyba v datech')", "old_export_failed"),
    ],
)
def test_nothing_is_written_when_the_old_project_is_broken(
    cli: Cli, project: Project, old: Path, file: str, text: str | None, code: str
) -> None:
    if text is None:
        (old / file).unlink()
    else:
        (old / file).write_text(text, encoding="utf-8")
    before = {f for f in project.root.rglob("*") if f.is_file()}
    r = cli(["import", "skill", str(old)])
    assert r.exit_code != 0 and code in r.stdout + r.stderr
    assert not (project.root / "dokumenty" / "stary-projekt").exists()
    assert {f for f in project.root.rglob("*") if f.is_file() and f.suffix == ".json"} <= before


def test_only_into_an_empty_project(cli: Cli, tmp_path: Path, old: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(make_project(tmp_path / "plny", person("os-0001")).root)
    r = cli(["import", "skill", str(old)])
    assert r.exit_code != 0 and "own_not_empty" in r.stdout + r.stderr


def test_an_old_project_with_nothing_but_people(old: Path) -> None:
    for file in (old / "data").iterdir():
        if file.name != "osoby.py":
            file.unlink()
    found = read_old_project(old)
    assert len(found.persons()) == 5 and not found.records and found.story is None


def test_sections() -> None:
    text = "# Nadpis\n\núvod\n\n## A\n1\n\n---\n\n### B\n2\n## Prázdný\n"
    assert [(s.title, s.text) for s in sections(text, intro="Začátek")] == [("Začátek", "úvod"), ("A", "1"), ("B", "2")]
    assert [s.title for s in sections(text)] == ["A", "B"]
