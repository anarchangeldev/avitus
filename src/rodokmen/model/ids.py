"""Typed identifiers (typy.md chapter 2): str subclasses that validate prefix and width on construction."""

import re
from typing import Any, ClassVar, Self

from pydantic import GetCoreSchemaHandler
from pydantic_core import core_schema


class EntityId(str):
    prefix: ClassVar[str]
    digits: ClassVar[int]
    _rx: ClassVar[re.Pattern[str]]

    def __init_subclass__(cls, prefix: str = "", digits: int = 4, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        cls.prefix, cls.digits = prefix, digits
        cls._rx = re.compile(rf"{prefix}-[0-9]{{{digits},}}")

    def __new__(cls, value: str) -> Self:
        if not cls._rx.fullmatch(value):
            raise ValueError(f"{value!r} není {cls.__name__} ({cls.prefix}-{'0' * cls.digits})")
        return super().__new__(cls, value)

    @property
    def number(self) -> int:
        return int(self.split("-", 1)[1])

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        # a field typed `EntityId` takes an ID of any kind, its class comes from the prefix
        return core_schema.no_info_after_validator_function(
            parse_id if cls is EntityId else cls,
            core_schema.str_schema(),
            serialization=core_schema.to_string_ser_schema(),
        )


class PersonId(EntityId, prefix="os", digits=4): ...


class FactId(EntityId, prefix="tv", digits=6): ...


class RelationshipId(EntityId, prefix="vz", digits=6): ...  # ParentChild and Couple share one series


class PlaceId(EntityId, prefix="mi", digits=4): ...


class SourceId(EntityId, prefix="zd", digits=4): ...


class RecordId(EntityId, prefix="ci", digits=6): ...


class PersonaId(EntityId, prefix="vy", digits=6): ...


class IdentificationId(EntityId, prefix="zt", digits=4): ...


class SurnameId(EntityId, prefix="pj", digits=4): ...


class MisreadingId(EntityId, prefix="zc", digits=4): ...


class MediaId(EntityId, prefix="so", digits=6): ...


class SearchId(EntityId, prefix="hl", digits=4): ...


class ReasoningId(EntityId, prefix="uv", digits=4): ...


class LeadId(EntityId, prefix="st", digits=4): ...


class QuestionId(EntityId, prefix="ot", digits=4): ...


class ContributionId(EntityId, prefix="pr", digits=6): ...


class NoteId(EntityId, prefix="po", digits=4): ...


class ArticleId(EntityId, prefix="za", digits=4): ...


class RepositoryId(EntityId, prefix="ar", digits=4): ...


class RequestId(EntityId, prefix="zr", digits=4): ...


AnyId = (
    PersonId
    | FactId
    | RelationshipId
    | PlaceId
    | SourceId
    | RecordId
    | PersonaId
    | IdentificationId
    | SurnameId
    | MisreadingId
    | MediaId
    | SearchId
    | ReasoningId
    | LeadId
    | QuestionId
    | ContributionId
    | NoteId
    | ArticleId
    | RepositoryId
    | RequestId
)


def build_id_classes(classes: tuple[type[EntityId], ...]) -> tuple[type[EntityId], ...]:
    """The classes unchanged; a prefix used twice would silently hide a class, so it stops the import."""
    prefixes = [c.prefix for c in classes]
    if duplicates := sorted({p for p in prefixes if prefixes.count(p) > 1}):
        raise AssertionError(f"duplicitní prefix ID: {', '.join(duplicates)}")
    return classes


ID_CLASSES: dict[str, type[EntityId]] = {c.prefix: c for c in build_id_classes(tuple(EntityId.__subclasses__()))}


def parse_id(text: str) -> EntityId:
    """Build the right ID class from the prefix; unknown prefix or bad width raises ValueError."""
    cls = ID_CLASSES.get(text[:2])
    if cls is None:
        raise ValueError(f"{text!r} nemá známý prefix ID")
    return cls(text)


def id_sort_key(i: EntityId) -> tuple[str, int]:
    return (i.prefix, i.number)


class Agent(str):
    _rx: ClassVar[re.Pattern[str]] = re.compile(
        r"claude|user|conversion|unknown|import:zd-[0-9]{4,}|family:pr-[0-9]{6,}|repository:ar-[0-9]{4,}"
    )

    def __new__(cls, value: str) -> Self:
        if not cls._rx.fullmatch(value):
            raise ValueError(f"{value!r} není Agent")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        return core_schema.no_info_after_validator_function(
            cls, core_schema.str_schema(), serialization=core_schema.to_string_ser_schema()
        )
