import pytest
from pydantic import TypeAdapter, ValidationError

from rodokmen.model.base import evolve
from rodokmen.model.enums import CoordsSource, DetailKind, NameKind, ParentKind, PersonaRelKind, Sex
from rodokmen.model.ids import PersonaId, PersonId, SurnameId
from rodokmen.model.kinds import EntityKind, decode_entity, encode_entity
from rodokmen.model.sets import IdSet, StrSet
from rodokmen.model.values import (
    AgeDetail,
    Coords,
    EvidenceRef,
    PersonaDetail,
    PersonaName,
    PersonaRelation,
    PersonName,
    PlaceRef,
    Region,
    SexDetail,
)
from tests.factories import persona


def test_id_set_sorted_unique():
    ta = TypeAdapter(IdSet[PersonId])
    assert ta.validate_python(("os-0010", "os-0002", "os-0010")) == (PersonId("os-0002"), PersonId("os-0010"))


def test_id_set_numeric_order():
    ta = TypeAdapter(IdSet[PersonId])
    assert ta.validate_python(("os-10000", "os-0999")) == (PersonId("os-0999"), PersonId("os-10000"))


def test_str_set_sorted_unique():
    assert TypeAdapter(StrSet).validate_python(("b", "a", "b")) == ("a", "b")


def test_coords_rounded():
    assert Coords(lat=49.12345678, lon=16.1, source=CoordsSource.OSM).lat == 49.123457


def test_persona_name_k1_k2():
    PersonaName(original="Jan Testovský", surname="Testovský", surname_id=SurnameId("pj-0001"))
    PersonaName(original="Jan vulgo Kopec", surname="Kopec", kind=NameKind.HOUSE_NAME)  # bez registru smí
    with pytest.raises(ValidationError, match="registr"):
        PersonaName(original="Jan Testovský", surname="Testovský")
    with pytest.raises(ValidationError):
        PersonaName(original="Jan Novák", surname="Testovský", surname_id=SurnameId("pj-0001"))


def test_persona_name_k2_case_sensitive():
    with pytest.raises(ValidationError):
        PersonaName(original="jan testovský", surname="Testovský", surname_id=SurnameId("pj-0001"))


def test_place_ref_not_empty():
    with pytest.raises(ValidationError):
        PlaceRef()


def test_region_bounds():
    Region(x=0, y=0, width=1, height=1)
    for kw in (
        {"x": -1, "y": 0, "width": 1, "height": 1},
        {"x": 0, "y": 0, "width": 0, "height": 1},
        {"x": 0, "y": 0, "width": 1, "height": 0},
    ):
        with pytest.raises(ValidationError):
            Region(**kw)


def test_persona_detail_discriminates():
    ta = TypeAdapter(PersonaDetail)
    d = ta.validate_python({"kind": "age", "value": {"original": "25 let", "years": 25}})
    assert isinstance(d, AgeDetail)
    with pytest.raises(ValidationError):
        ta.validate_python({"kind": "age", "value": "25"})


def test_evidence_ref_reexported():
    assert EvidenceRef.__module__ == "rodokmen.model.refs"


@pytest.mark.parametrize(("lat", "lon"), [(91, 0), (-90.5, 0), (0, 181), (0, -180.1)])
def test_coords_out_of_range_rejected(lat: float, lon: float) -> None:
    with pytest.raises(ValidationError):
        Coords(lat=lat, lon=lon, source=CoordsSource.OSM)


def test_coords_negative_zero_normalized() -> None:
    c = Coords(lat=-0.0, lon=-0.0000001, source=CoordsSource.OSM)
    assert '"lat":0.0' in c.model_dump_json() and '"lon":0.0' in c.model_dump_json()


def test_sex_detail_round_trip_in_persona() -> None:
    sexed = evolve(persona("vy-000001", "ci-000001"), details=(SexDetail(kind=DetailKind.SEX, value=Sex.F),))
    decoded = decode_entity(EntityKind.PERSONA, encode_entity(sexed))
    assert decoded == sexed


def test_pedigree_only_on_child_of() -> None:
    to = PersonaId("vy-000002")
    PersonaRelation(to=to, kind=PersonaRelKind.CHILD_OF, pedigree=ParentKind.ADOPTIVE)
    with pytest.raises(ValidationError, match="child_of"):
        PersonaRelation(to=to, kind=PersonaRelKind.SPOUSE_OF, pedigree=ParentKind.ADOPTIVE)


@pytest.mark.parametrize("surname", ["", "  "])
@pytest.mark.parametrize("kind", [NameKind.BIRTH, NameKind.HOUSE_NAME])
def test_persona_name_rejects_empty_surname(surname: str, kind: NameKind) -> None:
    sid = None if kind is NameKind.HOUSE_NAME else SurnameId("pj-0001")
    with pytest.raises(ValidationError, match="prázdné příjmení"):
        PersonaName(original="Jan  Testovský", given="Jan", surname=surname, surname_id=sid, kind=kind)


def test_house_name_has_no_surname_id() -> None:
    PersonName(kind=NameKind.HOUSE_NAME, surname="U Kováře")
    PersonName(kind=NameKind.BIRTH, surname="Testovský", surname_id=SurnameId("pj-0001"))
    with pytest.raises(ValidationError, match="chalupě"):
        PersonName(kind=NameKind.HOUSE_NAME, surname="U Kováře", surname_id=SurnameId("pj-0001"))
    with pytest.raises(ValidationError, match="chalupě"):
        PersonaName(
            original="Jan U Kováře", surname="U Kováře", surname_id=SurnameId("pj-0001"), kind=NameKind.HOUSE_NAME
        )
