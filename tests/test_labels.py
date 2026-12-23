"""Czech words of enum values: a new member without a word fails here."""

from enum import StrEnum

import pytest

from rodokmen import labels
from rodokmen.model.enums import IdentificationState


@pytest.mark.parametrize("enum", labels.MAPPED, ids=lambda e: e.__name__)
def test_every_member_has_a_word(enum: type[StrEnum]) -> None:
    for member in enum:
        assert labels.label(member).strip()


def test_words_depend_on_the_enum_not_only_on_the_value() -> None:
    from rodokmen.model.enums import FactKind, NameKind

    assert (labels.label(FactKind.BIRTH), labels.label(NameKind.BIRTH)) == ("narození", "rodné")


def test_states_of_a_persona() -> None:
    assert set(labels.PERSONA_LINE_STATE) == set(IdentificationState)
    assert set(labels.PERSONA_STATE) == {*IdentificationState, None}
