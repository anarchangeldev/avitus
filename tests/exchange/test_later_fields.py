"""The GEDCOM export with the fields and values added later (typy.md ch. 10). All people are invented."""

from datetime import date
from pathlib import Path

from rodokmen.exchange.export.data import load
from rodokmen.exchange.export.events import EventWriter
from rodokmen.exchange.export.options import ExportOptions
from rodokmen.exchange.export.places import PlaceWriter
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.enums import HouseNumberKind, LifeStatus, RecordKind
from rodokmen.model.ids import PersonId
from rodokmen.model.sources import Record
from rodokmen.model.values import PlaceRef
from tests.factories import evidence_chain, person, record
from tests.project import make_project, open_store

TODAY = date(2026, 12, 20)


def written(**ref: object) -> list[tuple[str, str | None]]:
    writer = EventWriter(PlaceWriter({}, house_in_place=False), GedcomVersion.V551)
    nodes = writer.details(place=PlaceRef.model_validate({"original": "Testov"} | ref))
    return [(node.tag, node.value) for node in nodes]


def test_house_number_by_its_kind() -> None:
    assert ("ADDR", "čp. 5") in written(house_number="5")
    assert ("ADDR", "čp. 5") in written(house_number="5", house_number_kind=HouseNumberKind.CONSCRIPTION)
    assert ("ADDR", "č. or. 5") in written(house_number="5", house_number_kind=HouseNumberKind.ORIENTATION)
    assert ("ADDR", "č. 5") in written(house_number="5", house_number_kind=HouseNumberKind.OTHER)


def test_sub_location_is_a_note_not_an_address() -> None:
    nodes = written(sub_location="hrob č. 3")
    assert ("NOTE", "upřesnění místa: hrob č. 3") in nodes
    assert "ADDR" not in [tag for tag, _ in nodes]


def test_note_in_the_margin_of_a_withheld_record_is_withheld(tmp_path: Path) -> None:
    living = evolve(person("os-0001"), life=LifeStatus.LIVING)
    chain = evidence_chain("os-0001")
    shown = next(e for e in chain if isinstance(e, Record))
    first = evolve(record("ci-000901", shown.source, RecordKind.OTHER), annotates=shown.id)
    second = evolve(record("ci-000902", shown.source, RecordKind.OTHER), annotates=first.id)
    project = make_project(tmp_path, living, *chain, first, second)
    with open_store(project) as store:
        data = load(store, ExportOptions(today=TODAY, root=PersonId("os-0001")), born_from=1900)
        assert {shown.id, first.id, second.id} <= set(data.labels)
