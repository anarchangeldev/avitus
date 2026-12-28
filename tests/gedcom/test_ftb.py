import hashlib
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.gedcom.ftb import read_ftb
from rodokmen.gedcom.tree import GedMedia, GedName, GedTree
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import NameKind, Sex
from rodokmen.model.values import Age
from tests.data.ftb.build_fixture import build, packed_date


@pytest.fixture
def backup(tmp_path: Path) -> Path:
    build(tmp_path / "tree.ftb", tmp_path / "Photos")
    return tmp_path / "tree.ftb"


@pytest.fixture
def tree(backup: Path) -> GedTree:
    return read_ftb(backup, backup.parent / "Photos")


def test_people_and_family(tree: GedTree) -> None:
    assert list(tree.individuals) == ["@I1@", "@I2@", "@I3@", "@I4@"]  # the deleted person 5 is not read
    assert list(tree.families) == ["@F7@"]  # family 8 has only a deleted connection
    family = tree.families["@F7@"]
    assert (family.husband, family.wife, family.children) == ("@I1@", "@I2@", ("@I3@", "@I4@"))
    assert [(e.tag, e.place) for e in family.events] == [("MARR", "Smýšlov")]
    assert tree.individuals["@I1@"].fams == ("@F7@",)
    assert [link.family for link in tree.individuals["@I3@"].famc] == ["@F7@"]
    assert [tree.individuals[x].sex for x in tree.individuals] == [Sex.M, Sex.F, Sex.U, Sex.F]


def test_header(tree: GedTree) -> None:
    header = tree.header
    assert (header.version, header.program, header.file_name) == (None, "Family Tree Builder", "tree.ftb")


def test_names(tree: GedTree) -> None:
    names = {x: p.names for x, p in tree.individuals.items()}
    assert names["@I1@"] == (
        GedName(original="Jan Vzorný", given="Jan", surname="Vzorný", kind=NameKind.BIRTH),
        GedName(original="Honzík", given="Honzík", kind=NameKind.NICKNAME),
    )
    assert names["@I2@"] == (
        GedName(
            original="Anna Vzorná, r.Příkladná",
            given="Anna",
            surname="Vzorná, r.Příkladná",  # `exchange.persona_values` splits it
            kind=NameKind.BIRTH,
        ),
        GedName(original="Anna Vzorná", given="Anna", surname="Vzorná", kind=NameKind.MARRIED),
    )
    assert names["@I3@"][0].given == "Štěpán"


def test_events(tree: GedTree) -> None:
    events = tree.individuals["@I1@"].events
    assert [e.tag for e in events] == ["OCCU", "EVEN", "BIRT", "EVEN", "DEAT"]  # current first, then by date
    occupation, unlisted, birth, other, death = events
    assert occupation.value == "kovář" and occupation.date is None
    assert occupation.notes == ("u kovadliny", "Zdroj ve stromu: Smyšlený strom (Petr Pokusný)")
    assert birth.date == GenDate(original="4 MAR 1873") and birth.place == "Smýšlov"
    assert death.cause == "sešlost věkem" and death.age == Age(original="70y") and death.place == "Vymyšlená Lhota"
    assert (other.type, other.value) == ("Vojna", "u pěšího pluku")
    assert unlisted.type == "BLOB"
    assert unlisted.notes == ("k neznámému faktu", "Zdroj ve stromu: Strom rodiny ((kontakt vynechán))")
    assert [(e.tag, e.type, e.value) for e in tree.individuals["@I2@"].events] == [
        ("RESI", None, "na výměnku"),
        ("EVEN", "kremace", None),
    ]


def test_date_and_age_texts_reach_the_parsers(backup: Path) -> None:
    dates: list[str] = []
    ages: list[str] = []

    def parse_date(text: str) -> GenDate:
        dates.append(text)
        return GenDate(original=f"read {text}")

    def parse_age(text: str) -> Age:
        ages.append(text)
        return Age(original=text, years=70)

    tree = read_ftb(backup, None, parse_date=parse_date, parse_age=parse_age)
    assert sorted(dates) == ["1 JAN 1944", "1893", "2 FEB 1898", "4 MAR 1873"] and ages == ["70y"]
    assert tree.families["@F7@"].events[0].date == GenDate(original="read 2 FEB 1898")


def test_long_date_has_a_multibyte_length(backup: Path) -> None:
    text = "INT 1873 (" + "podle vyprávění " * 10 + ")"
    with sqlite3.connect(backup) as c:
        packed = packed_date(text)
        assert packed[1] & 0x80  # the length takes two bytes
        c.execute("update individual_fact_main_data set date = ? where individual_fact_id = 101", (packed,))
    c.close()
    births = [e for e in read_ftb(backup, None).individuals["@I1@"].events if e.tag == "BIRT"]
    assert births[0].date == GenDate(original=text)


