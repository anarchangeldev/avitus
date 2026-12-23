from rodokmen.model.enums import Cardinality, Certainty, FactKind, MisreadingField, NameKind, cardinality


def test_cardinality():
    assert cardinality(FactKind.BIRTH) is Cardinality.SINGLE
    assert cardinality(FactKind.OCCUPATION) is Cardinality.MULTIPLE
    assert cardinality(FactKind.NAME, NameKind.BIRTH) is Cardinality.SINGLE
    assert cardinality(FactKind.NAME, NameKind.MARRIED) is Cardinality.MULTIPLE


def test_values_are_file_format():
    assert FactKind.MILITARY_SERVICE.value == "military_service"
    assert MisreadingField.SURNAME.value == "surname"


def test_quay():
    assert [c.quay() for c in Certainty] == [3, 2, 1, 1, 0, None]
