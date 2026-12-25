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
from collections.abc import Collection, Iterable, Iterator, Mapping
from html.parser import HTMLParser
from itertools import combinations
from pathlib import Path
from typing import Final, NamedTuple, cast, override
from urllib.parse import unquote

from rodokmen.rules.name_claims import Mark, NameOwners, Span
from rodokmen.rules.name_text import WORD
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
_PERSON_ID: Final = re.compile(r"os-\d+")
_DEAD_CARD: Final = re.compile(r"/osoba/(os-\d+)/")  # the whole address
_LINE_CARD: Final = re.compile(r"/rod/(pj-\d+)/")
_BORN: Final = re.compile(r", rozen[áý] (?P<surname>[^\W\d_]+)")
_YEARS: Final = re.compile(r"(?:[\W\d_]|\b(?:asi|před|po)\b)*")  # „1801–1870“, „† před 1827“
_OWN_TITLES: Final = frozenset({"h1", "title"})
_WHOSE: Final = "data-os"  # IDs of people named in the element, next to the text or in an attribute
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
_LONG_NAME: Final = 4  # words
_AROUND: Final = 12  # letters on each side of a name in the search
_COLOUR: Final = re.compile(r"#[0-9A-Fa-f]{3,8}")
_FEW: Final = 8  # a list of single words up to this long may be one name in parts


class Unreadable(Exception):
    """Why the file cannot be checked, in Czech."""


class Known(NamedTuple):
    """What a link has to say, exactly, to prove whose name it is. Without it nothing is proved."""

    dead: Mapping[str, Collection[str]]  # the names of each dead person
    lines: Mapping[str, str]  # the label of each line
    owners: NameOwners | None = None

    def mark(self, said: str, person: str) -> Mark | None:
        """Where `said`, which the page says to be of that dead person, says their name; it may be declined and among
        other words, but only once. The given name alone will do when nothing else is said."""
        names = self.dead.get(person, ())
        if says_only_name(said, names):
            return Mark(0, _letters(said), person)
        given = says_only_name(said, {name.split()[0] for name in names})
        place = (0, len(said)) if given else self.owners.only(said, person) if self.owners is not None else None
        return place and Mark(_letters(said[: place[0]]), _letters(said[: place[1]]), person, exact=False)


_NOTHING: Final = Known({}, {})


class Block(NamedTuple):
    where: str
    texts: tuple[str, ...]  # the ways to read it: words split by tags joined, and apart
    marked: str = ""  # with `{os-…}` before a link to a private person and without links to the others
    region: frozenset[str] = frozenset()  # tags around it
    rest: tuple[str, ...] = ()  # the pieces of it that are not in links to people and family lines
    whole: bool = False  # made of two pieces that only together may be a name: a part of it says nothing
    marks: tuple[Mark, ...] = ()  # links that prove whose name they say; counted in letters without the spaces
    row: tuple[int, int] | None = None  # which table and which row of the page it is in


class FileText(NamedTuple):
    raw: str  # the whole file, decoded: for IDs and addresses
    blocks: tuple[Block, ...]
    links: tuple[tuple[str, str], ...] = ()  # (where, address)
    data: tuple[object, ...] = ()  # parsed JSON
    rows: tuple[tuple[Block, ...], ...] = ()  # the cells of the rows of tables


def read_file(path: Path, private: Collection[str], known: Known = _NOTHING) -> FileText:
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
        return _pagefind(path, _unpacked(data), private, known)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise Unreadable("není text v UTF-8") from exc
    match path.suffix:
        case ".html" | ".svg":
            card = _PERSON_PAGE.search(path.as_posix())
            return read_html(text, private, known=known, card=card[1] if card else None)
        case ".json":
            return _json(text, private, known)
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


def _pagefind(path: Path, data: bytes, private: Collection[str], known: Known) -> FileText:
    if path.suffix == ".pf_fragment":
        try:
            return _json(data.decode("utf-8"), private, known)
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


def _json(text: str, private: Collection[str], known: Known = _NOTHING) -> FileText:
    try:
        value: object = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise Unreadable("není platný JSON") from exc
    return FileText(decoded(text), tuple(_json_blocks(value, private, known)), tuple(_json_links(value)), (value,))