def test_contacts_never_read(tree: GedTree) -> None:
    dump = tree.model_dump_json()
    for secret in ("@example.org", "+420", "Ulice"):
        assert secret not in dump
    assert tree.dropped["contact"] == 7  # 5 facts, a phone in a note, an e-mail in a citation


def test_contact_named_in_words(backup: Path) -> None:
    before = read_ftb(backup, None)
    with sqlite3.connect(backup) as c:
        c.execute("update individual_fact_main_data set fact_type = 'Telefon' where individual_fact_id = 107")
    c.close()
    after = read_ftb(backup, None)
    assert after.dropped["contact"] == before.dropped["contact"] + 1
    assert len(after.individuals["@I1@"].events) == len(before.individuals["@I1@"].events) - 1


def test_dropped(tree: GedTree) -> None:
    assert dict(tree.dropped) == {
        "citation_without_owner": 1,
        "contact": 7,
        "media_missing": 1,
        "note_without_owner": 2,
    }


def test_notes_and_provenance(tree: GedTree) -> None:
    assert tree.individuals["@I1@"].notes == (
        "Karolína\nx",
        "Zdroj ve stromu: Jiný strom",
        "Zdroj ve stromu: Smyšlený strom (Petr Pokusný)",
    )


def test_notes_of_deleted_and_missing_owners_are_counted(backup: Path) -> None:
    before = read_ftb(backup, None).dropped
    with sqlite3.connect(backup) as c:
        # a deleted person, a deleted fact, a missing fact, a family without connections, a deleted family fact
        owners = [(901, 5, 1), (902, 109, 3), (903, 999, 3), (904, 8, 2), (905, 203, 4)]
        # facts left out as contacts: already counted as such
        contacts = [(906, 105, 3), (907, 202, 4)]
        c.executemany("insert into token_on_item values (?, ?, ?)", owners + contacts)
        for token, *_ in owners + contacts:
            c.execute("insert into note_to_item_connection values (401, ?, 0)", (token,))
            c.execute("insert into citation_main_data values (501, '', ?, 0)", (token,))
    c.close()
    after = read_ftb(backup, None).dropped
    assert after["note_without_owner"] == before["note_without_owner"] + 5
    assert after["citation_without_owner"] == before["citation_without_owner"] + 5
    assert after["contact"] == before["contact"]


def test_family_notes_and_provenance(tree: GedTree) -> None:
    family = tree.families["@F7@"]
    assert family.notes == (
        "k rodině, tel. (kontakt vynechán)",
        "Zdroj ve stromu: Jiný strom",
    )
    assert family.events[0].notes == ("k oddavkám", "Zdroj ve stromu: Smyšlený strom (Petr Pokusný)")


def test_media(tree: GedTree) -> None:
    assert tree.individuals["@I1@"].media == (
        GedMedia(file="P0001.JPG", title="Svatební fotka – před kostelem", form="jpg"),
    )
    assert tree.individuals["@I2@"].media == ()


def test_without_photos_no_media(backup: Path) -> None:
    tree = read_ftb(backup, None)
    assert tree.individuals["@I1@"].media == () and tree.dropped["media_missing"] == 2


def test_same_size_files_of_different_content_are_not_guessed(backup: Path) -> None:
    photos = backup.parent / "Photos"
    shutil.copy(photos / "P0001.JPG", photos / "P0002.JPG")
    assert [m.file for m in read_ftb(backup, photos).individuals["@I1@"].media] == ["P0001.JPG"]  # a plain copy
    (photos / "P0002.JPG").write_bytes(b"x" * (photos / "P0001.JPG").stat().st_size)
    tree = read_ftb(backup, photos)
    assert tree.individuals["@I1@"].media == () and tree.dropped["media_ambiguous"] == 1


def test_missing_photo_folder(backup: Path) -> None:
    with pytest.raises(RodokmenError) as error:
        read_ftb(backup, backup.parent / "nowhere")
    assert error.value.code == "media_dir_missing" and error.value.hint


def test_backup_is_not_touched(backup: Path) -> None:
    before = hashlib.sha256(backup.read_bytes()).hexdigest()
    files = sorted(backup.parent.iterdir())
    read_ftb(backup, backup.parent / "Photos")
    assert hashlib.sha256(backup.read_bytes()).hexdigest() == before
    assert sorted(backup.parent.iterdir()) == files  # no -wal, -shm or journal


