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
    """What the website already had: for the news on it when each thing was in a release for the first time, and who
    was living in the last one, so that a death lets nothing out by itself."""

    baseline: date | None = None  # of the first release; what was in it is no news
    since: dict[str, date] = Field(default_factory=dict[str, date])  # the same of the kinds of news added later
    seen: dict[str, date] = Field(default_factory=dict[str, date])  # by the key of `site.news`
    living: tuple[PersonId, ...] | None = None  # None: from before it was remembered
    allowed: tuple[str, ...] = ()  # items of those who died since, let out by the next release
