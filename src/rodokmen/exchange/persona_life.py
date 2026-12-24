"""What a persona of a foreign tree says about whether the person may be living: the common rule over what the import
stored."""

from typing import Final

from rodokmen.model.dates import GenDate
from rodokmen.model.enums import DetailKind, PersonaRole
from rodokmen.model.sources import Persona
from rodokmen.model.values import DateDetail, PersonaDetail
from rodokmen.rules.privacy import LifeDates, LivingLimits, may_be_living, states_death

_BIRTHS: Final = (DetailKind.BIRTH_DATE, DetailKind.BAPTISM_DATE)
_DEATHS: Final = (DetailKind.DEATH_DATE, DetailKind.BURIAL_DATE)
_WITH_DEATH: Final = (
    DetailKind.AGE,  # an individual of a tree has the age only at a death
    DetailKind.CAUSE_OF_DEATH,
    DetailKind.DEATH_PLACE,
    DetailKind.BURIAL_PLACE,
)


def is_sign_of_death(detail: PersonaDetail) -> bool:
    """Whether the detail of an individual alone says that they died; a date of death nobody can interpret does not."""
    if isinstance(detail, DateDetail):
        return detail.kind in _DEATHS and states_death(detail.value)
    return detail.kind in _WITH_DEATH


def persona_may_live(persona: Persona, limits: LivingLimits) -> bool:
    # in the record of a family it is the age at the wedding
    is_individual = persona.role is PersonaRole.PRINCIPAL
    details = [d for d in persona.details if is_individual or d.kind is not DetailKind.AGE]
    dates = [d for d in details if isinstance(d, DateDetail)]
    births = tuple(d.value for d in dates if d.kind in _BIRTHS)
    deaths: tuple[GenDate | None, ...] = tuple(d.value for d in dates if is_sign_of_death(d))
    if persona.died or any(map(is_sign_of_death, details)):
        deaths = deaths or (None,)
    return may_be_living(LifeDates(births, deaths), limits)