def _json_blocks(value: object, private: Collection[str], known: Known, key: str = "json",
                 marks: tuple[Mark, ...] = ()) -> Iterator[Block]:  # fmt: skip
    if isinstance(value, str):
        first, *others = _string(value, key, private)
        yield first._replace(marks=marks)
        yield from others
    elif isinstance(value, dict):
        fields = cast(dict[str, object], value)
        yield from _in_parts(list(fields.values()), key)
        proved = {n: of_id(fields, v, private, known) for n, v in fields.items() if isinstance(v, str)}
        by_text = _agreed((str(fields[name]).strip(), marks) for name, marks in proved.items())
        yield from _in_two([v for v in fields.values() if isinstance(v, str)], key, by_text)
        for name, item in fields.items():
            yield _block(key, name)
            if _PERSON_ID.fullmatch(name) and isinstance(item, dict):  # „{"os-0012": {"name": "Jan Tichý"}}“
                item = {"id": name, **cast(dict[str, object], item)}
            yield from _json_blocks(item, private, known, name, proved.get(name, ()))
    elif isinstance(value, list):
        items = cast(list[object], value)
        if len(items) <= _FEW:
            yield from _in_parts(items, key)
        for item in items:
            yield from _json_blocks(item, private, known, key)


def of_id(fields: dict[str, object], said: str, private: Collection[str], known: Known) -> tuple[Mark, ...]:
    """The whole value is proved by the `id` next to it, if it says exactly a name of that dead person."""
    id = fields.get("id")
    if not isinstance(id, str) or id in private or not says_only_name(said, known.dead.get(id, ())):
        return ()
    return (Mark(0, _letters(said), id),)


def _in_parts(values: list[object], where: str) -> Iterator[Block]:
    """A name in parts, `{"given": "Jan", "surname": "Novák"}`."""
    words = [v for v in values if isinstance(v, str) and v and not re.search(r"\s", v)]
    words = [v for v in words if not _COLOUR.fullmatch(v)]
    if len(words) > 1:
        yield _block(where, " ".join(words))


def _in_two(texts: list[str], where: str, marks: Mapping[str, tuple[Mark, ...]] | None = None) -> Iterator[Block]:
    """Every two short texts that may be a given name and a surname, „Eva Marie“ and „Nováková“."""
    marks = marks or {}
    short = [t for t in dict.fromkeys(x.strip() for x in texts) if _NAMEFUL.fullmatch(t) and len(t.split()) <= 3]
    if len(short) <= _FEW:
        for first, second in combinations(short, 2):
            shift = _letters(first)
            of_second = (m._replace(start=m.start + shift, end=m.end + shift) for m in marks.get(second, ()))
            yield _block(where, f"{first} {second}")._replace(whole=True, marks=(*marks.get(first, ()), *of_second))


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


def read_html(text: str, private: Collection[str], where: str = "text", known: Known = _NOTHING,
              card: str | None = None) -> FileText:  # fmt: skip
    """`card` is whose own page it is; its title says their name."""
    page = _Page(private, where, known, card)
    page.feed(text)
    page.close()
    page.flush()
    return FileText(decoded(text), tuple(page.blocks), tuple(page.links), tuple(page.data), tuple(page.rows))


def says_only_name(said: str, names: Iterable[str]) -> bool:
    """One of the names, the surname they were born with and years, nothing else."""
    names = tuple(names)
    for name in names:
        if said.startswith(name):
            born = _BORN.match(said, len(name))
            if born and not any(born["surname"] in other.split() for other in names):
                continue
            if _YEARS.fullmatch(said, born.end() if born else len(name)):
                return True
    return False


def placed(block: Block, text: str) -> tuple[Mark, ...]:
    """The marks of the block where they are in one of its readings; none when its letters are not the same."""
    if not block.marks:
        return ()
    letters = [i for i, char in enumerate(text) if not char.isspace()]
    if [text[i] for i in letters] != [char for char in block.texts[0] if not char.isspace()]:
        return ()
    return tuple(m._replace(start=letters[m.start], end=letters[m.end - 1] + 1) for m in block.marks)


def marked_as(page: FileText, blocks: Iterable[Block]) -> tuple[Block, ...]:
    """Blocks of the search with the marks of the page they were made of: the search has no links. A name is the marked
    one when the letters around it are the same as on the page; the search puts only full stops between them."""
    whole = _agreed((_spelled(b)[0], _by_letters(b)) for b in page.blocks)
    text: list[str] = []
    length = 0
    marks: list[Mark] = []
    for one in page.blocks:
        if one.where == "text":
            marks += [m._replace(start=length + m.start, end=length + m.end) for m in _by_letters(one)]
            text.append(_spelled(one)[0])
            length += len(text[-1])
    return tuple(_marked_as(whole, "".join(text), marks, block) for block in blocks)


