"""Base of all model types: frozen, no extra fields, validating copy."""

from pydantic import BaseModel, ConfigDict


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def evolve[M: BaseModel](m: M, **changes: object) -> M:
    """Return a changed copy that goes through full validation (the built-in pydantic copy does not)."""
    return type(m).model_validate(m.model_dump() | changes)
