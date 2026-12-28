"""The reader of a MyHeritage Family Tree Builder backup (`.ftb`, an SQLite database) into `GedTree`.

A port of `ftb_export.load`. The backup is only read; contacts of living people never leave it (neither as facts nor
typed into free texts), they are counted. Every other fact of a person or a family is kept.
Xrefs are the numbers FTB itself writes to its GEDCOM export, so both find the same records again. The column
`is_alive` does not match reality and is not read.
"""

import hashlib
import shutil
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Generator, Iterable
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Final

from rodokmen.errors import RodokmenError
from rodokmen.gedcom.contacts import is_contact
from rodokmen.gedcom.events import event_kind, is_denied
from rodokmen.gedcom.text import SOURCE_NOTE, plain_text, scrub_contacts
from rodokmen.gedcom.tree import (
    GedEvent,
    GedFamily,
    GedFamilyLink,
    GedHeader,
    GedIndividual,
    GedMedia,
    GedName,
    GedTree,
)
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import NameKind, Sex
from rodokmen.model.values import Age

UNREADABLE: Final = "unreadable_text"  # in `GedTree.dropped`: texts with letters nobody can decode
_CZECH: Final = 20
_HUSBAND: Final = 2
_WIFE: Final = 3
_CHILD: Final = 5
# `token_on_item.item_type`: what a note or a citation hangs on. 1 and 3 as the old tool read them, 2 and 4 by
# analogy (not yet seen in a real backup)
_PERSON_ITEM: Final = 1
_FAMILY_ITEM: Final = 2
_FACT_ITEM: Final = 3
_FAMILY_FACT_ITEM: Final = 4
_ITEM_TYPES: Final = frozenset({_PERSON_ITEM, _FAMILY_ITEM, _FACT_ITEM, _FAMILY_FACT_ITEM})

type _Row = tuple[Any, ...]
type _Owner = tuple[int, int]
"""What a note or a citation hangs on: (item type, id of the person, family or fact)."""


def _uninterpreted(text: str) -> GenDate:
    return GenDate(original=text)


def _uninterpreted_age(text: str) -> Age:
    return Age(original=text)


def read_ftb(
    path: Path,
    photos: Path | None,
    *,
    parse_date: Callable[[str], GenDate] = _uninterpreted,
    parse_age: Callable[[str], Age] = _uninterpreted_age,
) -> GedTree:
    """The whole tree of the backup; `photos` is its `Photos/` folder, without it no file is attached."""
    if photos is not None and not photos.is_dir():
        raise RodokmenError(
            "media_dir_missing", f"Složka s fotkami {photos} neexistuje.", "Zadej složku Photos/ rozbalené zálohy."
        )
    try:
        with _with_last_changes(path) as whole:
            # immutable=1: the backup is in WAL mode, SQLite would otherwise create -wal and -shm files next to it
            uri = whole.resolve().as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as connection:
                connection.text_factory = bytes
                tree = _Backup(connection, parse_date, parse_age).tree(path.name, photos)
                return evolve(tree, complete=_is_whole(whole) and _is_sound(connection))
    except sqlite3.Error as error:
        raise RodokmenError(
            "ftb_invalid",
            f"Soubor {path} nejde přečíst jako zálohu Family Tree Builderu ({error}).",
            "Zadej soubor .ftb z rozbaleného ZIPu zálohy MyHeritage; export GEDCOM importuj příkazem import gedcom.",
        ) from error


@contextmanager
def _with_last_changes(path: Path) -> Generator[Path]:
    """The database with what the program has not moved from the `-wal` file beside it yet: a merged temporary copy,
    or the file itself when there is nothing to merge."""
    changes = path.with_name(path.name + "-wal")
    if not (path.is_file() and changes.is_file() and changes.stat().st_size):
        yield path
        return
    with TemporaryDirectory(prefix="rodokmen-ftb-") as folder:
        copy = Path(folder) / "tree.ftb"
        shutil.copyfile(path, copy)
        shutil.copyfile(changes, copy.with_name(copy.name + "-wal"))
        with closing(sqlite3.connect(copy)) as connection:
            connection.execute("pragma wal_checkpoint(truncate)").fetchall()
        yield copy