def _marked_as(whole: Mapping[str, tuple[Mark, ...]], text: str, marked: list[Mark], block: Block) -> Block:
    """`whole` are the marks of the blocks of the page by all they say, `marked` those in the `text` of the page."""
    said, places = _spelled(block)

    def there(mark: Mark, start: int, end: int) -> Mark:
        return mark._replace(start=places[start], end=places[end - 1] + 1)

    if said and (marks := whole.get(said)):
        return block._replace(marks=tuple(there(m, *m.span) for m in marks))
    found: dict[Span, set[Mark]] = {}
    for mark in marked:
        name = text[mark.start : mark.end]
        before, after = text[max(0, mark.start - _AROUND) : mark.start], text[mark.end : mark.end + _AROUND]
        start = said.find(name)
        while start >= 0:
            end = start + len(name)
            # the search leaves out the menu and the foot of the page, so nothing may stand around the name there
            left, right = said[max(0, start - _AROUND) : start], said[end : end + _AROUND]
            same = left.endswith(before) or (len(left) == start and before.endswith(left))
            same = same and (right.startswith(after) or (end + len(right) == len(said) and after.startswith(right)))
            if same and min(len(left), len(before)) + min(len(right), len(after)) >= _AROUND:
                one = there(mark, start, end)
                found.setdefault(one.span, set()).add(one)
            start = said.find(name, start + 1)
    return block._replace(marks=tuple(m for at in sorted(found) if len(found[at]) == 1 for m in found[at]))


def _by_letters(block: Block) -> tuple[Mark, ...]:
    """The marks of a block, counted in its letters and digits only."""
    places = _spelled(block)[1] if block.marks else []
    found: list[Mark] = []
    for mark in block.marks:
        inside = [n for n, place in enumerate(places) if mark.start <= place < mark.end]
        if inside:
            found.append(mark._replace(start=inside[0], end=inside[-1] + 1))
    return tuple(found)


def _spelled(block: Block) -> tuple[str, list[int]]:
    """The letters and digits of a block and where they are, counted as in a mark."""
    solid = "".join(block.texts[0].split())
    places = [i for i, char in enumerate(solid) if char.isalnum()]
    return "".join(solid[i] for i in places), places


def _letters(text: str) -> int:
    return sum(not char.isspace() and char not in (_JOIN, _LINE) for char in text)


def _marks_of(cells: list[Block]) -> dict[str, tuple[Mark, ...]]:
    """By the text of the cell; none when another cell says the same without them."""
    return _agreed((cell.texts[0].strip(), cell.marks) for cell in cells)


def _agreed(marked: Iterable[tuple[str, tuple[Mark, ...]]]) -> dict[str, tuple[Mark, ...]]:
    found: dict[str, set[tuple[Mark, ...]]] = {}
    for text, marks in marked:
        found.setdefault(text, set()).add(marks)
    return {text: next(iter(marks)) for text, marks in found.items() if len(marks) == 1}


class _Scope(NamedTuple):
    depth: int  # how many elements are open, with this one
    start: int  # the first part of the block that is in it
    persons: tuple[str, ...]


