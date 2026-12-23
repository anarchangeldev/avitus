"""The times of a person: the calendar of history over the years of their life. Computed, nothing is stored."""

from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import EventFact
from rodokmen.model.enums import DateModifier, DateQuality, FactKind
from rodokmen.model.ids import PersonId
from rodokmen.output import Output
from rodokmen.queries.calendar import CALENDAR
from rodokmen.queries.facts import display_name, life_years, preferred_fact
from rodokmen.storage.store import Store

_LONG_LIFE: Final = 80  # how far to look when nothing is known of the death
_NOTE: Final = "Obecné dějiny podle let života, ne doklad o osobě: co z toho rodinu opravdu potkalo, ukáže až zápis."


class LivedEvent(Frozen):
    start: int
    end: int | None
    title: str
    age_from: int
    age_to: int


class EraOutput(Output):
    person: PersonId
    name: str
    years: str
    approximate: bool  # the year of birth is not stated exactly, so neither are the ages
    death_known: bool  # the year of death is exact; if not, the last events may be after it
    events: tuple[LivedEvent, ...]
    note: str

    def as_text(self) -> str:
        lines = [f"{self.name} ({self.years})"]
        if not self.death_known:
            lines.append("Rok úmrtí přesně neznáme: posledních událostí se už dožít nemusel(a).")
        about = "asi " if self.approximate else ""
        for e in self.events:
            when = f"{e.start}–{e.end}" if e.end else str(e.start)
            age = str(e.age_from) if e.age_from == e.age_to else f"{e.age_from}–{e.age_to}"
            lines.append(f"- {when} {e.title} (věk {about}{age})")
        return "\n".join([*lines, self.note])


def era(store: Store, person: PersonId) -> EraOutput:
    name = display_name(store, person)
    birth, death = _year(store, person, FactKind.BIRTH), _year(store, person, FactKind.DEATH)
    if birth is None:
        raise RodokmenError(
            "no_birth_year",
            f"{person} {name}: neznáme rok narození",
            hint="zapiš aspoň odhad (quality estimated nebo calculated) a zkus to znovu",
        )
    born, approximate = birth
    last = death[0] if death else born + _LONG_LIFE
    events = tuple(
        LivedEvent(
            start=e.start,
            end=e.end,
            title=e.title,
            age_from=max(e.start, born) - born,
            age_to=min(e.end or e.start, last) - born,
        )
        for e in CALENDAR
        if e.start <= last and (e.end or e.start) >= born
    )
    return EraOutput(
        person=person,
        name=name,
        years=life_years(store, person),
        approximate=approximate,
        death_known=death is not None and not death[1],
        events=events,
        note=_NOTE,
    )


def _year(store: Store, person: PersonId, kind: FactKind) -> tuple[int, bool] | None:
    """The year of the preferred event and whether it is only approximate."""
    fact = preferred_fact(store, person, kind)
    date = fact.value.date if isinstance(fact, EventFact) else None
    if date is None or date.start is None:
        return None
    exact = date.quality is DateQuality.STATED and date.modifier is DateModifier.EXACT
    return date.start.year, not exact
