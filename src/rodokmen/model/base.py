"""Base of all model types: frozen, no extra fields, validating copy."""

from pathlib import Path, PurePath
from typing import Annotated

from pydantic import BaseModel, ConfigDict, PlainSerializer


def with_slashes(path: PurePath) -> str:
    return path.as_posix()


# a path a command prints: with slashes on Windows too, as the data and the commands have it
FilePath = Annotated[Path, PlainSerializer(with_slashes, when_used="json")]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def evolve[M: BaseModel](m: M, **changes: object) -> M:
    """Return a changed copy that goes through full validation (the built-in pydantic copy does not)."""
    return type(m).model_validate(m.model_dump() | changes)
