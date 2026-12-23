"""Values of a foreign tree as JSON for a finding."""

import re
from collections.abc import Mapping
from typing import Final

from pydantic import BaseModel, JsonValue

type Fields = dict[str, JsonValue]

_OUR_KEY: Final = re.compile(r"\A@(?=\w+\Z)")
_OUR_MARK: Final = re.compile(r"\{(?=\s*@)")


def as_json(model: BaseModel) -> Fields:
    """As the entity files have it."""
    return model.model_dump(mode="json", exclude_defaults=True)


def foreign_text(text: str) -> str:
    """A foreign text that a finding would take for a local key loses its `@`, the brace of a mark becomes `(`."""
    return _OUR_MARK.sub("(", _OUR_KEY.sub("", text))


def foreign(value: JsonValue) -> JsonValue:
    """The value with `foreign_text` applied to every text in it."""
    if isinstance(value, str):
        return foreign_text(value)
    if isinstance(value, list):
        return [foreign(v) for v in value]
    return foreign_fields(value) if isinstance(value, dict) else value


def foreign_fields(fields: Mapping[str, JsonValue]) -> Fields:
    return {field: foreign(v) for field, v in fields.items()}
