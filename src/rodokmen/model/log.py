"""Log entries (typy.md 5.4): lines of log/*.jsonl, append-only; not entities."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from rodokmen.model.base import Frozen
from rodokmen.model.enums import ReasoningKind, SearchResult
from rodokmen.model.ids import MediaId, PersonaId, ReasoningId, SearchId
from rodokmen.model.research import Coverage
from rodokmen.model.text import MarkedText, ProjectPath, Url


class LogBase(Frozen):
    at: AwareDatetime
    search: SearchId | None = None


class NetworkLog(LogBase):
    event: Literal["network"]
    url: Url


class SearchStartLog(LogBase):
    event: Literal["search_start"]
    goal: MarkedText


class SearchEndLog(LogBase):
    event: Literal["search_end"]
    result: SearchResult


class MediaLog(LogBase):
    event: Literal["media"]
    media: MediaId
    path: ProjectPath
    found: str | None = None


class CoverageLog(LogBase):
    event: Literal["coverage"]
    coverage: Coverage


class ReasoningLog(LogBase):
    event: Literal["reasoning"]
    reasoning: ReasoningId
    kind: ReasoningKind


class PersonasLog(LogBase):
    event: Literal["personas"]
    count: int
    first: PersonaId
    last: PersonaId


LogEntry = Annotated[
    NetworkLog | SearchStartLog | SearchEndLog | MediaLog | CoverageLog | ReasoningLog | PersonasLog,
    Field(discriminator="event"),
]
