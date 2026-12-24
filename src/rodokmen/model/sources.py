"""Source entities (typy.md 5.1): repository, source, record, persona."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from rodokmen.model.base import Frozen
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.enums import (
    InformationQuality,
    PersonaRole,
    RecordKind,
    RecordState,
    RepositoryKind,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.ids import MediaId, PersonaId, PersonId, PlaceId, RecordId, RepositoryId, SearchId, SourceId
from rodokmen.model.sets import IdSet
from rodokmen.model.text import MarkedText, ProjectPath, Url
from rodokmen.model.values import (
    Attribution,
    PersonaDetail,
    PersonaName,
    PersonaRelation,
    PlaceRef,
    SourceLocator,
    Transcript,
)


class Repository(Frozen):
    id: RepositoryId
    kind: RepositoryKind
    name: str
    portal: Url | None = None
    person: PersonId | None = None  # private: who holds the original
    attribution: Attribution


class ImportCounts(Frozen):
    records_new: Annotated[int, Field(ge=0)]
    records_updated: Annotated[int, Field(ge=0)]
    records_unchanged: Annotated[int, Field(ge=0)]
    records_removed: Annotated[int, Field(ge=0)]
    personas_new: Annotated[int, Field(ge=0)]
    surnames_new: Annotated[int, Field(ge=0)]


class ImportRun(Frozen):
    at: AwareDatetime
    file: ProjectPath
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    format: Literal["gedcom-5.5.1", "gedcom-7", "ftb"]
    counts: ImportCounts
    edited: IdSet[
        PersonaId
    ] = ()  # personas somebody edited by hand that the import changed too: still theirs. Some may be gone by now


class SourcePlace(Frozen):
    """When the source covers one of its places, where that differs from `Source.covers`. A register may take the
    baptisms of a village for other years than its burials, or not at all: then one entry for each."""

    place: PlaceId
    period: Period
    kinds: tuple[RecordKind, ...] = ()  # of these records only; () = of all the source holds


class Source(Frozen):
    id: SourceId
    kind: SourceKind
    title: str
    repository: RepositoryId | None = None
    shelfmark: str | None = None
    fond: str | None = None
    inventory_number: str | None = None
    url: Url | None = None
    covers: Period | None = None
    places: IdSet[PlaceId] = ()
    place_periods: tuple[SourcePlace, ...] = ()
    contains: tuple[RecordKind, ...] = ()  # what a register or its index holds; () = nobody said
    quality: SourceQuality
    author: str | None = None
    informant: PersonId | None = None
    recorded: GenDate | None = None
    license: str | None = None
    original_file: MediaId | None = None
    imports: tuple[ImportRun, ...] = ()  # one per import of a tree into this source, oldest first
    note: str | None = None
    attribution: Attribution

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if any(p.place not in self.places for p in self.place_periods):
            raise ValueError("place_periods: období jen u místa, které je v places")
        if self.contains and any(k not in self.contains for p in self.place_periods for k in p.kinds):
            raise ValueError("place_periods: druh zápisu (kinds) jen takový, který je v contains")
        return self


class Record(Frozen):
    id: RecordId
    source: SourceId
    kind: RecordKind
    locator: SourceLocator = SourceLocator()
    date: GenDate | None = None
    place: PlaceRef | None = None
    url: Url | None = None
    title: str | None = None
    transcript: Transcript | None = None
    summary: MarkedText | None = None
    media: tuple[MediaId, ...] = ()  # ordered (pages)
    read_by: Attribution | None = None
    verified: bool = False
    state: RecordState = RecordState.CURRENT
    note: MarkedText | None = None
    annotates: RecordId | None = None  # this is a note in the margin of that record
    attribution: Attribution

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.annotates == self.id:
            raise ValueError("annotates: zápis nemůže být přípisem sám k sobě")
        return self


class Persona(Frozen):
    id: PersonaId
    record: RecordId
    role: PersonaRole
    names: Annotated[tuple[PersonaName, ...], Field(min_length=1)]  # first = as written
    details: tuple[PersonaDetail, ...] = ()
    relations: tuple[PersonaRelation, ...] = ()
    information: InformationQuality = InformationQuality.UNDETERMINED
    locator: SourceLocator | None = None  # only when more precise than the record's; in a tree, the person's number
    url: Url | None = None  # only when it differs from Record.url
    died: bool = False  # the source says they have died, but no detail (a date that can be read, age, cause) says it
    search: SearchId | None = None
    note: MarkedText | None = None
    attribution: Attribution
