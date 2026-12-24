"""What a persona of a foreign tree says about whether the person may be living: the common rule over what the import
stored."""

from typing import Final

from rodokmen.model.dates import GenDate
from rodokmen.model.enums import DetailKind
from rodokmen.model.sources import Persona
from rodokmen.model.values import DateDetail, PersonaDetail
from rodokmen.rules.privacy import LifeDates, LivingLimits, may_be_living, states_death

_BIRTHS: Final = (DetailKind.BIRTH_DATE, DetailKind.BAPTISM_DATE)
_DEATHS: Final = (DetailKind.DEATH_DATE, DetailKind.BURIAL_DATE)
_WITH_DEATH: Final = (
    DetailKind.AGE,  # a tree has the age only at a death
    DetailKind.CAUSE_OF_DEATH,
    DetailKind.DEATH_PLACE,
    DetailKind.BURIAL_PLACE,
)


def is_sign_of_death(detail: PersonaDetail) -> bool:
    """Whether the detail alone says that they died; a date of death nobody can interpret does not."""
    if isinstance(detail, DateDetail):
        return detail.kind in _DEATHS and states_death(detail.value)
    return detail.kind in _WITH_DEATH


def persona_may_live(persona: Persona, limits: LivingLimits) -> bool:
    dates = [d for d in persona.details if isinstance(d, DateDetail)]
    births = tuple(d.value for d in dates if d.kind in _BIRTHS)
    deaths: tuple[GenDate | None, ...] = tuple(d.value for d in dates if is_sign_of_death(d))
    if persona.died or any(map(is_sign_of_death, persona.details)):
        deaths = deaths or (None,)
    return may_be_living(LifeDates(births, deaths), limits)
