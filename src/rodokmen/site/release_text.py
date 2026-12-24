"""Everything a file of the release says, for the check of the release (plan 6, task 18).

The check must not depend on how the website was made, so this reads bytes: entities, percent-encoding and escapes of
JSON and JavaScript are resolved, words split by inline tags are put together, and what does not belong together is a
block of its own. A file that cannot be read raises `Unreadable`; it must not pass as an empty one.
"""

import functools
import gzip
import html
import json
import re
import unicodedata
import zlib
from collections.abc import Collection, Iterator
from html.parser import HTMLParser
from itertools import combinations
from pathlib import Path
from typing import Final, NamedTuple, cast, override
from urllib.parse import unquote

from rodokmen.site.cbor import cbor_texts

TEXT_SUFFIXES: Final = frozenset({".html", ".css", ".js", ".json", ".svg"})
_PAGEFIND: Final = b"pagefind_dcd"
_WASM: Final = b"\0asm"
_INLINE_TAGS: Final = (
    "a abbr b bdi bdo cite code data del dfn em font i ins kbd label mark q s samp small span strong sub sup time "
    "tspan u var wbr"
)
_INLINE: Final = frozenset(_INLINE_TAGS.split())
_VOID_TAGS: Final = "area base br col embed hr img input link meta source track wbr"
_VOID: Final = frozenset(_VOID_TAGS.split())
_PERSON_PAGE: Final = re.compile(r"/osoba/(os-\d+)(?:/|$)")
_LINE_PAGE: Final = re.compile(r"/rod/pj-\d+/")
_LINKS: Final = frozenset({"href", "src", "action", "poster", "data", "xlink:href"})

_ESCAPE: Final = re.compile(
    r"\\(?:u\{(?P<long>[0-9A-Fa-f]{1,6})\}|u(?P<four>[0-9A-Fa-f]{4})|x(?P<two>[0-9A-Fa-f]{2})|(?P<one>[nrtbfv\"'`/\\]))"
)
_ENCODED: Final = re.compile(r"[\\&%]")  # what an escape, an entity or a percent-encoding begins with
_CSS_ESCAPE: Final = re.compile(r"\\([0-9A-Fa-f]{1,6})[ \t\n]?")
_ONE: Final = {"n": "\n", "r": "\n", "t": "\t", "b": " ", "f": " ", "v": " "}
_ROUNDS: Final = 5  # an escaped text inside an escaped text…
# a quote that begins or ends a string stands next to code; one inside a sentence does not
_QUOTE: Final = re.compile(r"(?<=[=(,:\[{+?&|;!>}])[\"'`]|[\"'`](?=[)\],;:}+.?&|=!])|^[\"'`]|[\"'`]$", re.M)
_NEIGHBOURS: Final = re.compile(
    r"(?P<q>[\"'`])(?P<a>[^\W\d_][^\"'`\s]*)(?P=q)\s*[,+]\s*(?:[\"']?[\w$-]+[\"']?\s*:\s*)?"
    r"(?=(?P<r>[\"'`])(?P<b>[^\W\d_][^\"'`\s]*)(?P=r))"
)
_MARKUP: Final = re.compile(r"</?[A-Za-z]")
_SPACE: Final = re.compile(r"\s+")
_GLUED: Final = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_NAMEFUL: Final = re.compile(r"[^\W\d_][^\d_,;:!?]{0,40}")
_FEW: Final = 8  # a list of single words up to this long may be one name in parts


class Unreadable(Exception):
    """Why the file cannot be checked, in Czech."""


class Block(NamedTuple):
    where: str
    texts: tuple[str, ...]  # the ways to read it: words split by tags joined, and apart
    marked: str = ""  # with `{os-…}` before a link to a private person and without links to the others
    region: frozenset[str] = frozenset()  # tags around it
    rest: tuple[str, ...] = ()  # the pieces of it that are not in links to people and family lines
    whole: bool = False  # made of two pieces that only together may be a name: a part of it says nothing


class FileText(NamedTuple):
    raw: str  # the whole file, decoded: for IDs and addresses
    blocks: tuple[Block, ...]
    links: tuple[tuple[str, str], ...] = ()  # (where, address)
    data: tuple[object, ...] = ()  # parsed JSON
    rows: tuple[tuple[Block, ...], ...] = ()  # the cells of the rows of tables


def read_file(path: Path, private: Collection[str]) -> FileText:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise Unreadable(f"nejde přečíst: {exc.strerror}") from exc
    if path.suffix == ".woff2":
        return _binary(data, b"wOF2")
    if path.suffix == ".wasm":
        return _binary(data, _WASM)
    if path.suffix == ".pagefind":
        return _binary(_unpacked(data), _WASM)
    if path.suffix.startswith(".pf_"):
        return _pagefind(path, _unpacked(data), private)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise Unreadable("není text v UTF-8") from exc
    match path.suffix:
        case ".html" | ".svg":
            return read_html(text, private)
        case ".json":
            return _json(text, private)
        case ".css":
            return FileText(decoded(_css(text)), tuple(_code(_css(text), "css", private)))
        case _:
            return FileText(decoded(text), tuple(_code(text, "js", private)))


