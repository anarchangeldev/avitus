"""What everybody in the Czech lands lived through: wars, epidemics, famines, reforms. One calendar for all projects.

The events are data, `skill/reference/udalosti.toml`, so that Claude reads the same list. An event with `affects`
changed what the registers say, and `advice` tells what follows for the search. Only years that are not disputed
belong there; an event of one region names it in the title.
"""

import tomllib
from functools import cache
from importlib import resources
from typing import Final, Literal, Self

from pydantic import Field, model_validator

import rodokmen
from rodokmen.model.base import Frozen

FILE: Final = "skill/reference/udalosti.toml"
_CZECH: Final = "Česko"
_LANDS: Final = {"Čechy": _CZECH, "Morava": _CZECH, "Slezsko": _CZECH, "Slovensko": "Slovensko"}

type Affected = Literal[
    "domy", "zápis", "jména", "datum", "fary", "úmrtí", "víra", "stěhování", "prameny"
]  # what of the registers and of the search the event changed


class HistoricEvent(Frozen):
    start: int
    title: str
    end: int | None = None  # the last year; None = within one year
    lands: tuple[Literal["Čechy", "Morava", "Slezsko", "Slovensko"], ...] = ()  # empty = all of them
    only: str | None = None  # whom or what it concerned; the data do not say it of a person
    affects: tuple[Affected, ...] = ()
    advice: str | None = None
    sure: bool = True  # False = one source only, or it did not happen everywhere
    renumbered: bool = False  # houses got new numbers in many places
    sources: tuple[str, ...] = Field(default=(), description="where it was verified")

    @model_validator(mode="after")
    def _advice_is_verified(self) -> Self:
        if bool(self.affects) != bool(self.advice) or (self.advice and not self.sources):
            raise ValueError(f"{self.start} {self.title}: affects, advice a sources patří k sobě")
        return self

    @property
    def years(self) -> str:
        return f"{self.start}–{self.end}" if self.end else str(self.start)

    def in_land(self, land: str | None) -> bool:
        """`land` is a country of today; one nobody knows is taken for Czechia."""
        return not self.lands or (land or _CZECH) in {_LANDS[x] for x in self.lands}


@cache
def calendar() -> tuple[HistoricEvent, ...]:
    data = tomllib.loads(resources.files(rodokmen).joinpath(FILE).read_text(encoding="utf-8"))
    return tuple(HistoricEvent.model_validate(e) for e in data["events"])


def renumbering(land: str | None, one: int, other: int) -> HistoricEvent | None:
    """The renumbering of houses that may lie between the two years: the same number may then be two houses."""
    first, last = sorted((one, other))
    if first == last:
        return None
    events = (e for e in calendar() if e.renumbered and e.in_land(land))
    return next((e for e in events if first <= (e.end or e.start) and last >= e.start), None)
