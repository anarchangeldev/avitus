"""Import, compare, adopt and export over a copy of the converted project: skipped unless `RODOKMEN_REAL` names it.

`RODOKMEN_REAL=…/projekt RODOKMEN_REAL_TREE=…/strom.ged uv run pytest -s tests/exchange/test_real_export.py`

Both are only read. Prints counts and IDs, never a name, a date or a place.
"""

import os
import shutil
import time
from collections import Counter
from collections.abc import Iterator, Set
from datetime import date
from pathlib import Path
from typing import NamedTuple

import pytest

from rodokmen.commands.compare import CompareOutput, run_compare
from rodokmen.commands.export_gedcom import run_export_gedcom
from rodokmen.commands.import_tree import run_import_gedcom
from rodokmen.exchange.adopt import AdoptSourceResult, adopt_source
from rodokmen.exchange.compare import DEFAULT_MARGIN
from rodokmen.exchange.export.build import ExportBuild, build_export
from rodokmen.exchange.export.data import ExportData, load
from rodokmen.exchange.export.options import ExportOptions, ExportTarget
from rodokmen.exchange.export.withheld import NameFinder, full_names
from rodokmen.gedcom.dates import format_date
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import AttributeFact, EventFact, Identification, NameFact
from rodokmen.model.enums import IdentificationState, PersonaRole, RecordKind
from rodokmen.model.ids import PersonaId, PersonId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.project import Project, ensure_uid_namespace, init_project, load_project
from rodokmen.storage.store import Store
from tests.exchange.tree_import import snapshot
from tests.project import open_store

ENV, TREE_ENV = "RODOKMEN_REAL", "RODOKMEN_REAL_TREE"
pytestmark = pytest.mark.skipif(
    not (os.environ.get(ENV) and os.environ.get(TREE_ENV)), reason=f"{ENV} a {TREE_ENV} nejsou nastavené"
)

TODAY = date.today()
FORMS = [(GedcomVersion.V551, ExportTarget.GENERIC), (GedcomVersion.V551, ExportTarget.FTB)]
FORMS.append((GedcomVersion.V7, ExportTarget.GENERIC))
# what the record of a private person may have; the name is only a label
BARE = {"NAME", "SEX", "RESN", "FAMC", "FAMS", "RIN", "REFN", "UID", "_UID"}

type AnyFact = NameFact | EventFact | AttributeFact


class Real(NamedTuple):
    project: Project
    source: SourceId  # the tree the conversion knows


def _copy(root: Path) -> Project:
    shutil.copytree(Path(os.environ[ENV]).expanduser(), root, ignore=shutil.ignore_patterns(".git", ".rodokmen"))
    (root / "dokumenty").mkdir(exist_ok=True)
    shutil.copyfile(Path(os.environ[TREE_ENV]).expanduser(), root / "dokumenty" / "strom.ged")
    return ensure_uid_namespace(load_project(root))[0]


@pytest.fixture(scope="module")
def real(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Real]:
    """The tree imported into the source the conversion made for it."""
    root = tmp_path_factory.mktemp("real") / "p"
    try:
        project = _copy(root)
        source = _tree_source(project)
        run_import_gedcom(root, root / "dokumenty" / "strom.ged", source=source)
        yield Real(project, source)
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
def loaded(real: Real) -> ExportData:
    with open_store(real.project) as store:
        return load(store, ExportOptions(today=TODAY), born_from=real.project.config.privacy_born_from)


def _records(store: Store) -> Iterator[Record]:
    return (e for e in store.iter(EntityKind.RECORD) if isinstance(e, Record))


def _tree_source(project: Project) -> SourceId:
    """The source with the most records of tree individuals."""
    with open_store(project) as store:
        people = (r.source for r in _records(store) if r.kind is RecordKind.FAMILY_TREE_PERSON)
        ((source, _),) = Counter(people).most_common(1)
    return source


def _facts(store: Store) -> dict[PersonId, list[AnyFact]]:
    """Of everybody, also the disproved ones."""
    out: dict[PersonId, list[AnyFact]] = {}
    for f in store.iter(EntityKind.FACT):
        if isinstance(f, NameFact | EventFact | AttributeFact):
            out.setdefault(f.person, []).append(f)
    return out


def _walk(node: GedNode) -> Iterator[GedNode]:
    yield node
    for child in node.children:
        yield from _walk(child)


