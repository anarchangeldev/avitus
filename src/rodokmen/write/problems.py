"""What a writer is told: validation errors (the path in the sent data, one problem per mistake) and notes."""

import contextlib
import json
import re
from collections.abc import Generator, Mapping
from typing import cast

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import parse_id
from rodokmen.storage.store import WRITE_UNFINISHED

type _Path = tuple[int | str, ...]

_NOT_AN_ID = re.compile(r"není \w+Id \(")  # the message of EntityId
# one value of the list pydantic writes: a quoted text, or a literal
_VALUE = re.compile(r"'(?P<text>[^']*)'|(?P<literal>True|False|None|-?\d+(?:\.\d+)?)")
_JSON_LITERALS = {"True": "true", "False": "false", "None": "null"}
_DATE = "neplatné datum (RRRR-MM-DD)"
_MOMENT = "neplatné datum a čas (RRRR-MM-DDTHH:MM:SS+01:00)"
_REASONS = {  # by the type of a pydantic error, those without values to say
    "missing": "povinný údaj chybí",
    "extra_forbidden": "neznámé pole",
    "string_type": "má být text",
    "int_type": "má být celé číslo",
    "int_parsing": "má být celé číslo",
    "int_from_float": "má být celé číslo",
    "bool_type": "má být true nebo false",
    "bool_parsing": "má být true nebo false",
    "list_type": "má být seznam",
    "tuple_type": "má být seznam",
    "dict_type": "má být objekt",
    "model_type": "má být objekt",
    "model_attributes_type": "má být objekt",
    "date_type": _DATE,
    "date_parsing": _DATE,
    "date_from_datetime_parsing": _DATE,
    "date_from_datetime_inexact": _DATE,
    "datetime_type": _MOMENT,
    "datetime_parsing": _MOMENT,
    "datetime_from_date_parsing": _MOMENT,
    "timezone_aware": _MOMENT,
    "float_type": "má být číslo",
    "float_parsing": "má být číslo",
}
_BOUNDS = {  # by the type: the words and the key of the bound in the context of the error
    "greater_than": ("má být větší než", "gt"),
    "greater_than_equal": ("má být aspoň", "ge"),
    "less_than": ("má být menší než", "lt"),
    "less_than_equal": ("má být nejvýš", "le"),
}


@contextlib.contextmanager
def note_unfinished(done: str, notes: list[str] | None) -> Generator[None]:
    """Around `Store.transaction`: a write that failed only after the data were stored goes on, with a note in
    `notes`; without a list it raises, as every other failure does."""
    try:
        yield
    except RodokmenError as err:
        if notes is None or err.code != WRITE_UNFINISHED:
            raise
        notes.append(f"{done} {err.message}")


@contextlib.contextmanager
def note_failure(done: str, notes: list[str]) -> Generator[None]:
    """Around a step after the transaction: whatever fails there is a note, the data are written."""
    try:
        yield
    except Exception as exc:
        notes.append(unfinished_note(done, exc))


def unfinished_note(done: str, exc: Exception) -> str:
    """The `note` of a write whose data are on disk when a step after them failed; `done` says what not to repeat."""
    return f"{done} Nepovedlo se ale dokončit deník nebo aktuální hledání: {type(exc).__name__}: {exc}"


@contextlib.contextmanager
def valid_draft(data: Mapping[str, object], prefix: str = "") -> Generator[None]:
    """Around building an entity of `data`: texts come from outside, so a bad mark in one is an expected error
    that names its field in the input (`prefix` = where in the input the fields are)."""
    try:
        yield
    except ValidationError as exc:
        raise RodokmenError(
            "invalid_draft",
            "; ".join(f"{prefix}{problem}" for problem in describe_errors(exc, data)),
            hint="oprav uvedená pole a pošli to znovu; nic se nezapsalo",
        ) from exc


def describe_errors(exc: ValidationError, data: object) -> tuple[str, ...]:
    """`<path>: <reason>` for every mistake in `data`, the value whose validation raised `exc`.

    Pydantic reports every branch of a union on its own and puts the name of the branch in the path. The data tell
    which parts of the path are real; the reports of one value become one problem, and a value is not reported when
    something inside it is (its own reason, such as "too short", only follows from that)."""
    by_path: dict[_Path, list[ErrorDetails]] = {}
    for e in exc.errors():
        by_path.setdefault(_real_path(e, data), []).append(e)
    return tuple(
        f"{'.'.join(map(str, path)) or '(celek)'}: {_reason(errors)}"
        for path, errors in by_path.items()
        if not any(_explains(other, path, errors) for other in by_path)
    )


