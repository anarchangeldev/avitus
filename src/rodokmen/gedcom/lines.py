"""GEDCOM lines of 5.5.1 and 7: decoding the bytes, reading them into a tree of nodes and writing it back."""

import codecs
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Final

from pydantic import field_validator

from rodokmen.errors import RodokmenError
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import Frozen

ENCODING_HINT: Final = "vyexportuj strom znovu v UTF-8"
INVALID_HINT: Final = "zkontroluj, že je to soubor GEDCOM, případně ho znovu vyexportuj"
# 255 characters of GEDCOM 5.5.1 include the terminator, which can take two
MAX_LINE: Final = 253

CP1250_NAMES: Final = ("ANSI", "WINDOWS-1250", "CP1250")
CHAR_LINE: Final = re.compile(rb"^[ \t]*1[ \t]+CHAR[ \t]+(\S+)", re.M)
XREF: Final = r"@[^@\n]+@"  # also what a value has to look like to be written as a pointer
# at most two digits and upper-case tags, so that a broken value starting with a number is not taken for a line
LINE: Final = re.compile(rf"[ \t]*(\d{{1,2}})[ \t]+(?:({XREF})[ \t]+)?([A-Z0-9_]+)(?:[ \t](.*))?", re.ASCII)
BYTE_LINE: Final = re.compile(LINE.pattern.encode())
POINTER: Final = re.compile(XREF)
# what a 5.5.1 split must keep together: a doubled "@", a calendar escape, one character
ATOM: Final = re.compile(r"@@|@#D[^@]{0,30}@|.")


class GedNode(Frozen):
    tag: str
    xref: str | None = None
    value: str | None = None
    children: tuple["GedNode", ...] = ()

    @field_validator("value")
    @classmethod
    def _empty_is_none(cls, value: str | None) -> str | None:
        return value or None  # a GEDCOM line cannot tell the two apart

    def first(self, tag: str) -> "GedNode | None":
        return next((child for child in self.children if child.tag == tag), None)

    def all(self, tag: str) -> tuple["GedNode", ...]:
        return tuple(child for child in self.children if child.tag == tag)

    def text(self, tag: str) -> str | None:
        child = self.first(tag)
        return child.value if child else None


class GedFile(Frozen):
    version: GedcomVersion
    encoding: str
    records: tuple[GedNode, ...]  # level 0 without TRLR
    warnings: tuple[str, ...]
    complete: bool = True  # it ends with TRLR


@dataclass
class _Decoded:
    lines: list[tuple[int, str]]  # number in the file, text with CONC lines joined to it
    blank: list[int]
    misplaced: list[int]  # CONC lines that continue a node further out than the line before them
    encoding: str


@dataclass
class _Joined:
    """Byte lines with CONC joined to them: some programs split a long line inside a multi-byte character."""

    lines: list[bytearray] = field(default_factory=list[bytearray])
    numbers: list[int] = field(default_factory=list[int])
    blank: list[int] = field(default_factory=list[int])
    misplaced: list[int] = field(default_factory=list[int])
    _open: list[int] = field(default_factory=list[int])  # per level, the line that ends the value of the open node
    _empty: set[int] = field(default_factory=set[int])  # lines with no delimiter after the tag
    _continued: int | None = None  # the line the CONC just before this one was joined to

    def add(self, number: int, line: bytes) -> None:
        if not line.strip():
            self.blank.append(number)
            return
        match = BYTE_LINE.fullmatch(line)
        if match and match[3] == b"CONC":
            self._join(number, int(match[1]), match[4] or b"")
            return
        index = len(self.lines)
        self._continued = None
        if not match:
            if self._open:
                self._open[-1] = index
        else:
            level = int(match[1])
            del self._open[level:]
            if match[3] != b"CONT":
                self._open.append(index)
            elif self._open:
                self._open[-1] = index
            if match[4] is None:
                self._empty.add(index)
        self.lines.append(bytearray(line))
        self.numbers.append(number)

    def _join(self, number: int, level: int, chunk: bytes) -> None:
        if not 0 < level <= len(self._open):
            raise _invalid(f"Řádek {number}: CONC úrovně {level} nenavazuje na předchozí řádky.")
        index = self._open[level - 1]
        if level < len(self._open):
            # a record such as INDI has no text to continue
            if level == 1 and index in self._empty:
                raise _invalid(f"Řádek {number}: CONC úrovně {level} nemá na co navázat.")
            if index != self._continued:  # a text split into several CONC lines is reported once
                self.misplaced.append(number)
        self._continued = index
        if index in self._empty:
            self._empty.discard(index)
            self.lines[index] += b" "
        self.lines[index] += chunk