def _build(real: Real, version: GedcomVersion, target: ExportTarget, diff: SourceId | None = None) -> ExportBuild:
    with open_store(real.project) as store:
        start = time.perf_counter()
        build = build_export(store, ExportOptions(today=TODAY, version=version, target=target, diff=diff))
        print(f"\nexport {version.value} {target.value}: {time.perf_counter() - start:.1f} s, {build.stats}")
        used = {*build.missing, *build.media.values()}  # the copy of the project has no pictures
        files = (m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile) and m.path in used)
        print(f"obrázky ({len(used)}): {dict(Counter(m.kind.value for m in files))}")
        print("\n".join(w for w in build.warnings if "ontakty" in w or "--with-scans" in w))
    return build


# --- compare and adopt ---


def test_compare_proposes_only_the_right_people(tmp_path: Path) -> None:
    """The same tree once more as a new source, so nobody is identified: what is proposed must be what the family
    accepted in the source of the conversion."""
    project = _copy(tmp_path / "p")
    new = run_import_gedcom(project.root, project.root / "dokumenty" / "strom.ged", title="Znovu").source
    start = time.perf_counter()
    found: CompareOutput = run_compare(project.root, new, DEFAULT_MARGIN, True)
    accepted = _accepted_by_number(project, new)
    wrong = [p.id for p in found.proposed.items if accepted.get(p.persona, p.person.id) != p.person.id]
    print(
        f"\ncompare {time.perf_counter() - start:.1f} s: navrženo {len(found.proposed.items)}, nejednoznačných "
        f"{len(found.ambiguous.items)}, bez protějšku {found.unmatched}, špatně {len(wrong)}"
    )
    assert found.proposed.items and not wrong


def _accepted_by_number(project: Project, new: SourceId) -> dict[PersonaId, PersonId]:
    """Persona of `new` -> who the family says it is, by its number and role in the other source of the same tree."""
    with open_store(project) as store:
        records = {r.id: r for r in _records(store) if r.locator.external_ref is not None}
        personas = [p for p in store.iter(EntityKind.PERSONA) if isinstance(p, Persona) and p.record in records]
        links = [i for i in store.iter(EntityKind.IDENTIFICATION) if isinstance(i, Identification)]
    person_of = {i.persona: i.person for i in links if i.state is IdentificationState.ACCEPTED}
    known = {
        (records[p.record].locator.external_ref, p.role): person_of[p.id]
        for p in personas
        if records[p.record].source != new and p.id in person_of
    }
    keys = {p.id: (records[p.record].locator.external_ref, p.role) for p in personas if records[p.record].source == new}
    return {id: known[key] for id, key in keys.items() if key in known}


def test_adopt_twice(tmp_path: Path) -> None:
    project = _copy(tmp_path / "p")
    source = _tree_source(project)
    run_import_gedcom(project.root, project.root / "dokumenty" / "strom.ged", source=source)
    first, between = _adopt(project, source), snapshot(project)
    second = _adopt(project, source)
    assert first.failed == () and first.identifications == second.identifications
    assert (second.facts_new, second.relations_new, second.evidence_added) == (0, 0, 0)
    assert snapshot(project) == between


def _adopt(project: Project, source: SourceId) -> AdoptSourceResult:
    with open_store(project) as store:
        start = time.perf_counter()
        r = adopt_source(store, source)
        assert store.integrity() == ()
    print(
        f"\nadopt {time.perf_counter() - start:.1f} s: {r.identifications} ztotožnění, faktů {r.facts_new}, vztahů "
        f"{r.relations_new}, dokladů {r.evidence_added}, vynecháno {len(r.skipped)}, neprošlo {len(r.failed)}"
    )
    return r


# --- export ---


def test_privacy_counts(loaded: ExportData) -> None:
    print(f"\ntřídy: {dict(Counter(c.name for c in loaded.privacy.values()))}")
    print(f"zápisy: {dict(Counter(loaded.access(r).name for r in loaded.records))}")
    print(f"zakryté prameny {len(loaded.named_sources)}, obrázky {len(loaded.hidden_media)}")
    print(f"páry se zatajeným partnerem {len(loaded.withheld_partner)}")
    assert len(loaded.privacy) == len(loaded.everyone)


