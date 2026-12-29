"""What people lived through: wars, epidemics, famines, reforms. One calendar for everything.

The common events are data, `skill/reference/udalosti.toml`, so that Claude reads the same list; a project adds its own
in `udalosti.toml` in its folder. Everybody takes what they want by the kind: the river and the journey of the website
milestones of the Czech lands and Slovakia, the card of a person curiosities too, those of the land where they lived
that year (`queries.homes`), the search all of it. What only helps the search never goes to the website. Only years
that are not disputed belong there.
"""

import tomllib
from collections.abc import Set
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import Field, ValidationError, model_validator

import rodokmen
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.text import Url

FILE: Final = "skill/reference/udalosti.toml"
OWN_FILE: Final = "udalosti.toml"
_CZECH: Final = "Česko"
_LANDS: Final = {
    "Čechy": _CZECH,
    "Morava": _CZECH,
    "Slezsko": _CZECH,
    "Slovensko": "Slovensko",
    "Rakousko": "Rakousko",
    "USA": "USA",
}
_HOME: Final = frozenset({_CZECH, "Slovensko"})  # what an event without lands is about
_WORLD: Final = "svět"
_ALSO_CALLED: Final = {"Spojené státy": "USA", "Spojené státy americké": "USA", "United States": "USA"}

type Kind = Literal["milník", "zajímavost", "hledání"]
type Affected = Literal[
    "domy", "zápis", "jména", "datum", "fary", "úmrtí", "víra", "stěhování", "prameny"
]  # what of the registers and of the search the event changed


class HistoricEvent(Frozen):
    start: int
    title: str
    kind: Kind
    end: int | None = None  # the last year; None = within one year
    short: str | None = None  # for the website, to stand after the year
    short_end: str | None = None  # the same for the last year, when the end is worth telling too
    weight: Annotated[int, Field(ge=1, le=3)] = 1  # the more, the sooner it is shown where there is little room
    # empty = Czechia and Slovakia, or wherever its regions are
    lands: tuple[Literal["Čechy", "Morava", "Slezsko", "Slovensko", "Rakousko", "USA", "svět"], ...] = ()
    regions: tuple[str, ...] = ()  # villages, districts… as the places of the project call them; empty = the whole land
    only: str | None = None  # whom or what it concerned; the data do not say it of a person
    affects: tuple[Affected, ...] = ()
    advice: str | None = None
    sure: bool = True  # False = one source only, or it did not happen everywhere
    renumbered: bool = False  # houses got new numbers in many places
    sources: tuple[Url, ...] = Field(default=(), description="where it was verified")

    @model_validator(mode="after")
    def _is_whole(self) -> Self:
        if self.end is not None and self.end <= self.start:
            raise ValueError(f"{self.start} {self.title}: end musí být po start, u jednoho roku ho vynech")
        if bool(self.affects) != bool(self.advice) or (self.advice and not self.sources):
            raise ValueError(f"{self.start} {self.title}: affects, advice a sources patří k sobě")
        if (self.kind == "hledání") == bool(self.short):
            raise ValueError(f"{self.start} {self.title}: short má mít milník a zajímavost, hledání ne")
        if self.short_end and not (self.short and self.end):
            raise ValueError(f"{self.start} {self.title}: short_end jen vedle short a end")
        return self

    @property
    def years(self) -> str:
        return f"{self.start}–{self.end}" if self.end else str(self.start)

    def in_land(self, land: str | None) -> bool:
        """`land` is a country of today; one nobody knows is taken for Czechia."""
        if _WORLD in self.lands or (self.regions and not self.lands):
            return True
        name = _ALSO_CALLED.get(land, land) if land else _CZECH
        return name in ({_LANDS[x] for x in self.lands} or _HOME)

    def concerns(self, areas: Set[str], land: str | None) -> bool:
        """Whether somebody from these places lived through it. A group of people is not told from the data."""
        return self.only is None and self.in_land(land) and (not self.regions or not areas.isdisjoint(self.regions))


class _File(Frozen):
    events: tuple[HistoricEvent, ...] = ()


@cache
def calendar() -> tuple[HistoricEvent, ...]:
    """The common one."""
    return _read(resources.files(rodokmen).joinpath(FILE).read_text(encoding="utf-8"))


def calendar_of(root: Path) -> tuple[HistoricEvent, ...]:
    """The common one with the own events of the project, by the year."""
    path = root / OWN_FILE
    try:
        own = _read(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return calendar()
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, ValidationError) as exc:
        raise RodokmenError("calendar_invalid", f"{path} nejde přečíst: {exc}", f"oprav {path}") from exc
    return tuple(sorted((*calendar(), *own), key=lambda e: e.start))


def _read(text: str) -> tuple[HistoricEvent, ...]:
    return _File.model_validate(tomllib.loads(text)).events


def renumbering(land: str | None, one: int, other: int) -> HistoricEvent | None:
    """The renumbering of houses that may lie between the two years: the same number may then be two houses."""
    first, last = sorted((one, other))
    if first == last:
        return None
    events = (e for e in calendar() if e.renumbered and e.in_land(land))
    return next((e for e in events if first <= (e.end or e.start) and last >= e.start), None)
