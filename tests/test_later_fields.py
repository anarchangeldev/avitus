"""Fields and values added after the first design (typy.md ch. 10): optional, so today's files stay byte for byte."""

from enum import StrEnum
from pathlib import Path

import pytest
from pydantic import ValidationError

from rodokmen import labels
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile, Place, PlaceName
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import (
    HouseNumberKind,
    MediaKind,
    PersonaRole,
    PlaceKind,
    PlaceNameKind,
    RecordKind,
    Restriction,
    SourceKind,
)
from rodokmen.model.ids import MediaId, PlaceId, RecordId
from rodokmen.model.kinds import EntityKind, decode_entity, encode_entity
from rodokmen.model.sources import Record, Source, SourcePlace
from rodokmen.model.values import PlaceRef
from rodokmen.rules.integrity import check_integrity
from tests.factories import attr, index_of, note, place, record, source

_NEW = ("house_number_kind", "sub_location", "fond", "inventory_number", "place_periods", "annotates")


@pytest.mark.parametrize(
    "enum",
    (SourceKind, RecordKind, PersonaRole, PlaceKind, PlaceNameKind, HouseNumberKind),
    ids=lambda e: e.__name__,
)
def test_every_value_has_a_czech_word(enum: type[StrEnum]) -> None:
    assert enum in labels.MAPPED
    for member in enum:
        assert labels.label(member).strip()


def test_unfilled_fields_are_not_written() -> None:
    entities = (
        (EntityKind.RECORD, Record(id=RecordId("ci-000001"), source=source("zd-0001").id, kind=RecordKind.BIRTH,
                                   place=PlaceRef(house_number="3"), attribution=attr())),
        (EntityKind.SOURCE, source("zd-0001")),
        (EntityKind.PLACE, place("mi-0001")),
    )  # fmt: skip
    for kind, entity in entities:
        written = encode_entity(entity)
        assert not any(f'"{name}"'.encode() in written for name in _NEW)
        assert b'"kind": null' not in written
        assert encode_entity(decode_entity(kind, written)) == written


def test_new_fields_survive_the_file() -> None:
    town = Source.model_validate(
        source("zd-0001").model_dump()
        | {
            "fond": "Velkostatek",
            "inventory_number": "12",
            "places": ("mi-0001",),
            "place_periods": (SourcePlace(place=PlaceId("mi-0001"), period=_until(1850)),),
        }
    )
    assert decode_entity(EntityKind.SOURCE, encode_entity(town)) == town


def test_period_only_of_a_place_the_source_covers() -> None:
    with pytest.raises(ValidationError, match="places"):
        Source.model_validate(
            source("zd-0001").model_dump()
            | {"place_periods": (SourcePlace(place=PlaceId("mi-0001"), period=_until(1850)),)}
        )


def test_house_number_kind_needs_a_number() -> None:
    with pytest.raises(ValidationError, match="house_number"):
        PlaceRef(original="Testov", house_number_kind=HouseNumberKind.ORIENTATION)


@pytest.mark.parametrize(
    ("kind", "written"),
    (
        (None, "č. 5"),
        (HouseNumberKind.CONSCRIPTION, "čp. 5"),
        (HouseNumberKind.ORIENTATION, "č. or. 5"),
        (HouseNumberKind.OTHER, "č. 5"),
    ),
)
def test_house_number_in_words(kind: HouseNumberKind | None, written: str) -> None:
    ref = PlaceRef(house_number="5", house_number_kind=kind, sub_location="hrob č. 3")
    assert ref.house_text() == written


def _named(*names: tuple[str, PlaceNameKind | None, Period | None]) -> Place:
    return Place(
        id=PlaceId("mi-0001"),
        kind=PlaceKind.VILLAGE,
        names=tuple(PlaceName(text=t, kind=k, period=p) for t, k, p in names),
        attribution=attr(),
    )


def test_current_name_of_a_place() -> None:
    german, official = PlaceNameKind.GERMAN, PlaceNameKind.OFFICIAL
    assert _named(("A", None, None), ("B", None, None)).current_name == "A"
    assert _named(("A", None, None), ("B", german, None)).current_name == "A"
    assert _named(("A", german, None), ("B", None, None)).current_name == "B"
    assert _named(("A", None, None), ("B", official, None)).current_name == "B"
    assert _named(("A", official, _until(1900)), ("B", None, None)).current_name == "B"
    assert _named(("A", german, None)).current_name == "A"


def test_record_cannot_annotate_itself() -> None:
    with pytest.raises(ValidationError, match="annotates"):
        Record.model_validate(record("ci-000001", "zd-0001").model_dump() | {"annotates": "ci-000001"})


def test_annotated_record_must_exist(tmp_path: Path) -> None:
    noted = Record.model_validate(record("ci-000001", "zd-0001").model_dump() | {"annotates": "ci-000009"})
    found = check_integrity(index_of(tmp_path, source("zd-0001"), noted))
    assert [(v.rule, v.ids) for v in found] == [("missing_ref", ("ci-000001", "ci-000009"))]


def _until(year: int) -> Period:
    return Period(end=GenDate(original=str(year), start=PartialDate(year=year)))


def test_restriction_of_a_file_and_a_note_is_written_only_when_there_is_one() -> None:
    file = MediaFile(
        id=MediaId("so-000001"), kind=MediaKind.PHOTO, path="dokumenty/a.jpg", sha256="a" * 64, size=1,
        mime="image/jpeg", attribution=attr(),
    )  # fmt: skip
    for kind, entity in ((EntityKind.MEDIA, file), (EntityKind.NOTE, note("po-0001", "Text."))):
        assert b"restriction" not in encode_entity(entity)
        closed = evolve(entity, restriction=Restriction.CONFIDENTIAL)
        assert decode_entity(kind, encode_entity(closed)) == closed