@pytest.mark.parametrize(("version", "target"), FORMS)
def test_export_is_whole_and_tells_nothing_private(
    real: Real, loaded: ExportData, version: GedcomVersion, target: ExportTarget
) -> None:
    build = _build(real, version, target)
    people = {r.xref: r for r in build.records if r.tag == "INDI"}
    private = {p for p in loaded.everyone if not loaded.is_public(p)}
    assert len(people) == build.stats.persons == len(loaded.everyone)
    assert build.stats.living + build.stats.protected == len(private)
    assert _dangling(build) == set()
    for p in private:
        assert {c.tag for c in people[f"@I{p.number}@"].children} <= BARE, p
    _assert_private(build, real, loaded, private)


def _dangling(build: ExportBuild) -> set[str]:
    xrefs = {r.xref for r in build.records}
    values = {(n.tag, n.value) for r in build.records for n in _walk(r) if n.value and n.value.startswith("@")}
    return {v for tag, v in values if tag in {"HUSB", "WIFE", "CHIL", "FAMC", "FAMS", "SOUR"} and v and v not in xrefs}


def _assert_private(build: ExportBuild, real: Real, data: ExportData, private: Set[PersonId]) -> None:
    """No full name and no whole date of a private person, except of what a public one has too (a namesake)."""
    with open_store(real.project) as store:
        facts = _facts(store)
    people = data.everyone

    def names(of: Set[PersonId]) -> set[str]:
        return set(full_names([people[p] for p in of], facts))

    def days(of: Set[PersonId]) -> set[str]:
        dates = (f.value.date for p in of for f in facts.get(p, ()) if not isinstance(f, NameFact))
        whole = (d for d in dates if d is not None and d.start is not None and d.start.day is not None)
        return {format_date(d, build.opts.version)[0] for d in whole}

    public = people.keys() - private
    shared = NameFinder(names(public))
    theirs = [n for n in names(private) if not shared.found_in(n)]
    finder = NameFinder(theirs)
    their_days = days(private) - days(public)
    texts = [(r.xref, n.tag, n.value) for r in build.records for n in _walk(r) if n.value]
    named = {(xref, tag) for xref, tag, text in texts if finder.found_in(text)}
    dated = {(xref, tag) for xref, tag, text in texts if tag == "DATE" and text in their_days}
    print(f"jména soukromých {len(names(private))}, z toho i veřejných {len(names(private)) - len(theirs)}")
    assert (named, dated) == (set(), set())


def test_version_7_comes_back_whole(real: Real, tmp_path: Path) -> None:
    out = tmp_path / "v7.ged"
    done = run_export_gedcom(real.project.root, today=TODAY, version="7", with_media=False, out=out)
    init_project(tmp_path / "empty", "Zpět")
    empty = load_project(tmp_path / "empty")
    (empty.root / "dokumenty").mkdir(exist_ok=True)
    shutil.copyfile(out, empty.root / "dokumenty" / "strom.ged")
    run_import_gedcom(empty.root, empty.root / "dokumenty" / "strom.ged", title="Zpět")
    families = sum(line.endswith(" FAM") for line in out.read_text(encoding="utf-8").splitlines())
    with open_store(empty) as store:
        kinds = Counter(r.kind for r in _records(store))
        main = [p for p in store.iter(EntityKind.PERSONA) if isinstance(p, Persona) and p.role is PersonaRole.PRINCIPAL]
        assert store.integrity() == ()
    print(f"\nzpět z verze 7: {dict(kinds)}")
    assert kinds[RecordKind.FAMILY_TREE_PERSON] == len(main) == done.persons
    assert kinds[RecordKind.FAMILY_TREE_FAMILY] == families


def test_diff_export(real: Real, loaded: ExportData) -> None:
    build = _build(real, GedcomVersion.V551, ExportTarget.FTB, real.source)
    assert build.diff is not None
    c = build.diff.classes
    print({name: len(getattr(c, name)) for name in type(c).model_fields if name != "counted_since"})
    print(f"změny od {c.counted_since}, bez vazby {len(build.diff.unlinked)}, kandidáti {len(build.diff.candidates)}")
    assert c.in_tree.keys().isdisjoint(c.new)
    assert c.in_tree.keys() | {*c.new} == {*loaded.everyone}
    assert {*c.anchors, *c.changed} <= c.in_tree.keys()
    assert build.stats.persons == len(c.new) + len(c.anchors)
    assert _dangling(build) == set()
