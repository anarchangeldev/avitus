"""GEDCOM lines: decoding, reading and writing (invented people only)."""

import itertools
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.gedcom.lines import GedcomVersion, GedNode, decode, parse, serialize

DATA = Path(__file__).parent.parent / "data" / "gedcom"


def head(version: GedcomVersion) -> GedNode:
    return GedNode(tag="HEAD", children=(GedNode(tag="GEDC", children=(GedNode(tag="VERS", value=version),)),))


def written(node: GedNode, version: GedcomVersion) -> bytes:
    return serialize([head(version), GedNode(tag="INDI", xref="@I1@", children=(node,))], version)


def reread(node: GedNode, version: GedcomVersion) -> GedNode:
    return parse(written(node, version)).records[1].children[0]


def doc(*lines: str, eol: str = "\n") -> bytes:
    header = ("0 HEAD", "1 GEDC", "2 VERS 5.5.1")
    return (eol.join((*header, *lines, "0 TRLR")) + eol).encode()


def error_of(data: bytes) -> RodokmenError:
    with pytest.raises(RodokmenError) as e:
        parse(data)
    return e.value


@pytest.mark.parametrize(
    ("name", "encoding"),
    [
        ("utf8_bom.ged", "utf-8"),
        ("utf16le.ged", "utf-16"),
        ("ansi_bk.ged", "cp1250"),
        ("conc_split_multibyte.ged", "utf-8"),
    ],
)
def test_reads_czech_name(name: str, encoding: str) -> None:
    f = parse((DATA / name).read_bytes())
    assert f.records[1].text("NAME") == "Václav /Čermák/"
    assert (f.encoding, f.version, f.warnings) == (encoding, GedcomVersion.V551, ())
    assert [r.tag for r in f.records] == ["HEAD", "INDI"]


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
def test_utf16_without_bom_is_recognised(encoding: str) -> None:
    data = doc("0 @I1@ INDI", "1 NAME Václav /Čermák/").decode().encode(encoding)
    assert parse(data).records[1].text("NAME") == "Václav /Čermák/"


@pytest.mark.parametrize(
    "data",
    [
        (DATA / "ansel.ged").read_bytes(),
        b"0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME \xc8ermak\n0 TRLR\n",
        b"0 HEAD\n1 CHAR ANSI\n1 NOTE \x81\n0 TRLR\n",  # byte undefined in Windows-1250
        b"\xef\xbb\xbf0 HEAD\n1 CHAR ANSI\n1 NOTE \xe8\n0 TRLR\n",  # the BOM promises UTF-8
        b"\xff\xfe0\x00\x00",  # odd number of bytes
        "0 HEAD\n0 TRLR\n".encode("utf-32-le"),
    ],
    ids=["ansel", "bad-utf8", "bad-cp1250", "bom-not-utf8", "bad-utf16", "utf32"],
)
def test_undecodable_is_an_error(data: bytes) -> None:
    error = error_of(data)
    assert error.code == "gedcom_encoding"
    assert error.hint


def test_decode_joins_conc_and_keeps_empty_values_apart() -> None:
    data = b"0 HEAD\r\n1 NOTE\r\n2 CONC ab\r\n2 CONC  c \r\n2 CONC\r\n2 CONC d\r\n"
    assert decode(data) == ("0 HEAD\n1 NOTE ab c d", "utf-8")


def test_reads_v7() -> None:
    f = parse((DATA / "v7_minimal.ged").read_bytes())
    person = f.records[1]
    assert f.version is GedcomVersion.V7
    assert person.xref == "@I1@"
    assert person.text("NOTE") == "@start of a note\n@second line a@b\n\nend"
    assert person.text("FAMS") == "@F1@"


def test_node_lookup() -> None:
    node = GedNode(tag="INDI", children=(GedNode(tag="NAME", value="a"), GedNode(tag="NAME", value="b")))
    assert node.first("NAME") == node.children[0]
    assert node.all("NAME") == node.children
    assert (node.first("SEX"), node.all("SEX"), node.text("SEX")) == (None, (), None)


def test_lone_cr_and_blank_lines() -> None:
    f = parse(doc("0 @I1@ INDI", "", "1 SEX F", "   ", eol="\r"))
    assert f.records[1].text("SEX") == "F"
    assert len(f.warnings) == 1
    assert "2×" in f.warnings[0] and "řádek 5" in f.warnings[0]


