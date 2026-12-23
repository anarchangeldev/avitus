"""Repeated import of the real tree into a copy of the converted project: skipped unless `RODOKMEN_REAL` names it.

`RODOKMEN_REAL=…/projekt RODOKMEN_REAL_TREE=…/strom.ged uv run pytest -s tests/exchange/test_real_tree.py`

Both are only read. Prints counts, never a name or a date.
"""

import json
import os
import re
import shutil
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest

from rodokmen.commands.import_tree import ImportOutput, run_import_gedcom
from rodokmen.model.enums import PersonaRole, RecordKind
from rodokmen.model.ids import RecordId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.project import Project, load_project
from tests.exchange.tree_import import snapshot
from tests.project import open_store

ENV, TREE_ENV = "RODOKMEN_REAL", "RODOKMEN_REAL_TREE"
pytestmark = pytest.mark.skipif(
    not (os.environ.get(ENV) and os.environ.get(TREE_ENV)), reason=f"{ENV} a {TREE_ENV} nejsou nastavené"
)

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.\w+")


class State(NamedTuple):
    files: dict[str, str]
    records: dict[RecordId, Record]
    personas: dict[str, Persona]


class Runs(NamedTuple):
    project: Project
    tree: Path
    before: State
    first: ImportOutput
    between: State
    second: ImportOutput
    after: State


def _state(project: Project, source: str) -> State:
    with open_store(project) as store:
        assert store.integrity() == ()
        found = [r for r in store.iter(EntityKind.RECORD) if isinstance(r, Record) and r.source == source]
        records = {r.id: r for r in found}
        personas = [p for p in store.iter(EntityKind.PERSONA) if isinstance(p, Persona) and p.record in records]
    return State(dict(snapshot(project)), records, {str(p.id): p for p in personas})


def _tree_source(project: Project) -> str:
    """The source with the most records of tree individuals."""
    with open_store(project) as store:
        records = (r for r in store.iter(EntityKind.RECORD) if isinstance(r, Record))
        ((source, _),) = Counter(str(r.source) for r in records if r.kind is RecordKind.FAMILY_TREE_PERSON).most_common(
            1
        )
    return source


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Runs]:
    root = tmp_path_factory.mktemp("real") / "p"
    try:
        shutil.copytree(Path(os.environ[ENV]).expanduser(), root, ignore=shutil.ignore_patterns(".git", ".rodokmen"))
        (root / "dokumenty").mkdir(exist_ok=True)
        tree = root / "dokumenty" / "strom.ged"
        shutil.copyfile(Path(os.environ[TREE_ENV]).expanduser(), tree)
        project = load_project(root)
        source = _tree_source(project)
        before = _state(project, source)
        start = time.perf_counter()
        first = run_import_gedcom(root, tree, source=source)
        between = _state(project, source)
        middle = time.perf_counter()
        second = run_import_gedcom(root, tree, source=source)
        print(f"\nbehy: {middle - start:.1f} s, {time.perf_counter() - middle:.1f} s")
        yield Runs(project, tree, before, first, between, second, _state(project, source))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_counts(runs: Runs) -> None:
    text = runs.tree.read_text(encoding="utf-8", errors="replace")
    people, families = (len(re.findall(rf"^0 @[^@]+@ {tag}\b", text, re.M)) for tag in ("INDI", "FAM"))
    renamed = [i for i, p in runs.before.personas.items() if runs.between.personas[i].names != p.names]
    print(f"ve stromu {people} INDI, {families} FAM; před importem {len(runs.before.records)} zápisů stromu,")
    print(f"{len(runs.before.personas)} person; první běh {json.dumps(runs.first.counts.model_dump())}")
    print(f"druhý běh {json.dumps(runs.second.counts.model_dump())}; přejmenovaných person {len(renamed)}")
    print(f"vynecháno {json.dumps(dict(runs.first.dropped))}; žijících {runs.first.living_reduced}")
    print(f"hlášky: {[re.sub(r': .*', '', w) for w in runs.first.warnings]}")
    print(f"role: {Counter(p.role.value for p in runs.between.personas.values())}")
    assert renamed == []
    assert runs.first.counts.records_new + runs.first.counts.records_updated <= people + families


def test_known_numbers_get_no_second_record(runs: Runs) -> None:
    before = {r.locator.external_ref for r in runs.before.records.values()}
    new = [r for id, r in runs.between.records.items() if id not in runs.before.records]
    assert len(new) == runs.first.counts.records_new
    assert not before & {r.locator.external_ref for r in new}


def test_personas_of_the_conversion_got_details(runs: Runs) -> None:
    known = [p for p in runs.before.personas.values() if p.role is PersonaRole.PRINCIPAL]
    detailed = sum(bool(runs.between.personas[str(p.id)].details) for p in known)
    print(f"\nhlavní persony převodu: {len(known)}, s údaji po importu: {detailed}")
    assert detailed > 0 or not known


def test_conclusions_untouched(runs: Runs) -> None:
    kinds = ("identification/", "fact/", "person/", "parent_child/", "couple/")
    before, after = ({p: sha for p, sha in s.files.items() if p.startswith(kinds)} for s in (runs.before, runs.after))
    assert before and before == after


def test_second_run_changes_nothing(runs: Runs) -> None:
    assert runs.between.files == runs.after.files


def test_no_email_of_the_tree_in_the_data(runs: Runs) -> None:
    emails = set(EMAIL.findall(runs.tree.read_text(encoding="utf-8", errors="replace").replace("@@", "@")))
    data = runs.project.root / "data"
    changed = [p for p, sha in runs.after.files.items() if runs.before.files.get(p) != sha]
    texts = [(data / p).read_text(encoding="utf-8") for p in changed]
    print(f"\ne-mailů ve stromu {len(emails)}, změněných souborů {len(changed)}")
    assert not any(email in text for text in texts for email in emails)
