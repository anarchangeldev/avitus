from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from rodokmen.model.base import evolve
from rodokmen.model.enums import RecordState
from rodokmen.model.kinds import EntityKind, decode_entity, encode_entity
from rodokmen.model.sources import ImportCounts, ImportRun, Record, Source
from tests.factories import record, source

GOLDEN = Path(__file__).parent.parent / "data" / "golden"


def _counts() -> ImportCounts:
    return ImportCounts(
        records_new=3, records_updated=1, records_unchanged=2, records_removed=0, personas_new=4, surnames_new=1
    )


def _run(sha256: str = "a" * 64) -> ImportRun:
    at = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
    return ImportRun(at=at, file="dokumenty/strom.ged", sha256=sha256, format="gedcom-5.5.1", counts=_counts())


@pytest.mark.parametrize("kind", [EntityKind.RECORD, EntityKind.SOURCE])
def test_new_fields_leave_old_files_byte_stable(kind: EntityKind) -> None:
    data = (GOLDEN / f"{kind.value}.json").read_bytes()
    entity = decode_entity(kind, data)
    assert isinstance(entity, Record | Source)
    assert encode_entity(entity) == data
    assert b'"state"' not in data and b'"imports"' not in data


def test_record_state_round_trip() -> None:
    old = record("ci-000001", "zd-0001")
    assert old.state is RecordState.CURRENT
    removed = evolve(old, state=RecordState.REMOVED_IN_SOURCE)
    data = encode_entity(removed)
    assert b'"state": "removed_in_source"' in data
    assert decode_entity(EntityKind.RECORD, data) == removed


def test_source_imports_round_trip() -> None:
    imported = evolve(source("zd-0001"), imports=(_run(),))
    assert decode_entity(EntityKind.SOURCE, encode_entity(imported)) == imported


@pytest.mark.parametrize("sha256", ["xyz", "a" * 63, "A" * 64])
def test_import_run_rejects_bad_sha256(sha256: str) -> None:
    with pytest.raises(ValidationError):
        _run(sha256)


def test_import_run_needs_time_with_zone() -> None:
    with pytest.raises(ValidationError):
        evolve(_run(), at=datetime(2026, 1, 2, 10, 0))


def test_import_counts_are_not_negative() -> None:
    with pytest.raises(ValidationError):
        evolve(_counts(), records_removed=-1)