@dataclass
class _Draft:
    """A node being read: its value lines stay apart until the version says how to unescape them."""

    tag: str
    xref: str | None
    values: list[str]
    children: list["_Draft"] = field(default_factory=list["_Draft"])


def decode(data: bytes) -> tuple[str, str]:
    """Return the text (CONC joined, blank lines dropped, "\\n" line ends) and the encoding; never guess."""
    decoded = _decode(data)
    return "\n".join(text for _, text in decoded.lines), decoded.encoding


def parse(data: bytes) -> GedFile:
    decoded = _decode(data)
    warnings: list[str] = []
    if decoded.blank:
        warnings.append(f"Prázdné řádky přeskočeny: {len(decoded.blank)}× (první je řádek {decoded.blank[0]}).")
    warnings += [f"Řádek {n}: CONC patří k dřívějšímu řádku, připojil jsem ho tam." for n in decoded.misplaced]
    drafts, complete = _read_drafts(decoded.lines, warnings)
    version = _version(drafts[0], warnings)
    return GedFile(
        version=version,
        encoding=decoded.encoding,
        records=tuple(_node(draft, version) for draft in drafts),
        warnings=tuple(warnings),
        complete=complete,
    )


def serialize(records: Sequence[GedNode], version: GedcomVersion, *, bom: bool = False, crlf: bool = False) -> bytes:
    """Write the records as UTF-8; HEAD and TRLR are the caller's business."""
    end = "\r\n" if crlf else "\n"
    text = "".join(line + end for record in records for line in _write(record, 0, version))
    return (codecs.BOM_UTF8 if bom else b"") + text.encode("utf-8")


def _decode(data: bytes) -> _Decoded:
    data, encoding = _to_utf8_without_bom(data)
    joined = _Joined()
    for number, line in enumerate(data.rstrip(b"\x1a").splitlines(), start=1):
        joined.add(number, line)
    text, encoding = _decode_text(b"\n".join(joined.lines), encoding)
    lines = list(zip(joined.numbers, text.split("\n") if text else [], strict=True))
    return _Decoded(lines, joined.blank, joined.misplaced, encoding)


def _to_utf8_without_bom(data: bytes) -> tuple[bytes, str | None]:
    """Turn UTF-16 into UTF-8 and drop the BOM; the encoding is returned when those two already settle it."""
    if data.startswith(codecs.BOM_UTF8):
        return data.removeprefix(codecs.BOM_UTF8), "utf-8"
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codec = "utf-16"
    elif data.startswith(b"0\x00"):
        codec = "utf-16-le"
    elif data.startswith(b"\x000"):
        codec = "utf-16-be"
    else:
        return data, None
    try:
        return data.decode(codec).encode("utf-8"), "utf-16"
    except UnicodeError as error:
        raise _encoding_error("Soubor vypadá jako UTF-16, ale je poškozený.") from error


def _decode_text(data: bytes, settled: str | None) -> tuple[str, str]:
    declared = CHAR_LINE.search(data)
    char = declared[1].decode("ascii", "replace").upper() if declared else ""
    if char == "ANSEL" and not settled:
        raise _encoding_error("Soubor je v kódování ANSEL, čeština by se z něj nepřečetla správně.")
    encoding = settled or "utf-8"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        if settled or char not in CP1250_NAMES:
            raise _encoding_error("Soubor nejde přečíst jako UTF-8.") from error
        encoding = "cp1250"
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError as broken:
            raise _encoding_error("Soubor nejde přečíst jako Windows-1250, i když to o sobě tvrdí.") from broken
    if "\x00" in text:
        raise _encoding_error("Soubor obsahuje nulové bajty, kódování se nepodařilo určit.")
    return text, encoding