def decoded(text: str) -> str:
    """Without entities, percent-encoding and escapes, however deep."""
    if text.isascii() and not _ENCODED.search(text):
        return text
    for _ in range(_ROUNDS):
        plain = unquote(html.unescape(_ESCAPE.sub(_unescape, text)))
        if plain == text:
            break
        text = plain
    # escapes of a character outside the basic plane come as two halves
    text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return unicodedata.normalize("NFC", text)


def _unescape(m: re.Match[str]) -> str:
    if one := m["one"]:
        return _ONE.get(one, one)
    code = int(m["long"] or m["four"] or m["two"], 16)
    return chr(code) if code <= 0x10FFFF else "\ufffd"


def _css(text: str) -> str:
    return _CSS_ESCAPE.sub(lambda m: chr(min(int(m[1], 16), 0x10FFFF)), text)


def _binary(data: bytes, magic: bytes) -> FileText:
    if not data.startswith(magic):
        raise Unreadable("obsah neodpovídá příponě")
    return FileText("", ())


def _unpacked(data: bytes) -> bytes:
    try:
        plain = gzip.decompress(data)
    except (OSError, EOFError, zlib.error) as exc:
        raise Unreadable("nejde rozbalit") from exc
    if not plain.startswith(_PAGEFIND):
        raise Unreadable("není soubor hledání (pagefind)")
    return plain.removeprefix(_PAGEFIND)


def _pagefind(path: Path, data: bytes, private: Collection[str]) -> FileText:
    if path.suffix == ".pf_fragment":
        try:
            return _json(data.decode("utf-8"), private)
        except UnicodeDecodeError as exc:
            raise Unreadable("není text v UTF-8") from exc
    try:
        texts = cbor_texts(data)
    except ValueError as exc:
        raise Unreadable(f"index hledání nejde přečíst: {exc}") from exc
    return FileText(decoded("\n".join(texts)), tuple(_plain(t, "index", private) for t in texts))


def _block(where: str, tight: str, loose: str | None = None, marked: str = "",
           region: frozenset[str] = frozenset(), rest: tuple[str, ...] = ()) -> Block:  # fmt: skip
    return Block(where, _readings(tight, tight if loose is None else loose), decoded(marked), region, rest)


@functools.lru_cache(maxsize=1 << 15)  # keys of JSON and pieces of code come again and again
def _readings(tight: str, loose: str) -> tuple[str, ...]:
    readings = [tight, loose]
    readings += [decoded(r) for r in readings]
    readings += [_GLUED.sub(" ", r) for r in readings]
    return tuple(dict.fromkeys(readings))


def _plain(text: str, where: str, private: Collection[str]) -> Block:
    return _block(where, text)


# ---------------------------------------------------------------- JSON and code


def _json(text: str, private: Collection[str]) -> FileText:
    try:
        value: object = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise Unreadable("není platný JSON") from exc
    return FileText(decoded(text), tuple(_json_blocks(value, private)), tuple(_json_links(value)), (value,))


def _json_blocks(value: object, private: Collection[str], key: str = "json") -> Iterator[Block]:
    if isinstance(value, str):
        yield from _string(value, key, private)
    elif isinstance(value, dict):
        fields = cast(dict[str, object], value)
        yield from _in_parts(list(fields.values()), key)
        yield from _in_two([v for v in fields.values() if isinstance(v, str)], key)
        for name, item in fields.items():
            yield _block(key, name)
            yield from _json_blocks(item, private, name)
    elif isinstance(value, list):
        items = cast(list[object], value)
        if len(items) <= _FEW:
            yield from _in_parts(items, key)
        for item in items:
            yield from _json_blocks(item, private, key)


def _in_parts(values: list[object], where: str) -> Iterator[Block]:
    """A name in parts, `{"given": "Jan", "surname": "Novák"}`."""
    words = [v for v in values if isinstance(v, str) and v and not re.search(r"\s", v)]
    if len(words) > 1:
        yield _block(where, " ".join(words))


def _in_two(texts: list[str], where: str) -> Iterator[Block]:
    """Every two short texts that may be a given name and a surname, „Eva Marie“ and „Nováková“."""
    short = [t for t in dict.fromkeys(x.strip() for x in texts) if _NAMEFUL.fullmatch(t) and len(t.split()) <= 3]
    if len(short) <= _FEW:
        for first, second in combinations(short, 2):
            yield _block(where, f"{first} {second}")._replace(whole=True)


def _json_links(value: object) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        if re.fullmatch(r"/[\w./%-]*(?:[?#]\S*)?", value):
            yield "json", value
    elif isinstance(value, dict | list):
        items = cast(dict[str, object], value).values() if isinstance(value, dict) else cast(list[object], value)
        for item in items:
            yield from _json_links(item)


def _string(text: str, where: str, private: Collection[str]) -> Iterator[Block]:
    yield _plain(text, where, private)
    if _MARKUP.search(plain := decoded(text)):
        yield from read_html(plain, private, where).blocks


