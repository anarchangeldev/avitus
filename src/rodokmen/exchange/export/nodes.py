"""Small builders of `GedNode`s: every text of the export goes through `line` or `text`, never straight to a node."""

import re
from collections.abc import Iterable
from typing import Final
from uuid import UUID

from rodokmen.gedcom.lines import POINTER, GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.ids import EntityId

_CONTROL: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def line(tag: str, value: str, *children: GedNode) -> GedNode:
    """A one-line text: runs of white space become one space."""
    return _node(tag, " ".join(_CONTROL.sub(" ", value).split()), children)


def text(tag: str, value: str, *children: GedNode) -> GedNode:
    """A text that may have more lines."""
    lines = _CONTROL.sub("", value.replace("\r\n", "\n").replace("\r", "\n")).strip().split("\n")
    return _node(tag, "\n".join(part.rstrip() for part in lines), children)


def group(tag: str, *children: GedNode, xref: str | None = None) -> GedNode:
    """A node without a value."""
    return GedNode(tag=tag, xref=xref, children=children)


def pointer(tag: str, xref: str, *children: GedNode) -> GedNode:
    return GedNode(tag=tag, value=xref, children=children)


def notes(values: Iterable[str]) -> tuple[GedNode, ...]:
    return tuple(text("NOTE", value) for value in values if value.strip())


def uid(value: UUID, version: GedcomVersion) -> GedNode:
    return line("UID" if version is GedcomVersion.V7 else "_UID", str(value))


def xref_of(letter: str, id: EntityId) -> str:
    """From the number of the ID, so that a record keeps its xref from one export to the next."""
    return f"@{letter}{id.number}@"


def _node(tag: str, value: str, children: tuple[GedNode, ...]) -> GedNode:
    # `serialize` writes a value shaped like `@x@` as a pointer; the space at its end keeps it a text
    return GedNode(tag=tag, value=value + " " if POINTER.fullmatch(value) else value, children=children)