def _read_drafts(lines: list[tuple[int, str]], warnings: list[str]) -> tuple[list[_Draft], bool]:
    """The records and whether the file has its last line."""
    complete = False
    records: list[_Draft] = []
    path: list[_Draft] = []  # the open nodes, one per level
    last: _Draft | None = None
    for index, (number, line) in enumerate(lines):
        match = LINE.fullmatch(line)
        if not match:
            if last is None:
                raise _invalid(f"Řádek {number} nezačíná číslem úrovně.")
            last.values.append(line)
            warnings.append(f"Řádek {number} nemá číslo úrovně, připojil jsem ho k předchozí hodnotě.")
            continue
        level, xref, tag, value = int(match[1]), match[2], match[3], match[4] or ""
        if level > len(path) or (level == 0 and tag == "CONT"):
            raise _invalid(f"Řádek {number}: úroveň {level} nenavazuje na předchozí řádky.")
        del path[level:]
        if tag == "CONT":
            last = path[-1]
            last.values.append(value)
            continue
        if level == 0 and tag == "TRLR":
            if index + 1 < len(lines):
                warnings.append(f"Text za koncem souboru (TRLR, řádek {number}) jsem vynechal.")
            complete = True
            break
        last = _Draft(tag, xref, [value])
        (path[-1].children if path else records).append(last)
        path.append(last)
    else:
        warnings.append("Chybí závěrečný řádek TRLR, soubor může být neúplný.")
    if not records or records[0].tag != "HEAD":
        number = lines[0][0] if lines else 1
        raise _invalid(f"Řádek {number}: soubor nezačíná záznamem HEAD.")
    return records, complete


def _version(head: _Draft, warnings: list[str]) -> GedcomVersion:
    declared = next(
        (
            vers.values[0].strip()
            for gedc in head.children
            if gedc.tag == "GEDC"
            for vers in gedc.children
            if vers.tag == "VERS"
        ),
        "",
    )
    if declared == "7" or declared.startswith("7."):
        return GedcomVersion.V7
    if not declared.startswith("5.5"):
        found = f"verze GEDCOM {declared} není podporovaná" if declared else "hlavička neuvádí verzi GEDCOM"
        warnings.append(f"Soubor čtu jako 5.5.1: {found}.")
    return GedcomVersion.V551


def _node(draft: _Draft, version: GedcomVersion) -> GedNode:
    value = "\n".join(_unescape(line, version) for line in draft.values)
    return GedNode(
        tag=draft.tag,
        xref=draft.xref,
        value=value or None,
        children=tuple(_node(child, version) for child in draft.children),
    )


def _unescape(line: str, version: GedcomVersion) -> str:
    if version is GedcomVersion.V7:
        return line[1:] if line.startswith("@@") else line
    return "".join("@" if atom == "@@" else atom for atom in ATOM.findall(line))


def _escape(line: str, tag: str, version: GedcomVersion) -> str:
    if version is GedcomVersion.V7:
        return "@" + line if line.startswith("@") else line
    if tag != "DATE":
        return line.replace("@", "@@")
    return "".join(atom if atom.startswith("@#D") else atom.replace("@", "@@") for atom in ATOM.findall(line))


def _write(node: GedNode, level: int, version: GedcomVersion) -> Iterator[str]:
    value = (node.value or "").replace("\r\n", "\n").replace("\r", "\n")
    head = f"{level} {node.xref} {node.tag}" if node.xref else f"{level} {node.tag}"
    if POINTER.fullmatch(value):
        yield f"{head} {value}"
    else:
        for index, line in enumerate(value.split("\n")):
            if index:
                head = f"{level + 1} CONT"
            yield from _split(head, _escape(line, node.tag, version), level + 1, version)
    for child in node.children:
        yield from _write(child, level + 1, version)


def _split(head: str, payload: str, conc_level: int, version: GedcomVersion) -> Iterator[str]:
    """One line of a value: as it is in 7, cut into CONC lines in 5.5.1."""
    if version is GedcomVersion.V551:
        atoms: list[str] = ATOM.findall(payload)
        start, rest = 0, len(payload)
        while len(head) + 1 + rest > MAX_LINE:
            cut = _cut(atoms, start, MAX_LINE - len(head) - 1)
            chunk = "".join(atoms[start:cut])
            yield f"{head} {chunk}"
            head, start, rest = f"{conc_level} CONC", cut, rest - len(chunk)
        payload = "".join(atoms[start:])
    yield f"{head} {payload}" if payload else head


def _cut(atoms: list[str], start: int, room: int) -> int:
    """Where to end a chunk of at most `room` characters without a space at either side of the cut."""
    fits, used = start, 0
    while used + len(atoms[fits]) <= room:
        used += len(atoms[fits])
        fits += 1
    # a run of spaces longer than a line cannot be kept whole, cut it where the line is full
    return next((i for i in range(fits, start, -1) if not atoms[i - 1].isspace() and not atoms[i].isspace()), fits)


def _encoding_error(message: str) -> RodokmenError:
    return RodokmenError("gedcom_encoding", message, hint=ENCODING_HINT)


def _invalid(message: str) -> RodokmenError:
    return RodokmenError("gedcom_invalid", message, hint=INVALID_HINT)
