"""What nobody may store: something to show that does not hold."""

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Couple, CoupleEvent
from rodokmen.model.enums import Certainty, CoupleEventKind
from rodokmen.write.checks import check_preference
from tests.factories import couple


def _with(certainty: Certainty, *, preferred: bool) -> Couple:
    event = CoupleEvent(kind=CoupleEventKind.MARRIAGE, certainty=certainty, preferred=preferred)
    return evolve(couple("vz-000001", "os-0001", "os-0002"), events=(event,))


def test_a_disproved_event_of_a_couple_is_not_the_one_to_show() -> None:
    bad = _with(Certainty.DISPROVED, preferred=True)
    for before in (None, _with(Certainty.PROBABLE, preferred=True), _with(Certainty.DISPROVED, preferred=False)):
        with pytest.raises(RodokmenError) as err:
            check_preference(before, bad)
        assert err.value.code == "not_preferable"
    check_preference(bad, bad)  # older data may be edited
    check_preference(None, _with(Certainty.DISPROVED, preferred=False))
    check_preference(None, _with(Certainty.PROBABLE, preferred=True))
