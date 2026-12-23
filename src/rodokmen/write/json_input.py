"""JSON that somebody else wrote (`write`, `edit`): what plain `json` would quietly lose or let through is refused."""

import json
import re
from collections import Counter

from pydantic import JsonValue

_SURROGATE = re.compile(r"[\ud800-\udfff]")


class BadJson(ValueError):
    """The input is no usable JSON; the message says where and why."""


def parse_json(data: bytes) -> JsonValue:
    """The value; `BadJson` for what is not JSON or UTF-8, for a name repeated in one object and for half a
    character."""
    try:
        value: JsonValue = json.loads(data, object_pairs_hook=_object)
    except BadJson:
        raise
    except ValueError as exc:  # not JSON, or not UTF-8
        raise BadJson(f"vstup není platný JSON: {exc}") from exc
    _check_texts(value)
    return value


def _object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    """A JSON object; plain `json` would silently keep only the last of the values with one name."""
    if repeated := [name for name, n in Counter(name for name, _ in pairs).items() if n > 1]:
        raise BadJson(f"v jednom objektu je víckrát {', '.join(map(repr, repeated))}")
    return dict(pairs)


def _check_texts(value: JsonValue, path: str = "") -> None:
    """Refuse a lone surrogate (half of a character, `\\ud800`): it can be stored in no file."""
    if isinstance(value, str):
        if _SURROGATE.search(value):
            raise BadJson(f"{path or '(celek)'}: neúplný znak (samotný surrogate) v textu {value[:40]!r}")
    elif isinstance(value, list):
        for n, item in enumerate(value):
            _check_texts(item, f"{path}.{n}".lstrip("."))
    elif isinstance(value, dict):
        for name, item in value.items():
            _check_texts(name, path)
            _check_texts(item, f"{path}.{name}".lstrip("."))
