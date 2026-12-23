import pytest

from rodokmen.model.family import SiteText
from rodokmen.model.ids import ID_CLASSES
from rodokmen.model.kinds import (
    EntityKind,
    decode_entity,
    encode_entity,
    entity_key,
    id_class,
    kind_of,
    kinds_for_prefix,
)
from tests.factories import note, sample_entities


def test_sample_covers_every_kind():
    assert set(sample_entities()) == set(EntityKind)
    assert len(EntityKind) == 22


def test_encode_decode_round_trip_every_kind():
    for kind, e in sample_entities().items():
        b = encode_entity(e)
        assert decode_entity(kind, b) == e
        assert encode_entity(decode_entity(kind, b)) == b
        assert b.endswith(b"\n")


def test_kind_of_matches_sample_key():
    for kind, e in sample_entities().items():
        assert kind_of(e) is kind


def test_entity_key():
    s = sample_entities()
    assert entity_key(s[EntityKind.PERSON]) == "os-0001"
    assert entity_key(s[EntityKind.SITE_TEXT]) == "intro"


def test_encode_is_utf8_without_escapes():
    assert "Šťastný".encode() in encode_entity(note("po-0001", "Šťastný"))


def test_encode_omits_defaults_and_uses_indent_one():
    text = encode_entity(note("po-0001", "x")).decode()
    assert '"public"' not in text
    assert text.startswith('{\n "id": "po-0001",\n "kind"')


def test_kinds_for_prefix():
    assert kinds_for_prefix("vz") == (EntityKind.PARENT_CHILD, EntityKind.COUPLE)
    assert kinds_for_prefix("os") == (EntityKind.PERSON,)
    assert kinds_for_prefix("xx") == ()


def test_decode_wrong_kind_fails():
    b = encode_entity(note("po-0001", "x"))
    with pytest.raises(ValueError):
        decode_entity(EntityKind.PERSON, b)


def test_every_id_prefix_has_its_kinds() -> None:
    covered = [k for prefix in ID_CLASSES for k in kinds_for_prefix(prefix)]
    assert all(kinds_for_prefix(prefix) for prefix in ID_CLASSES)
    assert sorted(covered) == sorted(set(EntityKind) - {EntityKind.SITE_TEXT})  # site_text is keyed, not numbered
    for kind, e in sample_entities().items():
        if kind is not EntityKind.SITE_TEXT:
            assert kind in kinds_for_prefix(entity_key(e)[:2])


def test_id_class_of_kind():
    for kind, e in sample_entities().items():
        if not isinstance(e, SiteText):
            assert id_class(kind) is type(e.id)


def test_site_text_has_no_id_class():
    with pytest.raises(ValueError, match="site_text"):
        id_class(EntityKind.SITE_TEXT)