def test_last_changes_beside_the_backup_are_read(backup: Path, tmp_path: Path) -> None:
    """The program was not closed before the copy: a person deleted only in the -wal file."""
    live = tmp_path / "live.ftb"
    shutil.copy(backup, live)
    copied = tmp_path / "copied" / "tree.ftb"
    copied.parent.mkdir()
    connection = sqlite3.connect(live)
    connection.execute("pragma journal_mode = wal")
    connection.execute("update individual_main_data set delete_flag = 1 where individual_id = 4")
    connection.commit()
    for end in ("", "-wal"):  # while it is open; closing would merge them
        shutil.copy(f"{live}{end}", f"{copied}{end}")
    connection.close()
    before = {file.name: file.read_bytes() for file in copied.parent.iterdir()}

    tree = read_ftb(copied, None)

    assert list(tree.individuals) == ["@I1@", "@I2@", "@I3@"] and tree.complete
    assert {file.name: file.read_bytes() for file in copied.parent.iterdir()} == before


def test_path_with_uri_characters(backup: Path, tmp_path: Path) -> None:
    query = "" if sys.platform == "win32" else "?mode=rw"  # no name may have a question mark there
    odd = tmp_path / f"a b #1 {query} %41" / f"strom #2{query}.ftb"
    odd.parent.mkdir()
    shutil.copy(backup, odd)
    assert len(read_ftb(odd, None).individuals) == 4
    assert list(odd.parent.iterdir()) == [odd]


@pytest.mark.parametrize("content", [b"0 HEAD\n1 GEDC\n" * 100, b""])
def test_not_a_backup(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "x.ftb"
    path.write_bytes(content)
    with pytest.raises(RodokmenError) as error:
        read_ftb(path, None)
    assert error.value.code == "ftb_invalid" and error.value.hint


def test_other_database(tmp_path: Path) -> None:
    path = tmp_path / "other.ftb"
    with sqlite3.connect(path) as c:
        c.execute("create table something (x)")
    c.close()
    with pytest.raises(RodokmenError) as error:
        read_ftb(path, None)
    assert error.value.code == "ftb_invalid"


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as error:
        read_ftb(tmp_path / "none.ftb", None)
    assert error.value.code == "ftb_invalid" and not (tmp_path / "none.ftb").exists()


def test_cut_backup_is_never_a_whole_tree(backup: Path) -> None:
    """Whatever the cut leaves readable, the tree says that it is not complete, or there is none."""
    assert read_ftb(backup, None).complete
    data = backup.read_bytes()
    pages = len(data) // 4096
    assert len(data) == pages * 4096 and pages > 4
    for kept in range(1, pages):
        backup.write_bytes(data[: kept * 4096])
        try:
            tree = read_ftb(backup, None)
        except RodokmenError as err:
            assert err.code == "ftb_invalid"
        else:
            assert not tree.complete


def test_backup_with_a_damaged_page_is_not_complete(backup: Path) -> None:
    data = bytearray(backup.read_bytes())
    data[-4096:] = bytes(4096)
    backup.write_bytes(data)
    try:
        assert not read_ftb(backup, None).complete
    except RodokmenError as err:
        assert err.code == "ftb_invalid"


def _with_header(backup: Path, fact: int, header: bytes) -> GedTree:
    """The fact with `header` as its text, in the bytes it has in the file."""
    with sqlite3.connect(backup) as c:
        c.execute(
            "update individual_fact_lang_data set header = cast(? as text) where individual_fact_id = ?", (header, fact)
        )
        assert c.total_changes
    c.close()
    return read_ftb(backup, None)


def _occupation(tree: GedTree) -> str | None:
    return next(e.value for e in tree.individuals["@I1@"].events if e.tag == "OCCU")


def test_text_that_is_not_utf_8(backup: Path) -> None:
    fact = _fact_of(backup, "OCCU")
    tree = _with_header(backup, fact, "kovář v Žďáru".encode("cp1250"))
    assert _occupation(tree) == "kovář v Žďáru" and "unreadable_text" not in tree.dropped


def test_unreadable_text_is_counted(backup: Path) -> None:
    tree = _with_header(backup, _fact_of(backup, "OCCU"), b"kov\x81\xff")
    assert (_occupation(tree) or "").startswith("kov") and tree.dropped["unreadable_text"] == 1


def _fact_of(backup: Path, tag: str) -> int:
    with sqlite3.connect(backup) as c:
        ((fact,),) = c.execute(
            "select individual_fact_id from individual_fact_main_data where token = ? and individual_id = 1"
            " and delete_flag = 0",
            (tag,),
        ).fetchall()
    c.close()
    return int(fact)


def test_death_that_did_not_happen(backup: Path) -> None:
    tree = _with_header(backup, _fact_of(backup, "DEAT"), b"N")
    (death,) = [e for e in tree.individuals["@I1@"].events if e.tag == "DEAT"]
    assert death.negated and death.value is None