def _is_whole(path: Path) -> bool:
    """The file is as long as its header says: page size at byte 16, number of pages at 28 (valid when the counters
    at 24 and 92 are equal)."""
    with path.open("rb") as f:
        header = f.read(100)
    page_size = int.from_bytes(header[16:18]) if header[16:18] != b"\0\1" else 65536
    return header[24:28] != header[92:96] or path.stat().st_size >= page_size * int.from_bytes(header[28:32])


def _is_sound(connection: sqlite3.Connection) -> bool:
    try:
        return [row[0] for row in connection.execute("pragma quick_check(1)")] == [b"ok"]
    except sqlite3.OperationalError:  # it needs something only the program has (a collation), which is no damage
        return True
    except sqlite3.DatabaseError:
        return False


def _xref(letter: str, number: int) -> str:
    return f"@{letter}{number}@"


class _Backup:
    """One open backup; `dropped` collects what was left out while the tree is built."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        parse_date: Callable[[str], GenDate],
        parse_age: Callable[[str], Age],
    ) -> None:
        self._connection = connection
        self._parse_date = parse_date
        self._parse_age = parse_age
        self._dropped: Counter[str] = Counter()
        self._contact_facts: set[_Owner] = set()  # their notes and citations are left out with them

    def tree(self, file_name: str, photos: Path | None) -> GedTree:
        sexes = {
            number: self._text(sex)
            for number, sex in self._rows(
                "select individual_id, gender from individual_main_data where delete_flag = 0 order by individual_id"
            )
        }
        partners, children = self._families(sexes.keys())
        places = {
            number: self._text(row[0]) for number, row in self._lang("places_lang_data", "place_id", "place").items()
        }
        notes = self._notes()
        citations = self._citations()
        events = self._person_events(sexes.keys(), places, notes, citations)
        names = self._names()
        media = self._media(sexes.keys(), photos)

        child_of: defaultdict[int, list[GedFamilyLink]] = defaultdict(list)
        for family, kids in children.items():
            for child in kids:
                child_of[child].append(GedFamilyLink(family=_xref("F", family)))
        partner_in: defaultdict[int, list[str]] = defaultdict(list)
        for family, pair in partners.items():
            for person in set(pair.values()):
                partner_in[person].append(_xref("F", family))

        individuals: dict[str, GedIndividual] = {}
        for number, sex in sexes.items():
            individuals[_xref("I", number)] = GedIndividual(
                xref=_xref("I", number),
                names=names.get(number, ()),
                sex=Sex(sex) if sex in Sex else Sex.U,
                events=tuple(event for _, event in events[number]),
                famc=tuple(child_of[number]),
                fams=tuple(partner_in[number]),
                notes=self._notes_of((_PERSON_ITEM, number), notes, citations),
                media=media.get(number, ()),
            )

        family_events = self._family_events(partners.keys(), places, notes, citations)
        families: dict[str, GedFamily] = {}
        for family, pair in partners.items():
            found = family_events.get(family, [])
            families[_xref("F", family)] = GedFamily(
                xref=_xref("F", family),
                husband=_xref("I", pair[_HUSBAND]) if _HUSBAND in pair else None,
                wife=_xref("I", pair[_WIFE]) if _WIFE in pair else None,
                children=tuple(_xref("I", child) for child in children.get(family, ())),
                events=tuple(event for _, event in found),
                notes=self._notes_of((_FAMILY_ITEM, family), notes, citations),
            )
        self._count_ownerless(sexes.keys(), partners.keys(), events, family_events, notes, citations)
        return GedTree(
            header=GedHeader(program="Family Tree Builder", file_name=file_name),
            individuals=individuals,
            families=families,
            dropped=dict(sorted(self._dropped.items())),
        )

    def _count_ownerless(
        self,
        people: Iterable[int],
        families: Iterable[int],
        events: dict[int, list[tuple[int, GedEvent]]],
        family_events: dict[int, list[tuple[int, GedEvent]]],
        notes: dict[_Owner, tuple[str, ...]],
        citations: dict[_Owner, list[str]],
    ) -> None:
        """Notes and citations of a deleted or missing person, family or fact reach nothing: count them."""
        used = {(_FAMILY_ITEM, family) for family in families} | self._contact_facts
        used |= {(_FACT_ITEM, fact) for found in events.values() for fact, _ in found}
        used |= {(_FAMILY_FACT_ITEM, fact) for found in family_events.values() for fact, _ in found}
        used |= {(_PERSON_ITEM, person) for person in people}
        for key, found in (("note_without_owner", notes), ("citation_without_owner", citations)):
            lost = sum(len(texts) for owner, texts in found.items() if owner not in used)
            if lost:
                self._dropped[key] += lost

    def _rows(self, sql: str) -> list[_Row]:
        return self._connection.execute(sql).fetchall()

    def _text(self, value: object) -> str:
        if value is None:
            return ""
        text = self._decoded(value) if isinstance(value, bytes) else str(value)
        if any("\x80" <= ch <= "\x9f" for ch in text):  # language 0 is often cp1250 read as latin-1
            with suppress(UnicodeEncodeError, UnicodeDecodeError):
                text = text.encode("latin-1").decode("cp1250")
        return text.strip()

    def _date_text(self, value: object) -> str:
        """The date is packed (protobuf): 0x0A, the length as a varint, a text like `4 MAR 1973`."""
        if not isinstance(value, bytes) or not value.startswith(b"\x0a"):
            return self._text(value)
        length, shift = 0, 0
        for i, byte in enumerate(value[1:], start=1):
            length |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                return self._decoded(value[i + 1 : i + 1 + length]).strip()
        return self._text(value)

    def _decoded(self, value: bytes) -> str:
        """UTF-8, else cp1250; what is neither keeps the letters that can be read and is counted."""
        for encoding in ("utf-8", "cp1250"):
            with suppress(UnicodeDecodeError):
                return value.decode(encoding)
        self._dropped[UNREADABLE] += 1
        return value.decode("utf-8", "replace")

    def _scrub(self, text: str) -> str:
        """A free text without the contacts typed into it."""
        text, found = scrub_contacts(text)
        if found:
            self._dropped["contact"] += found
        return text

    def _notes_of(
        self, owner: _Owner, notes: dict[_Owner, tuple[str, ...]], citations: dict[_Owner, list[str]]
    ) -> tuple[str, ...]:
        """The notes of a person, a family or a fact, then the sources it cites."""
        titles = sorted(set(citations.get(owner, ())))
        return tuple(self._scrub(text) for text in (*notes.get(owner, ()), *(SOURCE_NOTE + t for t in titles)))

    def _lang(self, table: str, key: str, columns: str) -> dict[int, _Row]:
        """One row of each item: Czech first, otherwise the default language (0)."""
        rows = self._rows(f"select {key}, data_language, {columns} from {table} order by {key}, data_language")
        best: dict[int, _Row] = {}
        for number, _language, *values in sorted(rows, key=lambda row: row[1] != _CZECH):
            best.setdefault(number, tuple(values))
        return best

    def _families(self, people: Iterable[int]) -> tuple[dict[int, dict[int, int]], dict[int, list[int]]]:
        """Partners by role and children of each family; a connection to a deleted person is skipped."""
        known = set(people)
        partners: dict[int, dict[int, int]] = {}
        children: defaultdict[int, list[int]] = defaultdict(list)
        for family, person, role in self._rows(
            "select family_id, individual_id, individual_role_type from family_individual_connection"
            " where delete_flag = 0 order by family_id, child_order_in_family, individual_id"
        ):
            if person not in known:
                continue
            pair = partners.setdefault(family, {})
            if role in (_HUSBAND, _WIFE):
                pair[role] = person
            elif role == _CHILD and person not in children[family]:
                children[family].append(person)
        return partners, dict(children)

    def _names(self) -> dict[int, tuple[GedName, ...]]:
        rows = self._rows(
            "select d.individual_id, l.data_language, l.first_name, l.last_name, l.married_surname, l.nickname"
            " from individual_lang_data l join individual_data_set d using (individual_data_set_id)"
            " where d.delete_flag = 0 order by d.individual_id, l.data_language, d.individual_data_set_id"
        )
        names: dict[int, tuple[GedName, ...]] = {}
        for number, _, *values in sorted(rows, key=lambda row: row[1] != _CZECH):
            if number not in names:
                first, last, married, nickname = (self._scrub(" ".join(self._text(value).split())) for value in values)
                names[number] = _person_names(first, last, married, nickname)
        return names

    def _event(self, tag: str, fact_type: str, value: str, date: object, place: str) -> GedEvent | None:
        """None = a contact, left out and counted."""
        address_form = tag == "RESI" and value.startswith("<")  # XML
        if is_contact(tag, fact_type, value) or address_form:
            self._dropped["contact"] += 1
            return None
        denied = is_denied(tag, value)
        tag, kind = event_kind(tag, self._scrub(fact_type) or None)
        when = self._scrub(self._date_text(date))
        return GedEvent(
            tag=tag,
            type=kind,
            value=None if denied else self._scrub(value) or None,
            date=self._parse_date(when) if when else None,
            place=self._scrub(place) or None,
            negated=denied,
        )

    def _person_events(
        self,
        people: Iterable[int],
        places: dict[int, str],
        notes: dict[_Owner, tuple[str, ...]],
        citations: dict[_Owner, list[str]],
    ) -> dict[int, list[tuple[int, GedEvent]]]:
        """Events of each person with their fact ids: the current ones first, then by date."""
        texts = self._lang("individual_fact_lang_data", "individual_fact_id", "header, cause_of_death")
        events: dict[int, list[tuple[int, GedEvent]]] = {person: [] for person in people}
        for fact, person, tag, fact_type, age, date, place in self._rows(
            "select individual_fact_id, individual_id, token, fact_type, age, date, place_id"
            " from individual_fact_main_data where delete_flag = 0"
            " order by individual_id, is_current desc, sorted_date, individual_fact_id"
        ):
            if person not in events:
                continue
            header, cause = (self._text(part) for part in texts.get(fact, (None, None)))
            event = self._event(self._text(tag), self._text(fact_type), header, date, places.get(place, ""))
            if event is None:
                self._contact_facts.add((_FACT_ITEM, fact))
                continue
            years = self._scrub(self._text(age))
            event = evolve(
                event,
                age=self._parse_age(years) if years else None,
                cause=self._scrub(cause) or None,
                notes=self._notes_of((_FACT_ITEM, fact), notes, citations),
            )
            events[person].append((fact, event))
        return events

    def _family_events(
        self,
        families: Iterable[int],
        places: dict[int, str],
        notes: dict[_Owner, tuple[str, ...]],
        citations: dict[_Owner, list[str]],
    ) -> dict[int, list[tuple[int, GedEvent]]]:
        """Events of each family with their fact ids, by date."""
        texts = self._lang("family_fact_lang_data", "family_fact_id", "header")
        known = set(families)
        events: defaultdict[int, list[tuple[int, GedEvent]]] = defaultdict(list)
        for fact, family, tag, fact_type, date, place in self._rows(
            "select family_fact_id, family_id, token, fact_type, date, place_id from family_fact_main_data"
            " where delete_flag = 0 order by family_id, sorted_date, family_fact_id"
        ):
            if family not in known:
                continue
            header = self._text(texts.get(fact, (None,))[0])
            event = self._event(self._text(tag), self._text(fact_type), header, date, places.get(place, ""))
            if event is None:
                self._contact_facts.add((_FAMILY_FACT_ITEM, fact))
                continue
            event = evolve(event, notes=self._notes_of((_FAMILY_FACT_ITEM, fact), notes, citations))
            events[family].append((fact, event))
        return dict(events)

    def _tokens(self) -> dict[int, _Owner]:
        return {
            token: (item_type, entity)
            for token, entity, item_type in self._rows(
                "select token_on_item_id, entity_id, item_type from token_on_item"
            )
        }

    def _notes(self) -> dict[_Owner, tuple[str, ...]]:
        tokens = self._tokens()
        texts = self._lang("note_lang_data", "note_id", "note_text")
        notes: defaultdict[_Owner, list[str]] = defaultdict(list)
        for note, token in self._rows(
            "select note_id, external_token_on_item_id from note_to_item_connection"
            " where delete_flag = 0 order by note_id, external_token_on_item_id"
        ):
            text = plain_text(self._text(texts.get(note, (None,))[0]))
            if not text:
                continue
            owner = tokens.get(token)
            if owner is None or owner[0] not in _ITEM_TYPES:
                self._dropped["note_without_owner"] += 1
                continue
            notes[owner].append(text)
        return {owner: tuple(found) for owner, found in notes.items()}

    def _citations(self) -> dict[_Owner, list[str]]:
        """Which foreign trees (Smart Match) a person or a fact was taken from, as `title (author)`."""
        tokens = self._tokens()
        sources = self._lang("source_lang_data", "source_id", "title, author")
        citations: defaultdict[_Owner, list[str]] = defaultdict(list)
        for source, token in self._rows(
            "select source_id, external_token_on_item_id from citation_main_data where delete_flag = 0"
            " order by source_id, external_token_on_item_id"
        ):
            owner = tokens.get(token)
            if owner is None or owner[0] not in _ITEM_TYPES:
                self._dropped["citation_without_owner"] += 1
                continue
            title, author = (self._text(part) for part in sources.get(source, (None, None)))
            citations[owner].append((title or "?") + (f" ({author})" if author else ""))
        return dict(citations)

    def _media(self, people: Iterable[int], photos: Path | None) -> dict[int, tuple[GedMedia, ...]]:
        """Files of each person. The files in `Photos/` are numbered differently than the items of the backup,
        so they are matched by size; files of one size with different content are not guessed."""
        known = set(people)
        files = _files_by_size(photos) if photos is not None else {}
        texts = self._lang("media_item_lang_data", "media_item_id", "title, description")
        media: defaultdict[int, list[GedMedia]] = defaultdict(list)
        for item, person, size in self._rows(
            "select c.media_item_id, c.token_entity_id, m.file_size from media_item_to_item_connection c"
            " join media_item_main_data m using (media_item_id)"
            f" where c.delete_flag = 0 and c.token_item_type = {_PERSON_ITEM}"
            " order by c.token_entity_id, c.media_item_id"
        ):
            if person not in known:
                continue
            number = self._text(size)
            found = files.get(int(number), []) if number.isdigit() else []
            if not found:
                self._dropped["media_missing"] += 1
                continue
            if len(found) > 1 and len({hashlib.sha256(file.read_bytes()).digest() for file in found}) > 1:
                self._dropped["media_ambiguous"] += 1
                continue
            title, description = (self._text(part) for part in texts.get(item, (None, None)))
            media[person].append(
                GedMedia(
                    file=found[0].name,
                    title=self._scrub(" – ".join(part for part in (title, description) if part)) or None,
                    form=found[0].suffix.lstrip(".").lower() or None,
                )
            )
        return {person: tuple(found) for person, found in media.items()}


def _files_by_size(folder: Path) -> dict[int, list[Path]]:
    files: defaultdict[int, list[Path]] = defaultdict(list)
    for file in sorted(folder.iterdir()):
        if file.is_file():
            files[file.stat().st_size].append(file)
    return dict(files)


def _person_names(first: str, last: str, married: str, nickname: str) -> tuple[GedName, ...]:
    """The birth name, the married name and the nickname; empty ones are left out. Surnames like `X, r.Y` stay as
    written, `exchange.persona_values` splits them."""
    names: list[GedName] = []
    if first or last:
        names.append(
            GedName(
                original=f"{first} {last}".strip(),
                given=first or None,
                surname=last or None,
                kind=NameKind.BIRTH,
            )
        )
    if married:
        names.append(
            GedName(
                original=f"{first} {married}".strip(),
                given=first or None,
                surname=married,
                kind=NameKind.MARRIED,
            )
        )
    if nickname:
        names.append(GedName(original=nickname, given=nickname, kind=NameKind.NICKNAME))
    return tuple(names)
