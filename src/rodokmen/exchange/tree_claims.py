"""What a persona of a foreign tree says, as values of our facts. Pure: reads nothing, writes nothing.

The import stores the details of an event next to each other: the date, then the place, age and cause. The place of
an undated baptism, death or burial has its own kind; in older imports it is an `event_place` before all the dates and
only the note says whose it is (`persona_values`)."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from pydantic import BaseModel

from rodokmen.exchange.foreign import as_json, foreign
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import AttributeValue, EventValue, NameValue
from rodokmen.model.enums import DetailKind, FactKind
from rodokmen.model.sources import Persona
from rodokmen.model.values import (
    AgeDetail,
    DateDetail,
    PersonaDetail,
    PersonaName,
    PersonName,
    PlaceDetail,
    SexDetail,
    TextDetail,
)
from rodokmen.rules.privacy import says_died

type FactValue = NameValue | EventValue | AttributeValue

_EVENTS: Final[Mapping[DetailKind, FactKind]] = {
    DetailKind.BIRTH_DATE: FactKind.BIRTH,
    DetailKind.BAPTISM_DATE: FactKind.BAPTISM,
    DetailKind.DEATH_DATE: FactKind.DEATH,
    DetailKind.BURIAL_DATE: FactKind.BURIAL,
}
_TEXTS: Final[Mapping[DetailKind, FactKind]] = {
    DetailKind.OCCUPATION: FactKind.OCCUPATION,
    DetailKind.SOCIAL_STATUS: FactKind.SOCIAL_STATUS,
    DetailKind.RELIGION: FactKind.RELIGION,
    DetailKind.DOMICILE: FactKind.DOMICILE,
    DetailKind.OTHER: FactKind.OTHER,
}
_PLACES: Final[Mapping[DetailKind, FactKind]] = {
    DetailKind.RESIDENCE: FactKind.RESIDENCE,
    DetailKind.ORIGIN: FactKind.ORIGIN,
}
_UNDATED: Final[Mapping[DetailKind, FactKind]] = {
    DetailKind.BAPTISM_PLACE: FactKind.BAPTISM,
    DetailKind.DEATH_PLACE: FactKind.DEATH,
    DetailKind.BURIAL_PLACE: FactKind.BURIAL,
}
_NO_FACT: Final = "u persony zůstává, fakt pro to není"


class Claim(Frozen):
    kind: FactKind
    value: FactValue


class Claims(Frozen):
    claims: tuple[Claim, ...]
    skipped: tuple[str, ...]  # Czech: what makes no fact and why


def claims_of(persona: Persona, *, names_only: bool) -> Claims:
    """Facts of the names and details; `names_only` for a living person."""
    names = [Claim(kind=FactKind.NAME, value=NameValue(name=n)) for n in map(_name, persona.names) if n is not None]
    names = _foreign(names)
    if names_only:
        more = any(not isinstance(d, SexDetail) for d in persona.details)
        skipped = ("osoba stromu může žít: z údajů převzato jen jméno",) if more else ()
        return Claims(claims=tuple(names), skipped=skipped)
    reader = _Details()
    for detail in persona.details:
        reader.take(detail)
    if persona.died and not any(map(_is_death, reader.claims)):
        reader.claims.append(Claim(kind=FactKind.DEATH, value=EventValue()))
    return Claims(claims=(*names, *_foreign(reader.claims)), skipped=tuple(reader.skipped))


def _is_death(claim: Claim) -> bool:
    return claim.kind is FactKind.DEATH and isinstance(claim.value, EventValue) and says_died(claim.value)


def marriages_of(persona: Persona) -> tuple[EventValue, ...]:
    """Marriages at a partner in the record of a family, where every place is of a marriage."""
    out: list[EventValue] = []
    for d in persona.details:
        if isinstance(d, DateDetail) and d.kind is DetailKind.MARRIAGE_DATE:
            out.append(EventValue(date=d.value))
        elif isinstance(d, PlaceDetail) and d.kind is DetailKind.EVENT_PLACE:
            if out and out[-1].date is not None and out[-1].place is None:
                out[-1] = evolve(out[-1], place=d.value)
            else:
                out.append(EventValue(place=d.value))
    return tuple(_foreign(out))


def _foreign[M: BaseModel](values: list[M]) -> list[M]:
    """`foreign` texts, for personas stored before the import did it. Done here, so that the next adoption compares
    what was stored."""
    return [type(v).model_validate(foreign(as_json(v))) if "@" in v.model_dump_json() else v for v in values]


def _name(name: PersonaName) -> PersonName | None:
    if not (name.given or name.surname):  # „(bez jména)“, or a text nobody could take apart
        return None
    return PersonName(kind=name.kind, given=name.given, surname=name.surname, surname_id=name.surname_id)


@dataclass
class _Details:
    """Puts the details of one event together, in the order of the persona."""

    claims: list[Claim] = field(default_factory=list[Claim])
    skipped: list[str] = field(default_factory=list[str])
    _last: DetailKind | None = None  # the detail just before this one

    def take(self, detail: PersonaDetail) -> None:
        match detail:
            case DateDetail(kind=kind, value=date) if kind in _EVENTS:
                self.claims.append(Claim(kind=_EVENTS[kind], value=EventValue(date=date)))
            case PlaceDetail(kind=DetailKind.BIRTH_PLACE, value=place):
                if self._last is DetailKind.BIRTH_DATE:
                    self._complete(place=place)
                else:
                    self.claims.append(Claim(kind=FactKind.BIRTH, value=EventValue(place=place)))
            case PlaceDetail(kind=kind, value=place) if kind in _UNDATED:
                self.claims.append(Claim(kind=_UNDATED[kind], value=EventValue(place=place)))
            case PlaceDetail(kind=DetailKind.EVENT_PLACE, value=place):
                if self._last in _EVENTS and self._last is not DetailKind.BIRTH_DATE:
                    self._complete(place=place)
                elif self._last is not DetailKind.MARRIAGE_DATE:
                    text = place.original or place.house_number or place.place
                    self.skipped.append(f"event_place „{text}“: u persony není vidět, ke které události patří")
            case PlaceDetail(kind=kind, value=place):
                self.claims.append(Claim(kind=_PLACES[kind], value=AttributeValue(place=place)))
            case AgeDetail(value=age):
                self._of_death(age=age)
            case TextDetail(kind=DetailKind.CAUSE_OF_DEATH, value=cause):
                self._of_death(cause=cause)
            case TextDetail(kind=kind, value=text) if kind in _TEXTS and text.strip():
                self.claims.append(Claim(kind=_TEXTS[kind], value=AttributeValue(text=text)))
            case SexDetail():
                return  # the sex is a field of the person, not a fact
            case DateDetail(value=date):
                self.skipped.append(f"{detail.kind.value} {date.original}: {_NO_FACT}")
            case _:
                self.skipped.append(f"{detail.kind.value}: {_NO_FACT}")
        self._last = detail.kind

    def _complete(self, **parts: object) -> None:
        """Add to the event just taken."""
        last = self.claims[-1]
        self.claims[-1] = evolve(last, value=evolve(last.value, **parts))

    def _of_death(self, **part: object) -> None:
        """Only a death has an age or a cause: they follow its date and place, or make an undated one."""
        last = self.claims[-1] if self.claims else None
        (name,) = part
        if last is not None and last.kind is FactKind.DEATH and getattr(last.value, name) is None:
            self._complete(**part)
        else:
            self.claims.append(Claim(kind=FactKind.DEATH, value=EventValue.model_validate(part)))
