"""Notes and citations of sources of a GEDCOM file as lines of text.

Shared records (`NOTE`, `SNOTE`, `SOUR`) are read once, so that what is left out of them is counted once.
"""

from collections import Counter
from typing import Final, NamedTuple

from rodokmen.gedcom.fields import Fields, is_found, scrub
from rodokmen.gedcom.lines import POINTER, GedNode
from rodokmen.gedcom.text import SOURCE_NOTE, plain_text
from rodokmen.model.dates_cs import format_cs

NOTE_TAGS: Final = frozenset({"NOTE", "SNOTE"})


class SharedNote(NamedTuple):
    """The place where the shared note `xref` belongs."""

    xref: str


type NotePart = str | SharedNote


class NoteReader:
    def __init__(self, dropped: Counter[str]) -> None:
        self.notes: dict[str, GedNode] = {}
        self.sources: dict[str, GedNode] = {}
        self._dropped = dropped
        self._read_notes: dict[str, list[NotePart]] = {}
        self._read_sources: dict[str, str | None] = {}

    def lines(self, fields: Fields) -> tuple[str, ...]:
        return self.expand(self.parts(fields))

    def parts(self, fields: Fields) -> list[NotePart]:
        """Notes, then citations of sources; shared notes only by their places."""
        parts: list[NotePart] = []
        for node in fields.all(NOTE_TAGS):
            xref = (node.value or "").strip()
            if not POINTER.fullmatch(xref):
                parts += self._note(node)
                continue
            Fields(node, self._dropped).close()
            if is_found(xref, self.notes, self._dropped):
                parts.append(SharedNote(xref))
        for node in fields.all(("SOUR",)):
            parts += self._citation(node)
        return parts

    def expand(self, parts: list[NotePart]) -> tuple[str, ...]:
        """The texts with shared notes in their places, each note and each text once. Shared notes can point to
        each other, in a circle or in a chain of any length: hence a stack and no recursion."""
        texts: dict[str, None] = {}
        seen: set[str] = set()
        stack = parts[::-1]
        while stack:
            part = stack.pop()
            if isinstance(part, str):
                texts.setdefault(part)
            elif part.xref not in seen:
                seen.add(part.xref)
                if part.xref not in self._read_notes:
                    self._read_notes[part.xref] = self._note(self.notes[part.xref])
                stack += reversed(self._read_notes[part.xref])
        return tuple(texts)

    def count_unused(self) -> None:
        for records, read in ((self.notes, self._read_notes), (self.sources, self._read_sources)):
            self._dropped.update(f"unused_record:{node.tag}" for xref, node in records.items() if xref not in read)

    def _plain(self, text: str | None) -> str | None:
        return scrub(plain_text(text or ""), self._dropped)

    def _note(self, node: GedNode) -> list[NotePart]:
        fields = Fields(node, self._dropped)
        text = self._plain(node.value)
        parts = self.parts(fields)
        fields.close()
        return [text, *parts] if text else parts

    def _citation(self, node: GedNode) -> list[NotePart]:
        """`Zdroj ve stromu: title (author), page, date of the entry: text of the source`."""
        fields = Fields(node, self._dropped)
        page = fields.text("PAGE")
        texts = fields.all(("TEXT",))
        dates: list[str] = []
        for data in fields.all(("DATA",)):
            inner = Fields(data, self._dropped)
            texts += inner.all(("TEXT",))
            if (date := inner.date()) is not None:
                dates.append(format_cs(date))
            inner.close()
        parts = self.parts(fields)
        fields.close()
        xref = (node.value or "").strip()
        is_missing = False
        if POINTER.fullmatch(xref):
            is_missing = not is_found(xref, self.sources, self._dropped)
            title = None if is_missing else self._source_label(xref)
        else:
            title = self._plain(node.value)
        cited = ", ".join(" ".join(part.split()) for part in (title, page, *dates) if part)
        quoted = "\n".join(text for text in map(self._text_of, texts) if text)
        if not cited and not quoted and is_missing:  # counted as `missing_ref`, there is nothing more to say
            return parts
        return [SOURCE_NOTE + (cited or "?") + (f": {quoted}" if quoted else ""), *parts]

    def _text_of(self, node: GedNode) -> str | None:
        Fields(node, self._dropped).close()
        return self._plain(node.value)

    def _source_label(self, xref: str) -> str | None:
        """`title (author)` of a source record."""
        if xref not in self._read_sources:
            fields = Fields(self.sources[xref], self._dropped)
            title, author = fields.text("TITL"), fields.text("AUTH")
            if title is None:
                title = fields.text("ABBR")
            fields.close()
            self._read_sources[xref] = f"{title or '?'} ({author})" if author else title
        return self._read_sources[xref]
