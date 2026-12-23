"""Research entities (typy.md 5.4)."""

from pydantic import field_validator

from rodokmen.model.base import Frozen
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import (
    Effort,
    EvidenceKind,
    LeadKind,
    LeadState,
    PathMode,
    PathOwner,
    PathState,
    ReasoningKind,
    ReasoningState,
    RecordKind,
    RequestState,
    SearchResult,
    Thoroughness,
)
from rodokmen.model.ids import (
    AnyId,
    FactId,
    LeadId,
    MediaId,
    PersonId,
    ReasoningId,
    RecordId,
    RepositoryId,
    RequestId,
    SearchId,
    SourceId,
)
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sets import IdSet, StrSet
from rodokmen.model.text import MarkedText, ProjectPath, Timestamp
from rodokmen.model.values import Attribution


class SearchTarget(Frozen):  # what exactly was searched for; an empty field = anything
    surnames: StrSet = ()
    given: StrSet = ()
    record_kinds: tuple[RecordKind, ...] = ()

    @field_validator("record_kinds")
    @classmethod
    def _sorted_kinds(cls, kinds: tuple[RecordKind, ...]) -> tuple[RecordKind, ...]:
        return tuple(sorted(set(kinds)))


class Coverage(Frozen):
    source: SourceId
    frames: str | None = None
    years: YearRange | None = None
    searched_for: MarkedText | None = None
    target: SearchTarget | None = None  # None = unknown, counts as "searched for anything"
    thoroughness: Thoroughness
    first_entry: str | None = None
    last_entry: str | None = None
    note: MarkedText | None = None


class OtherSource(Frozen):  # searched place that is not a Source (web, catalogue)
    name: str
    ref: str | None = None


class Search(Frozen):
    id: SearchId
    goal: MarkedText
    started: Timestamp
    ended: Timestamp | None = None
    persons: IdSet[PersonId] = ()
    sources: IdSet[SourceId] = ()
    records: IdSet[RecordId] = ()
    produced: IdSet[AnyId] = ()
    scope: MarkedText | None = None
    coverage: tuple[Coverage, ...] = ()
    result: SearchResult | None = None  # None = running
    finding: MarkedText | None = None
    next_step: MarkedText | None = None
    other_sources: tuple[OtherSource, ...] = ()
    folder: ProjectPath | None = None
    media: IdSet[MediaId] = ()
    attribution: Attribution


class Reasoning(Frozen):
    id: ReasoningId
    kind: ReasoningKind
    state: ReasoningState
    evidence_kind: EvidenceKind | None = None
    text: MarkedText
    supports: tuple[EvidenceRef | SearchId | MediaId | FactId | ReasoningId, ...] = ()
    about: IdSet[AnyId] = ()
    supersedes: ReasoningId | None = None
    attribution: Attribution


class ResearchPath(Frozen):
    text: MarkedText
    mode: PathMode
    effort: Effort | None = None
    benefit: str | None = None
    state: PathState
    searches: tuple[SearchId, ...] = ()
    note: MarkedText | None = None
    target: SourceId | RecordId | RepositoryId | None = None  # where to look
    owner: PathOwner | None = None


class LeadItem(Frozen):
    text: MarkedText
    note: MarkedText | None = None


class Lead(Frozen):
    id: LeadId
    kind: LeadKind
    state: LeadState
    title: MarkedText
    description: MarkedText
    justification: MarkedText | None = None
    family: PersonId | None = None
    about: IdSet[AnyId] = ()
    searches: IdSet[SearchId] = ()
    items: tuple[LeadItem, ...] = ()
    paths: tuple[ResearchPath, ...] = ()
    priority: int | None = None
    public: bool = False
    attribution: Attribution


class LabeledText(Frozen):
    label: str
    text: MarkedText


class ArchiveRequest(Frozen):
    id: RequestId
    label: str
    title: str
    state: RequestState
    targets: IdSet[RepositoryId] = ()
    where: MarkedText | None = None
    what: MarkedText | None = None
    why: MarkedText | None = None
    why_not_online: MarkedText | None = None
    who_may_ask: str | None = None
    cost_estimate: str | None = None
    letter: ProjectPath | None = None
    related: IdSet[AnyId] = ()
    other: tuple[LabeledText, ...] = ()
    sent: Timestamp | None = None
    answered: Timestamp | None = None
    answer: SourceId | None = None
    attribution: Attribution
