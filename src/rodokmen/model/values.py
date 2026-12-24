"""Value types (typy.md chapter 3): small immutable building blocks of entities."""

from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from rodokmen.model.base import Frozen
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.enums import (
    AgeQualifier,
    Certainty,
    CoordsSource,
    DetailKind,
    HouseNumberKind,
    InformationQuality,
    Legitimacy,
    NameKind,
    ParentKind,
    PersonaRelKind,
    Sex,
)
from rodokmen.model.ids import Agent, PersonaId, PlaceId, ReasoningId, SurnameId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.text import Timestamp

__all__ = [
    "Age",
    "AgeDetail",
    "Attribution",
    "Coords",
    "DateDetail",
    "EvidenceRef",
    "ExternalId",
    "LegitimacyDetail",
    "NameForm",
    "PersonName",
    "PersonaDetail",
    "PersonaName",
    "PersonaRelation",
    "PlaceDetail",
    "PlaceRef",
    "Region",
    "SexDetail",
    "SourceLocator",
    "TextDetail",
    "Transcript",
]


class Age(Frozen):
    original: str
    years: int | None = None
    months: int | None = None
    weeks: int | None = None
    days: int | None = None
    qualifier: AgeQualifier = AgeQualifier.EXACT


class Coords(Frozen):
    lat: float
    lon: float
    source: CoordsSource
    label: str | None = None  # display name from geocoding

    @field_validator("lat", "lon")
    @classmethod
    def _round(cls, v: float) -> float:
        return round(v, 6) + 0.0  # + 0.0 turns -0.0 into 0.0: one spelling in the file

    @model_validator(mode="after")
    def _range(self) -> Self:
        if not (-90 <= self.lat <= 90 and -180 <= self.lon <= 180):
            raise ValueError(f"souřadnice {self.lat}, {self.lon} mimo rozsah (šířka ±90, délka ±180)")
        return self


class PlaceRef(Frozen):
    place: PlaceId | None = None
    original: str | None = None
    house_number: str | None = None
    house_number_kind: HouseNumberKind | None = None
    sub_location: str | None = None  # within the place: the number of a grave, a ward
    uncertain: bool = False
    place_certainty: Certainty | None = None  # how sure the link to `place` is (a proposed identification)

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if not (self.place or self.original or self.house_number):
            raise ValueError("prázdný PlaceRef")
        if self.place_certainty is not None and self.place is None:
            raise ValueError("place_certainty bez place (jistota patří k odkazu na místo)")
        if self.house_number_kind is not None and self.house_number is None:
            raise ValueError("house_number_kind bez house_number")
        return self

    def house_text(self) -> str:
        """„č. 5“, by the kind „čp. 5“ or „č. or. 5“; a number that says what it is stays as it is."""
        number = self.house_number
        if not number or number.startswith("č"):
            return number or ""
        match self.house_number_kind:
            case HouseNumberKind.CONSCRIPTION:
                return f"čp. {number}"
            case HouseNumberKind.ORIENTATION:
                return f"č. or. {number}"
            case HouseNumberKind.OTHER | None:
                return f"č. {number}"


class NameForm(Frozen):
    lang: str
    given: str | None = None
    surname: str | None = None


class PersonName(Frozen):
    kind: NameKind = NameKind.BIRTH
    given: str | None = None
    surname: str | None = None
    surname_id: SurnameId | None = None
    prefix: str | None = None
    period: Period | None = None
    forms: tuple[NameForm, ...] = ()

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.kind is NameKind.HOUSE_NAME and self.surname_id is not None:  # K1 keeps it out of the register
            raise ValueError("jméno po chalupě nepatří do registru příjmení (surname_id)")
        return self


class PersonaName(Frozen):
    original: str
    kind: NameKind = NameKind.BIRTH
    given: str | None = None
    surname: str | None = None
    surname_id: SurnameId | None = None
    uncertain: bool = False
    alternatives: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.kind is NameKind.HOUSE_NAME and self.surname_id is not None:
            raise ValueError("jméno po chalupě nepatří do registru příjmení (surname_id)")
        if self.surname is None:
            return self
        if not self.surname.strip():
            raise ValueError("prázdné příjmení (neznámé se vynechá)")
        if self.surname_id is None and self.kind is not NameKind.HOUSE_NAME:  # K1
            raise ValueError("příjmení bez registru (chybí surname_id)")
        if self.surname not in self.original:  # K2
            raise ValueError("příjmení musí stát v původním zápisu (original)")
        return self


class SourceLocator(Frozen):
    frame: str | None = None
    page: str | None = None
    folio: str | None = None
    entry: str | None = None
    line: str | None = None
    text: str | None = None
    external_ref: str | None = None
    external_uid: str | None = None


class Attribution(Frozen):
    by: Agent
    at: Timestamp | None = None
    changed: Timestamp | None = None
    reasoning: ReasoningId | None = None


class ExternalId(Frozen):
    system: str
    value: str


class Transcript(Frozen):
    original: str | None = None
    czech: str | None = None


class Region(Frozen):
    """A rectangle in pixels of the picture as one sees it: after its EXIF rotation, not in the stored pixels."""

    x: Annotated[int, Field(ge=0)]
    y: Annotated[int, Field(ge=0)]
    width: Annotated[int, Field(gt=0)]
    height: Annotated[int, Field(gt=0)]


class DateDetail(Frozen):
    kind: Literal[
        DetailKind.EVENT_DATE,
        DetailKind.BIRTH_DATE,
        DetailKind.BAPTISM_DATE,
        DetailKind.DEATH_DATE,
        DetailKind.BURIAL_DATE,
        DetailKind.MARRIAGE_DATE,
    ]
    value: GenDate
    information: InformationQuality | None = None


class PlaceDetail(Frozen):
    kind: Literal[
        DetailKind.EVENT_PLACE,
        DetailKind.RESIDENCE,
        DetailKind.ORIGIN,
        DetailKind.BIRTH_PLACE,
        DetailKind.BAPTISM_PLACE,
        DetailKind.DEATH_PLACE,
        DetailKind.BURIAL_PLACE,
    ]
    value: PlaceRef
    information: InformationQuality | None = None


class AgeDetail(Frozen):
    kind: Literal[DetailKind.AGE]
    value: Age
    information: InformationQuality | None = None


class LegitimacyDetail(Frozen):
    kind: Literal[DetailKind.LEGITIMACY]
    value: Legitimacy
    information: InformationQuality | None = None


class SexDetail(Frozen):
    kind: Literal[DetailKind.SEX]
    value: Sex
    information: InformationQuality | None = None


class TextDetail(Frozen):
    kind: Literal[
        DetailKind.OCCUPATION,
        DetailKind.SOCIAL_STATUS,
        DetailKind.MARITAL_STATUS,
        DetailKind.RELIGION,
        DetailKind.CAUSE_OF_DEATH,
        DetailKind.HOUSE_NAME,
        DetailKind.DOMICILE,
        DetailKind.MILITARY_UNIT,
        DetailKind.OTHER,
    ]
    value: str
    information: InformationQuality | None = None


PersonaDetail = Annotated[
    DateDetail | PlaceDetail | AgeDetail | LegitimacyDetail | SexDetail | TextDetail, Field(discriminator="kind")
]


class PersonaRelation(Frozen):
    to: PersonaId
    kind: PersonaRelKind
    pedigree: ParentKind | None = None  # how the child belongs to the parent (GEDCOM PEDI)

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.pedigree is not None and self.kind is not PersonaRelKind.CHILD_OF:
            raise ValueError("pedigree jen u vztahu child_of")
        return self
