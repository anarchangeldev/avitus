"""Reading of the lines below a node so that nothing is left out silently."""

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Final

from rodokmen.gedcom.contacts import CONTACT_TAGS
from rodokmen.gedcom.dates import parse_date
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.text import scrub_contacts
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate

_TECHNICAL_TAGS: Final = frozenset(
    {"CHAN", "CREA", "RIN", "SUBM", "SUBN", "ANCI", "DESI", "SDATE", "MIME", "LANG", "MEDI", "CROP"}
    # MyHeritage: time of the last change, kind of a source, cutouts and numbers of photos
    | {"_UPD", "_TYPE", "_MEDI", "_CUTOUT", "_FILESIZE", "_PARENTPHOTO", "_PARENTRIN", "_PERSONALPHOTO"}
    | {"_PHOTO_RIN", "_POSITION", "_PRIM", "_PRIM_CUTOUT"}
)
"""Lines about the file and the program, not about the family: left out without counting."""

_VOID: Final = "@VOID@"  # GEDCOM 7: a pointer to nothing on purpose


class Fields:
    """The subordinate lines of a node, each taken at most once; `close` counts those nobody took."""

    def __init__(self, node: GedNode, dropped: Counter[str]) -> None:
        self._left = list(node.children)
        self._dropped = dropped

    def all(self, tags: Iterable[str]) -> list[GedNode]:
        wanted = frozenset(tags)
        found = [node for node in self._left if node.tag in wanted]
        self._left = [node for node in self._left if node.tag not in wanted]
        return found

    def first(self, tag: str) -> GedNode | None:
        for i, node in enumerate(self._left):
            if node.tag == tag:
                return self._left.pop(i)
        return None

    def raw(self, tag: str) -> str | None:
        """The value of the first such line as written; of an identifier or a code, a free text goes by `text`."""
        node = self.first(tag)
        if node is None:
            return None
        Fields(node, self._dropped).close()
        return (node.value or "").strip() or None

    def text(self, tag: str) -> str | None:
        return scrub(self.raw(tag), self._dropped)

    def date(self) -> GenDate | None:
        """`DATE` with its `TIME` and `PHRASE`."""
        node = self.first("DATE")
        if node is None:
            return None
        inner = Fields(node, self._dropped)
        time, phrase = inner.raw("TIME"), inner.text("PHRASE")
        inner.close()
        value = scrub(node.value, self._dropped)
        date = parse_date(value, time) if value else None
        if time is not None and (date is None or date.time is None):
            self._dropped["unknown_tag:TIME"] += 1
        if date is None:
            return GenDate(original=phrase) if phrase else None
        if phrase is None:
            return date
        # the phrase is the text of the source, an unread value must not get lost behind it
        return evolve(date, original=phrase if date.start is not None else f"{date.original} ({phrase})")

    def close(self) -> None:
        for node in self._left:
            drop(node, self._dropped)
        self._left = []


def drop(node: GedNode, dropped: Counter[str]) -> None:
    if node.tag in CONTACT_TAGS:
        dropped["contact"] += 1
    elif node.tag not in _TECHNICAL_TAGS:
        dropped[f"unknown_tag:{node.tag}"] += 1


def scrub(text: str | None, dropped: Counter[str]) -> str | None:
    """A free text without the contacts typed into it."""
    text, found = scrub_contacts(text or "")
    if found:
        dropped["contact"] += found
    return text.strip() or None


def is_found(xref: str, records: Mapping[str, GedNode], dropped: Counter[str]) -> bool:
    """Whether the pointer leads to one of the records; a broken one is counted."""
    if xref != _VOID and xref not in records:
        dropped["missing_ref"] += 1
    return xref in records