class _Page(HTMLParser):
    def __init__(self, private: Collection[str], where: str, known: Known, card: str | None = None) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self.links: list[tuple[str, str]] = []
        self.data: list[object] = []
        self._private = private
        self._where = where
        self._known = known
        self._card = card
        self._begun: tuple[int, str] | None = None  # the link that is open: its first part and its address
        self._hidden: list[str] = []  # of the link to somebody dead that is open
        self._marks: list[Mark] = []  # of the block
        self._scopes: list[_Scope] = []  # elements that say whose name is in them
        self._open: list[str] = []
        self._parts: list[str] = []
        self._marked: list[str] = []
        self._link: bool | None = None  # inside a link to a person: is it a private one?
        self._rest: list[str] = []
        self._named = False  # inside a link to a person or a family line
        self.rows: list[tuple[Block, ...]] = []
        self._cells: list[Block] | None = None  # of the row that is open
        self._row = (0, 0)  # how many tables and rows have begun
        self._code: str | None = None  # of the script or style that is open

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._separate(tag)
        if tag not in _VOID:
            self._open.append(tag)
        values = {name: value for name, value in attrs if value}
        said_of = tuple(values.get(_WHOSE, "").split())
        if said_of and tag not in _VOID:
            self._scopes.append(_Scope(len(self._open), len(self._parts), said_of))
        for name, value in values.items():
            if name in ("class", "id"):
                continue
            first, *others = _string(value, f"<{tag} {name}>", self._private)
            self.blocks += (first._replace(marks=self._places(value, said_of)), *others)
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
        if tag == "a":
            self._begun = len(self._parts), values.get("href", "")
        if tag == "table":
            self._row = self._row[0] + 1, self._row[1]
        if tag == "tr":
            self._cells = []
            self._row = self._row[0], self._row[1] + 1
        if tag in ("script", "style"):
            self._code = values.get("type", "") if tag == "script" else "css"

    @override
    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag in self._open and self._scopes:
            closed = len(self._open) - self._open[::-1].index(tag)
            for scope in [s for s in self._scopes if s.depth >= closed]:
                self._mark(scope.start, scope.persons)
                self._scopes.remove(scope)
        self._separate(tag)
        if tag == "a":
            self._link, self._named = None, False
            if self._begun is not None and not self._prove(*self._begun) and self._names_another(self._begun[1]):
                self._marked += self._hidden
            self._hidden.clear()
            self._begun = None
        if tag == "tr" and self._cells is not None:
            self.rows.append(tuple(self._cells))
            self.blocks += _in_two([cell.texts[0] for cell in self._cells], "<tr>", _marks_of(self._cells))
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
            (self._hidden if self._link is False else self._marked).append(data)
            if not self._named:
                self._rest.append(data)
        elif self._code.endswith("json"):
            found = _json(data, self._private, self._known)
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

    def _prove(self, start: int, address: str) -> bool:
        """Mark the link that ends here if its address and all it says agree with the database."""
        if person := _DEAD_CARD.fullmatch(address):
            self._mark(start, (person[1],))
            said = " ".join("".join(self._parts[start:]).replace(_JOIN, " ").replace(_LINE, " ").split())
            place = self._places(said, (person[1],))
            return (
                bool(place) and not place[0].start and _YEARS.fullmatch("".join(said.split()), place[0].end) is not None
            )
        inside = "".join(self._parts[start:])
        said = " ".join(inside.replace(_JOIN, " ").replace(_LINE, " ").split())
        if (line := _LINE_CARD.fullmatch(address)) and said and said == self._known.lines.get(line[1]):
            begin = _letters("".join(self._parts[:start]))
            self._marks.append(Mark(begin, begin + _letters(inside), None))
            return True
        return False

    def _mark(self, start: int, persons: Collection[str]) -> None:
        """Mark the names of `persons` in the parts of the block from `start` on."""
        inside = _SPACE.sub(" ", "".join(self._parts[start:]).replace(_LINE, "\n"))
        begin = _letters("".join(self._parts[:start]))
        for joint in ("", " "):  # „Jan<b>a</b>“ and „Jan</b><b>Tichý“
            if marks := self._places(inside.replace(_JOIN, joint).strip(), persons):
                self._marks += [m._replace(start=begin + m.start, end=begin + m.end) for m in marks]
                return

    def _places(self, said: str, persons: Collection[str]) -> tuple[Mark, ...]:
        marks = (self._known.mark(said, person) for person in persons if person not in self._private)
        return tuple(mark for mark in marks if mark is not None)

    def _names_another(self, address: str) -> bool:
        """Whether a link to somebody dead says a name that is not theirs."""
        person = _PERSON_PAGE.search(decoded(address))
        names = self._known.dead.get(person[1], ()) if person else ()
        words = WORD.findall(_SPACE.sub(" ", "".join(self._hidden)))
        own = {word for name in names for word in WORD.findall(name)}
        return 1 < len(words) <= _LONG_NAME and all(word[0].isupper() for word in words) and not own.issuperset(words)

    def _of_card(self, text: str) -> tuple[Mark, ...]:
        """The heading of the page of a dead person that says their name and nothing else."""
        if self._card is None or self._card in self._private or _OWN_TITLES.isdisjoint(self._open):
            return ()
        said = " ".join(text.replace(_JOIN, " ").replace(_LINE, " ").split())
        if not says_only_name(said.split(" · ")[0], self._known.dead.get(self._card, ())):
            return ()
        return (Mark(0, _letters(said.split(" · ")[0]), self._card),)

    def flush(self) -> None:
        # a new line in the source is a space on the page, so it must not end a sentence here
        for i, scope in enumerate(self._scopes):
            self._mark(scope.start, scope.persons)
            self._scopes[i] = scope._replace(start=0)
        text = _SPACE.sub(" ", "".join(self._parts)).strip()
        self._hidden.clear()
        marked = _SPACE.sub(" ", "".join(self._marked)).strip()
        rest = tuple(x for x in (_SPACE.sub(" ", part).strip() for part in "".join(self._rest).split(_JOIN)) if x)
        marks = tuple(dict.fromkeys(self._marks)) or self._of_card(text)
        self._marks.clear()
        self._begun = None  # a link over more blocks proves nothing
        self._parts.clear()
        self._marked.clear()
        self._rest.clear()
        if text.strip(f"{_JOIN}{_LINE} "):
            tight = text.replace(_LINE, "\n")
            self.blocks.append(_block(
                self._where, tight.replace(_JOIN, ""), tight.replace(_JOIN, " "),
                marked.replace(_JOIN, " ").replace(_LINE, "\n\n"), frozenset(self._open),
                rest,
            )._replace(marks=marks, row=None if self._cells is None else self._row))  # fmt: skip
            if self._cells is not None:
                self._cells.append(self.blocks[-1])
