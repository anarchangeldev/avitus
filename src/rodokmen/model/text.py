"""Simple text-like types: URL, project path, timestamp and marked text (typy.md chapter 2)."""

import re
from collections.abc import Callable
from datetime import date
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, Field

from rodokmen.model.ids import EntityId, parse_id

Url = Annotated[str, Field(pattern=r"^https?://\S+$")]


def _relpath(v: str) -> str:
    if not v or v.startswith("/") or ".." in v.split("/"):
        raise ValueError(f"{v!r} není cesta relativně ke kořeni projektu")
    return v


ProjectPath = Annotated[str, AfterValidator(_relpath)]
Timestamp = AwareDatetime | date  # date when the time is unknown (never invent midnight)

MARK_FORMS = ("roky", "narozeni", "umrti", "hodnost", "rok_narozeni")
_MARK = re.compile(r"\{(?P<id>[a-z]{2}-\d{4,})(?:\|(?P<text>[^{}|]+)|:(?P<form>[a-z_]+))?\}")
_BRACES = re.compile(r"\{[^{}]*\}")


def _marks(v: str) -> str:
    for m in _BRACES.finditer(v):
        mm = _MARK.fullmatch(m.group(0))
        if not mm or (mm["form"] and mm["form"] not in MARK_FORMS):
            raise ValueError(f"neplatná značka {m.group(0)[:40]!r}")
        parse_id(mm["id"])  # known prefix and width
    return v


MarkedText = Annotated[str, AfterValidator(_marks)]  # plain string on disk


def mark_targets(text: str) -> tuple[EntityId, ...]:
    """IDs of all marks in order of appearance (marks with unknown prefix are skipped)."""
    out: list[EntityId] = []
    for m in _MARK.finditer(text):
        try:
            out.append(parse_id(m["id"]))
        except ValueError:
            continue
    return tuple(out)


def replace_marks(text: str, render: Callable[[EntityId, str | None, str | None], str]) -> str:
    """`text` with every mark replaced by `render(id, own text, form)`; at most one of the last two is given. A mark
    with an unknown prefix stays (only a text that is not `MarkedText` can have one)."""

    def replace(m: re.Match[str]) -> str:
        try:
            id = parse_id(m["id"])
        except ValueError:
            return m[0]
        return render(id, m["text"], m["form"])

    return _MARK.sub(replace, text)
