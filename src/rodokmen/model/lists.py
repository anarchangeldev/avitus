"""Append-only lists that are not entities (typy.md 5.6)."""

from datetime import date

from pydantic import Field

from rodokmen.model.base import Frozen
from rodokmen.model.ids import AnyId, PersonId, ReasoningId


class OldUrl(Frozen):
    path: str
    person: PersonId


class IdRedirect(Frozen):
    old: AnyId
    new: tuple[AnyId, ...]
    reasoning: ReasoningId | None = None
    note: str | None = None


class Ledger(Frozen):
    """What the website already had, for the news on it: when each thing was in a release for the first time."""

    baseline: date | None = None  # of the first release; what was in it is no news
    seen: dict[str, date] = Field(default_factory=dict[str, date])  # by `os-…`, `tv-…`, `vz-…#marriage`, `za-…`
