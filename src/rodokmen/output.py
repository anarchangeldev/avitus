"""Every command returns an Output model; emit() prints it as JSON (default) or text."""

import json

from pydantic import BaseModel, ConfigDict

from rodokmen.errors import ErrorPayload


class Output(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    def status_code(self) -> int:
        """Exit code of a successful command; 0 unless the result itself is a finding (e.g. 3 = violations)."""
        return 0

    def as_text(self) -> str:
        data = json.loads(self.model_dump_json())
        return "\n".join(f"{key}: {value}" for key, value in data.items())


def with_note(text: str, note: str | None) -> str:
    """The text output with the `note` of the command on its own line, when there is one."""
    return f"{text}\n{note}" if note else text


def redirect_text(asked: str | None, now: str) -> str:
    """„ (os-0099 je dnes os-0001.)“ after the text of a command that followed a redirect; else nothing."""
    return f" ({asked} je dnes {now}.)" if asked else ""


def emit(payload: Output | ErrorPayload, *, text: bool) -> None:
    print(payload.as_text() if text else payload.model_dump_json())