def _code(text: str, where: str, private: Collection[str]) -> Iterator[Block]:
    """Strings and comments of a script or a style. No parser: a string is what stands between two quotes, and the
    code in between is read as well."""
    for m in _NEIGHBOURS.finditer(text):
        yield _block(where, f"{m['a']} {m['b']}")
    for part in _QUOTE.split(text):
        if part.strip():
            yield from _string(part, where, private)


# ---------------------------------------------------------------- HTML and SVG

_JOIN: Final = "\0"  # an inline tag was here
_LINE: Final = "\1"  # <br>


def read_html(text: str, private: Collection[str], where: str = "text") -> FileText:
    page = _Page(private, where)
    page.feed(text)
    page.close()
    page.flush()
    return FileText(decoded(text), tuple(page.blocks), tuple(page.links), tuple(page.data), tuple(page.rows))


class _Page(HTMLParser):
    def __init__(self, private: Collection[str], where: str) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self.links: list[tuple[str, str]] = []
        self.data: list[object] = []
        self._private = private
        self._where = where
        self._open: list[str] = []
        self._parts: list[str] = []
        self._marked: list[str] = []
        self._link: bool | None = None  # inside a link to a person: is it a private one?
        self._rest: list[str] = []
        self._named = False  # inside a link to a person or a family line
        self.rows: list[tuple[Block, ...]] = []
        self._cells: list[Block] | None = None  # of the row that is open
        self._code: str | None = None  # of the script or style that is open

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._separate(tag)
        if tag not in _VOID:
            self._open.append(tag)
        values = {name: value for name, value in attrs if value}
        for name, value in values.items():
            if name in ("class", "id"):
                continue
            self.blocks.extend(_string(value, f"<{tag} {name}>", self._private))
            if name in _LINKS:
                self.links.append((f"<{tag} {name}>", value))
        if srcset := values.get("srcset"):
            self.links += [(f"<{tag} srcset>", part.split()[0]) for part in srcset.split(",") if part.split()]
        if tag == "a" and (person := _PERSON_PAGE.search(decoded(values.get("href", "")))):
            self._link = person[1] in self._private
            self._named = True
            if self._link:
                self._marked.append(f" {{{person[1]}}} ")
        elif tag == "a" and _LINE_PAGE.search(decoded(values.get("href", ""))):
            self._named = True
        if tag == "tr":
            self._cells = []
        if tag in ("script", "style"):
            self._code = values.get("type", "") if tag == "script" else "css"

    @override
    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    @override
    def handle_endtag(self, tag: str) -> None:
        self._separate(tag)
        if tag == "a":
            self._link, self._named = None, False
        if tag == "tr" and self._cells is not None:
            self.rows.append(tuple(self._cells))
            self.blocks += _in_two([cell.texts[0] for cell in self._cells], "<tr>")
            self._cells = None
        if tag in ("script", "style"):
            self._code = None
        if tag in self._open:
            while self._open.pop() != tag:
                pass

    @override
    def handle_data(self, data: str) -> None:
        if self._code is None:
            self._parts.append(data)
            if self._link is not False:
                self._marked.append(data)
            if not self._named:
                self._rest.append(data)
        elif self._code.endswith("json"):
            found = _json(data, self._private)
            self.blocks += found.blocks
            self.links += found.links
            self.data += found.data
        else:
            self.blocks += _code(_css(data) if self._code == "css" else data, "<script>", self._private)

    @override
    def handle_comment(self, data: str) -> None:
        self.blocks += _string(data, "<!-- -->", self._private)

    @override
    def handle_decl(self, decl: str) -> None:
        self.blocks.append(_block("<!>", decl))

    @override
    def handle_pi(self, data: str) -> None:
        self.blocks += _string(data, "<?>", self._private)

    @override
    def unknown_decl(self, data: str) -> None:
        self.blocks += _string(data, "<![", self._private)

    def _separate(self, tag: str) -> None:
        if tag == "br":
            self._parts.append(_LINE)
            self._marked.append(_LINE)
            self._rest.append(_JOIN)
        elif tag in _INLINE:
            self._parts.append(_JOIN)
            self._marked.append(_JOIN)
            self._rest.append(_JOIN)
        else:
            self.flush()

    def flush(self) -> None:
        # a new line in the source is a space on the page, so it must not end a sentence here
        text = _SPACE.sub(" ", "".join(self._parts)).strip()
        marked = _SPACE.sub(" ", "".join(self._marked)).strip()
        rest = tuple(x for x in (_SPACE.sub(" ", part).strip() for part in "".join(self._rest).split(_JOIN)) if x)
        self._parts.clear()
        self._marked.clear()
        self._rest.clear()
        if text.strip(f"{_JOIN}{_LINE} "):
            tight = text.replace(_LINE, "\n")
            self.blocks.append(_block(
                self._where, tight.replace(_JOIN, ""), tight.replace(_JOIN, " "),
                marked.replace(_JOIN, " ").replace(_LINE, "\n\n"), frozenset(self._open),
                rest,
            ))  # fmt: skip
            if self._cells is not None:
                self._cells.append(self.blocks[-1])
