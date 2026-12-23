"""Expected errors: a code for programs, a message and a hint (next step) for Claude."""

from pydantic import BaseModel, ConfigDict

FIND_HINT = 'rodokmen person find "jméno"'  # where to look for a person that was not found


class RodokmenError(Exception):
    """An expected failure the caller can act on (exit code 2)."""

    def __init__(self, code: str, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


class ErrorPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    error: str
    message: str
    hint: str | None = None

    @classmethod
    def from_error(cls, err: RodokmenError) -> "ErrorPayload":
        return cls(error=err.code, message=err.message, hint=err.hint)

    def as_text(self) -> str:
        return f"Chyba ({self.error}): {self.message}" + (f"\nRada: {self.hint}" if self.hint else "")
