import pytest
from pydantic import TypeAdapter

from rodokmen.model.ids import (
    ID_CLASSES,
    Agent,
    AnyId,
    EntityId,
    MisreadingId,
    PersonId,
    PlaceId,
    RelationshipId,
    build_id_classes,
    id_sort_key,
    parse_id,
)


def test_id_validates_prefix_and_width():
    assert PersonId("os-0012").number == 12
    assert PersonId("os-12345").number == 12345  # more digits allowed
    for bad in ("os-12", "tv-0001", "os-0012 ", "OS-0012"):
        with pytest.raises(ValueError):
            PersonId(bad)


def test_any_id_picks_class_by_prefix():
    ta = TypeAdapter(tuple[AnyId, ...])
    got = ta.validate_python(("os-0001", "vz-000003", "zc-0001"))
    assert [type(x) for x in got] == [PersonId, RelationshipId, MisreadingId]
    assert ta.dump_json(got) == b'["os-0001","vz-000003","zc-0001"]'


def test_id_sort_is_numeric():
    ids = [PersonId("os-10000"), PersonId("os-0999")]
    assert sorted(ids, key=id_sort_key) == [PersonId("os-0999"), PersonId("os-10000")]


def test_parse_id_by_prefix():
    assert type(parse_id("mi-0002")) is PlaceId
    with pytest.raises(ValueError):
        parse_id("xx-0001")
    with pytest.raises(ValueError):
        parse_id("os-1")


def test_twenty_classes():
    assert len(ID_CLASSES) == 20


def test_agent():
    for ok in ("claude", "import:zd-0001", "family:pr-000002", "repository:ar-0003"):
        Agent(ok)
    with pytest.raises(ValueError):
        Agent("import:os-0001")


def test_non_ascii_digits_rejected() -> None:
    with pytest.raises(ValueError):
        PersonId("os-\u0661\u0662\u0663\u0664")  # Arabic-Indic digits match `\\d`


def test_id_prefixes_unique() -> None:
    prefixes = [c.prefix for c in EntityId.__subclasses__()]
    assert len(prefixes) == len(set(prefixes))


def test_duplicate_prefix_detected() -> None:
    assert build_id_classes((PersonId, PlaceId)) == (PersonId, PlaceId)
    with pytest.raises(AssertionError, match="os"):
        build_id_classes((PersonId, PersonId))