def _real_path(error: ErrorDetails, data: object) -> _Path:
    """The location without the names of union branches: a part that leads nowhere in the data is such a name,
    except for the last part of a missing field."""
    loc = error["loc"]
    path: list[int | str] = []
    value = data
    for n, part in enumerate(loc, 1):
        if isinstance(value, dict) and part in value:
            value = cast(dict[object, object], value)[part]
        elif isinstance(value, list | tuple) and isinstance(part, int) and part < len(cast(list[object], value)):
            value = cast(list[object], value)[part]
        elif not (error["type"] == "missing" and n == len(loc)):
            continue
        path.append(part)
    if error["type"] in ("union_tag_invalid", "union_tag_not_found"):
        path.append(_discriminator(error))
    return tuple(path)


def _explains(other: _Path, path: _Path, errors: list[ErrorDetails]) -> bool:
    """Does the problem at `other` make the one at `path` redundant?"""
    if len(other) > len(path) and other[: len(path)] == path:
        return True
    # a missing item of a tuple: only the longer branch of a union asks for it, or an earlier item is missing too
    return (
        errors[0]["type"] == "missing"
        and len(other) == len(path)
        and other[:-1] == path[:-1]
        and isinstance(last := path[-1], int)
        and isinstance(before := other[-1], int)
        and before < last
    )


def _reason(errors: list[ErrorDetails]) -> str:
    first = errors[0]
    if first["type"] == "union_tag_not_found":
        return "chybí"
    if first["type"] == "union_tag_invalid":
        ctx = first.get("ctx", {})
        return f"neznámá hodnota {ctx['tag']!r}, povolené: {_allowed(ctx['expected_tags'])}"
    if all(e["type"] == "too_long" for e in errors):
        errors = [max(errors, key=lambda e: e.get("ctx", {})["max_length"])]
    reasons = list(dict.fromkeys(map(_czech, errors)))
    if len(not_ids := [r for r in reasons if _NOT_AN_ID.search(r)]) > 1:
        reasons = [_bad_id(str(first["input"])), *(r for r in reasons if r not in not_ids)]
    return " / ".join(reasons)


def _czech(error: ErrorDetails) -> str:
    """The reason of one error in Czech. A `value_error` carries our own text; a type we do not know keeps the
    text of pydantic."""
    kind, ctx = error["type"], error.get("ctx", {})
    match kind:
        case "enum" | "literal_error":
            given = error["input"]
            shown = repr(given) if isinstance(given, str) else json.dumps(given, ensure_ascii=False, default=str)
            return f"neznámá hodnota {shown}, povolené: {_allowed(ctx['expected'])}"
        case "greater_than" | "greater_than_equal" | "less_than" | "less_than_equal":
            words, bound = _BOUNDS[kind]
            return f"{words} {ctx[bound]}"
        case "string_pattern_mismatch":
            return f"neodpovídá požadovanému tvaru (vzor: {ctx['pattern']})"
        case "string_too_short":
            return f"příliš krátký text, nejméně znaků: {ctx['min_length']}"
        case "string_too_long":
            return f"příliš dlouhý text, nejvýš znaků: {ctx['max_length']}"
        case "too_short":
            return f"příliš málo položek, nejméně {ctx['min_length']} (je {ctx['actual_length']})"
        case "too_long":
            return f"příliš mnoho položek, nejvýš {ctx['max_length']} (je {ctx['actual_length']})"
        case _:
            return _REASONS.get(kind, error["msg"].removeprefix("Value error, "))


def _allowed(expected: str) -> str:
    """„a, b, c“ from pydantic's „'a', 'b' or 'c'“, literals as JSON writes them."""
    values = (
        m["text"] if m["text"] is not None else _JSON_LITERALS.get(m["literal"], m["literal"])
        for m in _VALUE.finditer(expected)
    )
    return ", ".join(values)


def _bad_id(text: str) -> str:
    """The reason when the field takes several kinds of ID and the value is none of them."""
    try:
        parse_id(text)
    except ValueError:
        return f"{text!r} není platné ID"
    return f"{text!r} je ID druhu, který sem nepatří"


def _discriminator(error: ErrorDetails) -> str:
    return str(error.get("ctx", {})["discriminator"]).strip("'")
