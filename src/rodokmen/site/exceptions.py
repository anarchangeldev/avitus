"""Exceptions of the website's privacy check (plan 6, decision 5): `web_exceptions.toml` in the project.

An exception holds for one text only: when the text changes, its hash does too and somebody has to look again.
"""

import hashlib
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final

from pydantic import Field, StringConstraints, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen

EXCEPTIONS_FILE: Final = "web_exceptions.toml"


class ExceptionRule(StrEnum):
    NAMESAKE = "namesake"  # the name is of somebody who is not private
    DETAIL = "detail"  # the date or contact is not of the living person


class WebException(Frozen):
    entity: str
    field: str
    rule: ExceptionRule
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Exceptions(Frozen):
    exception: tuple[WebException, ...] = ()

    def allows(self, entity: str, field: str, rule: str, text: str) -> bool:
        wanted = (entity, field, rule, text_sha256(text))
        return any((e.entity, e.field, e.rule.value, e.sha256) == wanted for e in self.exception)


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def exception_block(entity: str, field: str, rule: str, text: str) -> str:
    """Ready for `web_exceptions.toml`; the reason is for a person to fill in."""
    return "\n".join((
        "[[exception]]", f'entity = "{entity}"', f'field = "{field}"', f'rule = "{rule}"',
        f'sha256 = "{text_sha256(text)}"', 'reason = ""',
    ))  # fmt: skip


def load_exceptions(root: Path) -> Exceptions:
    """Of the project; none without the file."""
    path = root / EXCEPTIONS_FILE
    try:
        return Exceptions.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Exceptions()
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, ValidationError) as exc:
        raise RodokmenError("exceptions_invalid", f"{path} nejde přečíst: {exc}", f"oprav {path}") from exc
