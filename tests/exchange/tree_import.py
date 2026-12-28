"""Shared by the import tests: a project with an invented tree file, one import and what it left on the disk."""

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from rodokmen.exchange.importer import ImportOptions, ImportResult, import_tree
from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.gedcom.tree import GedTree
from rodokmen.model.enums import PersonaRole
from rodokmen.model.ids import RecordId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.project import Project
from rodokmen.storage.store import Store
from tests.project import open_store

GEDCOM = Path(__file__).parents[1] / "data" / "gedcom"
NOW = datetime(2026, 5, 6, 12, 0, tzinfo=UTC)
FIRST = SourceId("zd-0001")


def fixture_text(name: str = "family_551.ged") -> str:
    return (GEDCOM / name).read_text(encoding="utf-8")


def import_text(project: Project, text: str, **options: object) -> ImportResult:
    """Import the text as `dokumenty/strom.ged`; `options` are fields of `ImportOptions`."""
    return import_parsed(project, read_tree(parse(text.encode())), **options)


def import_parsed(project: Project, tree: GedTree, **options: object) -> ImportResult:
    fields = {"file": "dokumenty/strom.ged", "format": "gedcom-5.5.1", "now": NOW}
    sha256 = str(options.pop("sha256", "0" * 64))
    opts = ImportOptions.model_validate(fields | options)
    with open_store(project) as store:
        result = import_tree(store, tree, opts, sha256)
        assert store.integrity() == ()
    return result


def snapshot(project: Project) -> Mapping[str, str]:
    """Path -> sha256 of every data file except the sources (each import adds its run there)."""
    data = project.root / "data"
    files = (f for f in sorted(data.rglob("*")) if f.is_file() and f.parent.name != "source")
    return {f.relative_to(data).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def all_records(store: Store) -> dict[str, Record]:
    """By the xref in the tree."""
    found = [e for e in store.iter(EntityKind.RECORD) if isinstance(e, Record)]
    return {r.locator.external_ref: r for r in found if r.locator.external_ref is not None}


def all_personas(store: Store) -> dict[tuple[str, PersonaRole], Persona]:
    """By the xref of the record and the role."""
    refs: dict[RecordId, str] = {r.id: ref for ref, r in all_records(store).items()}
    found = [e for e in store.iter(EntityKind.PERSONA) if isinstance(e, Persona)]
    return {(refs[p.record], p.role): p for p in found if p.record in refs}