def test_line_without_level_continues_the_value() -> None:
    f = parse(doc("0 @I1@ INDI", "1 NOTE first", "1920 moved away", "2 CONT third", "dětí: a@@b", "1 SEX M"))
    assert f.records[1].text("NOTE") == "first\n1920 moved away\nthird\ndětí: a@b"
    assert f.records[1].text("SEX") == "M"
    assert len(f.warnings) == 2


@pytest.mark.parametrize(
    ("data", "line"),
    [
        (doc("0 @I1@ INDI", "2 DATE 1900"), "5"),
        (doc("1 NOTE a", "2 CONT b", "3 DATE 1900"), "6"),
        (b"just a text\n", "1"),
        (b"0 @I1@ INDI\n0 TRLR\n", "1"),
        (b"", "HEAD"),
    ],
    ids=["jump", "below-cont", "no-level", "no-head", "empty"],
)
def test_invalid_structure_is_an_error(data: bytes, line: str) -> None:
    error = error_of(data)
    assert error.code == "gedcom_invalid"
    assert line in error.message


@pytest.mark.parametrize(
    ("data", "version", "warnings"),
    [
        (b"0 HEAD\n0 TRLR\n", GedcomVersion.V551, 1),
        (b"0 HEAD\n1 GEDC\n2 VERS 5.5\n0 TRLR\n", GedcomVersion.V551, 0),
        (b"0 HEAD\n1 GEDC\n2 VERS 4.0\n0 TRLR\n", GedcomVersion.V551, 1),
        (b"0 HEAD\n1 GEDC\n2 VERS 7.0.14\n0 TRLR\n", GedcomVersion.V7, 0),
        (b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n", GedcomVersion.V551, 1),
        (b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 TRLR\nrubbish\n\x1a", GedcomVersion.V551, 1),
    ],
    ids=["no-version", "5.5", "unknown", "7.0.x", "no-trailer", "after-trailer"],
)
def test_version_and_trailer(data: bytes, version: GedcomVersion, warnings: int) -> None:
    f = parse(data)
    assert f.version is version
    assert len(f.warnings) == warnings
    assert [r.tag for r in f.records] == ["HEAD"]


def test_serialize_is_exact() -> None:
    records = [GedNode(tag="INDI", xref="@I1@", children=(GedNode(tag="NOTE", value="a\r\nb\n\nc"),))]
    text = "0 @I1@ INDI\n1 NOTE a\n2 CONT b\n2 CONT\n2 CONT c\n"
    assert serialize(records, GedcomVersion.V551) == text.encode()
    assert serialize(records, GedcomVersion.V7, bom=True, crlf=True) == (
        b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode()
    )


def test_roundtrip_551_long_note() -> None:
    node = GedNode(tag="NOTE", value="č" * 600)
    assert reread(node, GedcomVersion.V551) == node
    assert max(len(line) for line in written(node, GedcomVersion.V551).decode().split("\n")) <= 255


@pytest.mark.parametrize(
    "value",
    [
        "slovo " * 200,
        " " + "x" * 244 + "   " + "y" * 300 + " ",
        ("a" * 120 + "@") * 6,
        "first\n" + "dlouhý řádek " * 40 + "\n last ",
    ],
    ids=["words", "space-run", "at-signs", "multiline"],
)
def test_551_split_keeps_spaces_and_at_signs(value: str) -> None:
    node = GedNode(tag="NOTE", value=value)
    out = written(node, GedcomVersion.V551).decode()
    assert " CONC " in out
    for line in out.splitlines():
        assert len(line) <= 255
        if " CONC " in line:
            assert not line.split(" CONC ", 1)[1].startswith(" ")
    lines = out.splitlines()
    for before, after in itertools.pairwise(lines):
        if " CONC " in after:
            assert not before.endswith(" ")
            assert (len(before) - len(before.rstrip("@"))) % 2 == 0  # an "@@" pair is never cut
    assert reread(node, GedcomVersion.V551) == node


def test_551_at_signs() -> None:
    assert b"1 EMAI a@@b\n" in written(GedNode(tag="EMAI", value="a@b"), GedcomVersion.V551)
    assert b"1 FAMS @F1@\n" in written(GedNode(tag="FAMS", value="@F1@"), GedcomVersion.V551)
    date = GedNode(tag="DATE", value="BET @#DJULIAN@ 1700 AND @#DJULIAN@ 1701")
    assert b"1 DATE BET @#DJULIAN@ 1700 AND @#DJULIAN@ 1701\n" in written(date, GedcomVersion.V551)
    assert reread(date, GedcomVersion.V551) == date


def test_v7_has_no_conc() -> None:
    node = GedNode(tag="NOTE", value="č" * 600 + "\n@x y@z\n@a@")
    out = written(node, GedcomVersion.V7).decode()
    assert " CONC " not in out
    assert "2 CONT @@x y@z\n2 CONT @@a@\n" in out
    assert reread(node, GedcomVersion.V7) == node


def test_v7_pointer_is_not_escaped() -> None:
    assert b"1 FAMS @F1@\n" in written(GedNode(tag="FAMS", value="@F1@"), GedcomVersion.V7)


@pytest.mark.parametrize("tail", [("2 CONC b",), ("2 CONT x", "2 CONC y")], ids=["conc", "cont"])
def test_conc_after_a_sibling_returns_to_its_level(tail: tuple[str, ...]) -> None:
    f = parse(doc("0 @I1@ INDI", "1 NOTE a", "2 SOUR @S1@", *tail))
    note = f.records[1].children[0]
    assert note.value == ("ab" if len(tail) == 1 else "a\nxy")
    assert note.text("SOUR") == "@S1@"


def test_conc_to_an_outer_node_is_reported() -> None:
    f = parse(doc("0 @I1@ INDI", "1 NOTE a", "2 SOUR @S1@", "2 CONC b"))
    assert len(f.warnings) == 1
    assert "7" in f.warnings[0]


@pytest.mark.parametrize(
    "lines",
    [("1 NOTE a", "5 CONC b"), ("1 NOTE a", "1 CONC b"), ("1 NOTE a", "0 CONC b")],
    ids=["too-deep", "record-without-value", "level-0"],
)
def test_conc_level_jump_is_an_error(lines: tuple[str, str]) -> None:
    error = error_of(doc("0 @I1@ INDI", *lines))
    assert error.code == "gedcom_invalid"
    assert "6" in error.message


def test_adjacent_calendar_escapes_survive() -> None:
    date = GedNode(tag="DATE", value="@#DJULIAN@@#DJULIAN@ a@b")
    assert reread(date, GedcomVersion.V551) == date


def test_empty_value_is_no_value() -> None:
    assert GedNode(tag="NOTE", value="") == GedNode(tag="NOTE")


@pytest.mark.parametrize("line", ["3 kids left", "3 dětí", "12 Main street"])
def test_broken_line_starting_with_a_number_continues_the_value(line: str) -> None:
    f = parse(doc("0 @I1@ INDI", "1 NOTE a", line))
    assert f.records[1].text("NOTE") == f"a\n{line}"


def test_bom_beats_a_declared_ansel() -> None:
    data = "\ufeff0 HEAD\n1 CHAR ANSEL\n1 NOTE č\n0 TRLR\n".encode()
    assert parse(data).records[0].text("NOTE") == "č"


@pytest.mark.parametrize("version", list(GedcomVersion))
@pytest.mark.parametrize("xref", ["@I 1@", "@Č-1@", "@a/b@"])
def test_every_readable_xref_works_as_a_pointer(xref: str, version: GedcomVersion) -> None:
    records = [
        head(version),
        GedNode(tag="INDI", xref=xref),
        GedNode(tag="FAM", xref="@F1@", children=(GedNode(tag="HUSB", value=xref),)),
    ]
    data = serialize(records, version)
    assert f"1 HUSB {xref}\n".encode() in data
    assert parse(data).records == tuple(records)


def test_version_7_without_minor() -> None:
    f = parse(b"0 HEAD\n1 GEDC\n2 VERS 7\n0 TRLR\n")
    assert (f.version, f.warnings) == (GedcomVersion.V7, ())


def test_551_run_of_spaces_longer_than_a_line() -> None:
    node = GedNode(tag="NOTE", value="x" + " " * 600 + "y")
    assert max(map(len, written(node, GedcomVersion.V551).decode().split("\n"))) <= 255
    assert reread(node, GedcomVersion.V551) == node


def test_conc_to_an_outer_node_keeps_the_inner_ones_open() -> None:
    """The split note goes on in several lines and the source under it goes on after them."""
    f = parse(doc("0 @I1@ INDI", "1 NOTE a", "2 SOUR @S1@", "2 CONC b", "2 CONC c", "3 PAGE 1", "4 CONC 2"))
    note = f.records[1].children[0]
    assert note.value == "abc"
    source = note.children[0]
    assert source.text("PAGE") == "12"
    assert len(f.warnings) == 1
