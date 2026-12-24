"""Common entities (typy.md 5.3): places, surname register, misreadings, media."""

from typing import Annotated, Self

from pydantic import Field, model_validator

from rodokmen.model.base import Frozen
from rodokmen.model.dates import Period
from rodokmen.model.enums import (
    Hierarchy,
    MediaKind,
    MediaSide,
    MisreadingField,
    PlaceKind,
    PlaceNameKind,
    Restriction,
)
from rodokmen.model.ids import MediaId, MisreadingId, PersonaId, PersonId, PlaceId, ReasoningId, RecordId, SurnameId
from rodokmen.model.sets import IdSet, StrSet
from rodokmen.model.text import ProjectPath, Url
from rodokmen.model.values import Attribution, Coords, ExternalId, Region


class PlaceName(Frozen):
    text: str
    lang: str | None = None
    period: Period | None = None
    kind: PlaceNameKind | None = None


class PlaceParent(Frozen):
    place: PlaceId
    hierarchy: Hierarchy
    period: Period | None = None


class Place(Frozen):
    id: PlaceId
    kind: PlaceKind
    names: Annotated[tuple[PlaceName, ...], Field(min_length=1)]  # first = current Czech name, unless kinds say else
    parents: tuple[PlaceParent, ...] = ()
    coords: Coords | None = None
    external_ids: tuple[ExternalId, ...] = ()
    note: str | None = None
    attribution: Attribution

    @property
    def current_name(self) -> str:
        """The official name that has not ended, else the first without a kind, else the first."""
        official = (
            n for n in self.names if n.kind is PlaceNameKind.OFFICIAL and (n.period is None or n.period.end is None)
        )
        plain = (n for n in self.names if n.kind is None)
        return next(official, next(plain, self.names[0])).text


class Surname(Frozen):
    id: SurnameId
    name: str
    stems: Annotated[StrSet, Field(min_length=1)]
    feminine: str | None = None
    family: PersonId | None = None
    family_label: str | None = None
    note: str | None = None
    attribution: Attribution


class Misreading(Frozen):
    id: MisreadingId
    reading: str
    correct: str
    field: MisreadingField
    scope: IdSet[RecordId | PersonaId] = ()  # empty = applies everywhere
    proof: ReasoningId
    note: str | None = None
    attribution: Attribution


class MediaFile(Frozen):
    id: MediaId
    kind: MediaKind
    path: ProjectPath
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size: int
    mime: str
    derived_from: MediaId | None = None
    region: Region | None = None
    side: MediaSide | None = None
    origin: Url | None = None
    disk_only: bool = False  # a whole scan that does not go to git: `origin` says where to get it again
    license: str | None = None
    author: str | None = None
    publish: bool = False
    publish_to_server: bool = False
    restriction: Restriction | None = None  # a withheld file is in neither edition of the website, whatever `publish`
    caption: str | None = None
    found: str | None = None
    why: str | None = None
    attribution: Attribution

    @model_validator(mode="after")
    def _can_be_got_again(self) -> Self:
        if self.disk_only and self.kind in (MediaKind.CROP, MediaKind.FRAME):
            raise ValueError("výřez patří do gitu, jen na disku (disk_only) smí být celý snímek")
        if self.disk_only and self.origin is None:
            raise ValueError("soubor jen na disku (disk_only) potřebuje origin, odkaz na snímek v archivu")
        return self
