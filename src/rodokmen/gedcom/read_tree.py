"""The reader of GEDCOM 5.5.1 and 7 lines into `GedTree`.

Contacts are never read, only counted. What the typed tree has no place for is counted in `GedTree.dropped`:

- `contact` – an address, e-mail, phone, document number…, each once, also one typed into a free text;
- `unknown_tag:<TAG>` – a line that nothing here reads (its subordinate lines go with it);
- `missing_ref` – a pointer to a record the file does not have;
- `duplicate_xref`, `unused_record:<TAG>` – a second record of the same xref, a record nobody points to;
- `restricted_event`, `restricted_family` – `RESN` other than `locked`;
- `extra_partner` – a person claiming to be a partner in a family that has two others.

Surnames like `Nováková, r.Dvořáková` stay as written, `exchange.persona_values` splits them.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from typing import Final
from urllib.parse import unquote

from rodokmen.gedcom.contacts import house_number, is_contact, is_contact_type
from rodokmen.gedcom.dates import parse_age
from rodokmen.gedcom.events import EVENT_TAGS, OTHER_EVENT_TAGS, event_kind, is_denied
from rodokmen.gedcom.fields import Fields, drop, is_found, scrub
from rodokmen.gedcom.lines import POINTER, GedFile, GedNode
from rodokmen.gedcom.names import split_slashes
from rodokmen.gedcom.notes import NOTE_TAGS, NotePart, NoteReader
from rodokmen.gedcom.text import LEFT_OUT, scrub_contacts
from rodokmen.gedcom.tree import (
    GedAssociation,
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
from rodokmen.model.enums import NameKind, ParentKind, Sex
from rodokmen.model.values import Age, ExternalId

_ALL_EVENT_TAGS: Final = EVENT_TAGS | OTHER_EVENT_TAGS

_NAME_KINDS: Final = {
    "birth": NameKind.BIRTH,
    "maiden": NameKind.BIRTH,
    "married": NameKind.MARRIED,
    "aka": NameKind.ALIAS,
    "immigrant": NameKind.ALIAS,
    "professional": NameKind.ALIAS,
    "nickname": NameKind.NICKNAME,
    "religious": NameKind.RELIGIOUS,
}
_PEDIGREES: Final = {
    "birth": ParentKind.BIOLOGICAL,
    "adopted": ParentKind.ADOPTIVE,
    "foster": ParentKind.FOSTER,
    "step": ParentKind.STEP,
}
_FORMS: Final = {"jpeg": "jpg", "tiff": "tif"}  # GEDCOM 7 has media types, 5.5.1 file extensions
_TWICE_AS_LARGE: Final = re.compile(r"@\d+x(?=\.\w+\Z)")  # `foto@2x.jpg` is no e-mail
_CONTACT_LINKS: Final = ("mailto:", "tel:", "sms:", "callto:")


def read_tree(f: GedFile) -> GedTree:
    """The persons and families of the file; links between them are in both directions and lead to nobody missing."""
    return _Reader(f).tree()


class _Reader:
    """One file being read; `_dropped` collects what is left out."""

    def __init__(self, f: GedFile) -> None:
        self._file = f
        self._dropped: Counter[str] = Counter()
        self._people: dict[str, GedNode] = {}
        self._families: dict[str, GedNode] = {}
        self._restricted_families: set[str] = set()
        self._notes = NoteReader(self._dropped)
        self._objects: dict[str, GedNode] = {}
        # read once, so that what is left out of them is counted once
        self._read_objects: dict[str, list[GedMedia]] = {}
        # links as found, person -> family with the pedigree and person -> families of the partner
        self._child_of: defaultdict[str, dict[str, ParentKind | None]] = defaultdict(dict)
        self._partner_in: defaultdict[str, list[str]] = defaultdict(list)

    def tree(self) -> GedTree:
        header = self._header(self._file.records[0])
        self._sort_records()
        people = {xref: self._individual(xref, node) for xref, node in self._people.items()}
        families = {xref: self._family(xref, node) for xref, node in self._families.items()}
        families = self._linked_families(people, families)
        self._count_unused()
        return GedTree(
            header=header,
            individuals={
                xref: evolve(
                    person,
                    famc=tuple(GedFamilyLink(family=f, pedigree=p) for f, p in self._child_of[xref].items()),
                    fams=tuple(self._partner_in[xref]),
                )
                for xref, person in people.items()
            },
            families=families,
            dropped=dict(sorted(self._dropped.items())),
            complete=self._file.complete,
        )

    def _fields(self, node: GedNode) -> Fields:
        return Fields(node, self._dropped)

    # ------------------------------------------------------------ records

    def _header(self, node: GedNode) -> GedHeader:
        """The rest of the header describes the file, only its note could be about the family."""
        fields = self._fields(node)
        source = fields.first("SOUR")
        self._dropped.update(f"unknown_tag:{note.tag}" for note in fields.all(NOTE_TAGS))
        return GedHeader(
            version=self._file.version,
            program=(source.text("NAME") or source.value) if source else None,
            exported=fields.date(),
            file_name=fields.text("FILE"),
        )

    def _sort_records(self) -> None:
        kinds = {
            "INDI": self._people,
            "FAM": self._families,
            "NOTE": self._notes.notes,
            "SNOTE": self._notes.notes,
            "SOUR": self._notes.sources,
            "OBJE": self._objects,
        }
        for record in self._file.records[1:]:
            known = kinds.get(record.tag)
            if known is None or record.xref is None:
                drop(record, self._dropped)
            elif record.xref in known:
                self._dropped["duplicate_xref"] += 1
            else:
                known[record.xref] = record
        for xref, node in tuple(self._families.items()):
            if _is_restricted(node.text("RESN")):
                self._dropped["restricted_family"] += 1
                self._restricted_families.add(xref)
                del self._families[xref]

    def _count_unused(self) -> None:
        self._notes.count_unused()
        self._dropped.update("unused_record:OBJE" for xref in self._objects if xref not in self._read_objects)

    def _individual(self, xref: str, node: GedNode) -> GedIndividual:
        """Everything but the links to families, which are only noted down."""
        fields = self._fields(node)
        notes = self._notes.parts(fields)
        media = self._media(fields)
        names = self._names(fields, notes)
        self._family_links(xref, fields, notes)
        events = self._events(fields, media)
        person = GedIndividual(
            xref=xref,
            uid=self._uid(fields),
            names=names,
            sex=self._sex(fields),
            events=events,
            notes=self._notes.expand(notes),
            media=tuple(dict.fromkeys(media)),
            associations=self._associations(fields),
            restricted=_is_restricted(fields.raw("RESN")),
            external_ids=self._external_ids(fields),
        )
        fields.close()
        return person

    def _family(self, xref: str, node: GedNode) -> GedFamily:
        fields = self._fields(node)
        fields.raw("RESN")  # only `locked`, see `_sort_records`
        media = self._media(fields)
        events = self._events(fields, media)
        family = GedFamily(
            xref=xref,
            uid=self._uid(fields),
            husband=self._member(fields.raw("HUSB")),
            wife=self._member(fields.raw("WIFE")),
            children=tuple(dict.fromkeys(self._members(fields.all(("CHIL",))))),
            events=events,
            notes=self._notes.lines(fields),
            media=tuple(dict.fromkeys(media)),
            associations=self._associations(fields),
        )
        fields.close()
        return family

    # ------------------------------------------------------------ links

    def _member(self, xref: str | None) -> str | None:
        return xref if xref is not None and is_found(xref, self._people, self._dropped) else None

    def _members(self, nodes: Iterable[GedNode]) -> list[str]:
        found: list[str] = []
        for node in nodes:
            self._fields(node).close()
            if (xref := self._member((node.value or "").strip())) is not None:
                found.append(xref)
        return found

    def _family_links(self, xref: str, fields: Fields, notes: list[NotePart]) -> None:
        for tag in ("FAMC", "FAMS"):
            for node in fields.all((tag,)):
                family = (node.value or "").strip()
                if family in self._restricted_families:  # left out with everything about it
                    continue
                inner = self._fields(node)
                notes += self._notes.parts(inner)
                pedigree = self._pedigree(inner) if tag == "FAMC" else None
                inner.close()
                if not is_found(family, self._families, self._dropped):
                    continue
                if tag == "FAMC":
                    self._child_of[xref][family] = self._child_of[xref].get(family) or pedigree
                elif family not in self._partner_in[xref]:
                    self._partner_in[xref].append(family)

    def _pedigree(self, fields: Fields) -> ParentKind | None:
        text = fields.raw("PEDI")
        if text is None:
            return None
        kind = _PEDIGREES.get(text.casefold())
        if kind is None:
            self._dropped["unknown_tag:PEDI"] += 1
        return kind or ParentKind.UNKNOWN

    def _linked_families(
        self, people: Mapping[str, GedIndividual], families: Mapping[str, GedFamily]
    ) -> dict[str, GedFamily]:
        """A link written only at the person or only at the family is completed at the other one."""
        partners: dict[str, list[str | None]] = {}
        children: dict[str, dict[str, None]] = {}  # in order
        for xref, family in families.items():
            partners[xref] = [family.husband, family.wife]
            children[xref] = dict.fromkeys(family.children)
            for child in family.children:
                self._child_of[child].setdefault(xref, None)
            for partner in partners[xref]:
                if partner is not None and xref not in self._partner_in[partner]:
                    self._partner_in[partner].append(xref)
        for xref, person in people.items():
            for family in self._child_of[xref]:
                children[family].setdefault(xref)
            for family in tuple(self._partner_in[xref]):
                pair = partners[family]
                if xref in pair:
                    continue
                if None not in pair:
                    self._dropped["extra_partner"] += 1
                    self._partner_in[xref].remove(family)
                    continue
                own = 1 if person.sex is Sex.F else 0
                pair[own if pair[own] is None else 1 - own] = xref
        return {
            xref: evolve(family, husband=partners[xref][0], wife=partners[xref][1], children=tuple(children[xref]))
            for xref, family in families.items()
        }

    # ------------------------------------------------------------ parts of a person

    def _names(self, fields: Fields, notes: list[NotePart]) -> tuple[GedName, ...]:
        names: list[GedName] = []
        for node in fields.all(("NAME",)):
            inner = self._fields(node)
            text = scrub(node.value, self._dropped) or ""
            original = " ".join(text.replace("/", " ").split())
            given, surname = split_slashes(text)
            names.append(
                GedName(
                    original=original,
                    given=inner.text("GIVN") or given,
                    surname=inner.text("SURN") or surname,
                    married=inner.text("_MARNM"),
                    kind=self._name_kind(inner),
                )
            )
            for tag in ("NPFX", "SPFX", "NSFX"):  # usually only repeat a part of the name
                if (part := inner.text(tag)) is not None and part not in original:
                    self._dropped[f"unknown_tag:{tag}"] += 1
            if (nickname := inner.text("NICK")) is not None:
                names.append(GedName(original=nickname, given=nickname, kind=NameKind.NICKNAME))
            notes += self._notes.parts(inner)
            inner.close()
        return tuple(names)

    def _name_kind(self, fields: Fields) -> NameKind:
        node = fields.first("TYPE")
        if node is None:
            return NameKind.BIRTH
        inner = self._fields(node)
        kind = _NAME_KINDS.get((node.value or "").strip().casefold())
        if kind is None:
            kind = _NAME_KINDS.get((inner.raw("PHRASE") or "").casefold())
        inner.close()
        if kind is None:
            self._dropped["unknown_tag:TYPE"] += 1
        return kind or NameKind.ALIAS

    def _sex(self, fields: Fields) -> Sex:
        text = (fields.raw("SEX") or "U").upper()
        if text in Sex:
            return Sex(text)
        if text != "X":  # neither: the model has only `U`
            self._dropped["unknown_tag:SEX"] += 1
        return Sex.U

    def _uid(self, fields: Fields) -> str | None:
        found = [node.value.strip() for node in fields.all(("_UID", "UID")) if node.value and node.value.strip()]
        self._dropped.update("unknown_tag:UID" for uid in found if uid != found[0])
        return found[0] if found else None

    def _external_ids(self, fields: Fields) -> tuple[ExternalId, ...]:
        found: list[ExternalId] = []
        for node in fields.all(("EXID", "REFN", "AFN", "RFN")):
            inner = self._fields(node)
            type_text = inner.raw("TYPE")
            inner.close()
            if is_contact_type(type_text):
                self._dropped["contact"] += 1
                continue
            system = scrub(type_text, self._dropped) or node.tag
            value = scrub(node.value, self._dropped)
            if value is not None and value != LEFT_OUT:
                found.append(ExternalId(system=system, value=value))
        return tuple(found)

    # ------------------------------------------------------------ events

    def _events(self, fields: Fields, media: list[GedMedia]) -> tuple[GedEvent, ...]:
        """Events in the order of the file; their files go to `media`."""
        found: list[GedEvent] = []
        for node in fields.all((*_ALL_EVENT_TAGS, "NO")):
            tag, value = node.tag, node.value
            if node.tag == "NO":
                tag, value = (node.value or "").strip(), None
                if tag not in _ALL_EVENT_TAGS:
                    self._dropped["unknown_tag:NO"] += 1
                    continue
            event = self._event(node, tag, value, media)
            if event is not None:
                found.append(event)
        return tuple(found)

    def _event(self, node: GedNode, tag: str, value: str | None, media: list[GedMedia]) -> GedEvent | None:
        """None = restricted or only contacts, left out."""
        fields = self._fields(node)
        if _is_restricted(fields.raw("RESN")):
            self._dropped["restricted_event"] += 1
            return None
        contacts = self._dropped["contact"]
        type_text = fields.text("TYPE")
        address_form = tag == "RESI" and (value or "").lstrip().startswith("<")  # XML of MyHeritage
        if is_contact(tag, type_text, value) or address_form:
            self._dropped["contact"] += 1
            return None
        denied = is_denied(tag, value)
        tag, kind = event_kind(tag, type_text)
        media += self._media(fields)
        event = GedEvent(
            tag=tag,
            type=kind,
            value=None if denied else scrub(value, self._dropped),
            date=fields.date(),
            place=fields.text("PLAC"),
            house_number=self._house_number(fields),
            age=self._age(fields),
            husband_age=self._partner_age(fields, "HUSB"),
            wife_age=self._partner_age(fields, "WIFE"),
            cause=fields.text("CAUS"),
            negated=node.tag == "NO" or denied,
            notes=self._notes.lines(fields),
            associations=self._associations(fields),
        )
        fields.close()
        empty = event == GedEvent(tag="RESI")
        return None if empty and self._dropped["contact"] > contacts else event

    def _age(self, fields: Fields) -> Age | None:
        node = fields.first("AGE")
        if node is None:
            return None
        inner = self._fields(node)
        phrase = inner.text("PHRASE")
        inner.close()
        value = scrub(node.value, self._dropped)
        if value is None:
            return Age(original=phrase) if phrase else None
        age = parse_age(value)
        if phrase is None:
            return age
        is_read = any(number is not None for number in (age.years, age.months, age.weeks, age.days))
        return evolve(age, original=phrase if is_read else f"{age.original} ({phrase})")

    def _partner_age(self, fields: Fields, tag: str) -> Age | None:
        """The age of one partner at an event of the family (`HUSB` or `WIFE` with `AGE` below it)."""
        node = fields.first(tag)
        if node is None:
            return None
        inner = self._fields(node)
        age = self._age(inner)
        inner.close()
        return age

    def _associations(self, fields: Fields) -> tuple[GedAssociation, ...]:
        """Without those that lead to nobody and give no name."""
        found: list[GedAssociation] = []
        for node in fields.all(("ASSO",)):
            inner = self._fields(node)
            inner.raw("TYPE")  # 5.5.1: which record it points to, always a person
            phrase, role, notes = inner.text("PHRASE"), self._role(inner), self._notes.lines(inner)
            inner.close()
            xref = (node.value or "").strip()
            is_pointer = POINTER.fullmatch(xref) is not None
            person = xref if is_pointer and is_found(xref, self._people, self._dropped) else None
            name = phrase if is_pointer else scrub(node.value, self._dropped) or phrase
            if person is None and name is None:
                self._dropped["unknown_tag:ASSO"] += 1
                continue
            found.append(GedAssociation(person=person, name=name, role=role, notes=notes))
        return tuple(found)

    def _role(self, fields: Fields) -> str | None:
        """`RELA` (5.5.1) or `ROLE` (7), whose `PHRASE` says more than the code."""
        node = fields.first("ROLE")
        if node is None:
            return fields.text("RELA")
        inner = self._fields(node)
        phrase = inner.text("PHRASE")
        inner.close()
        return phrase or scrub(node.value, self._dropped)

    def _house_number(self, fields: Fields) -> str | None:
        """`čp. 12` of an address; anything else in it is a contact."""
        node = fields.first("ADDR")
        if node is None:
            return None
        lines = [node.value or ""]
        has_rest = False
        for child in node.children:
            if child.tag in ("ADR1", "ADR2", "ADR3"):
                lines.append(child.value or "")
            elif child.value:
                has_rest = True
        number, is_more = house_number(lines)
        if has_rest or is_more:
            self._dropped["contact"] += 1
        return number

    # ------------------------------------------------------------ media

    def _media(self, fields: Fields) -> list[GedMedia]:
        found: list[GedMedia] = []
        for node in fields.all(("OBJE",)):
            xref = (node.value or "").strip()
            if not POINTER.fullmatch(xref):
                found += self._files(node)
                continue
            inner = self._fields(node)
            title = inner.text("TITL")
            inner.close()
            if not is_found(xref, self._objects, self._dropped):
                continue
            if xref not in self._read_objects:
                self._read_objects[xref] = self._files(self._objects[xref])
            found += [evolve(file, title=title or file.title) for file in self._read_objects[xref]]
        return found

    def _files(self, node: GedNode) -> list[GedMedia]:
        """The files of an `OBJE`; the title and the format stand at the file or, in older files, next to it."""
        fields = self._fields(node)
        title, form = fields.text("TITL"), _form(fields.first("FORM"))
        found: list[GedMedia] = []
        files = [file for file in fields.all(("FILE",)) if (file.value or "").strip()]
        for file in files:
            inner = self._fields(file)
            own_title, own_form = inner.text("TITL"), _form(inner.first("FORM"))
            inner.close()
            if path := self._path((file.value or "").strip()):
                found.append(GedMedia(file=path, title=own_title or title, form=own_form or form))
        fields.close()
        if not files or node.value:  # nothing to refer to, or a text nobody reads
            self._dropped["unknown_tag:OBJE"] += 1
        return found

    def _path(self, path: str) -> str | None:
        """The path without contacts: whole, only the file name, or nothing."""
        if not _has_contact(path):
            return path
        self._dropped["contact"] += 1
        if path.casefold().startswith(_CONTACT_LINKS):
            return None
        name = re.split(r"[/\\]", path)[-1]
        return name if name and not _has_contact(name) else None


def _has_contact(path: str) -> bool:
    path = _TWICE_AS_LARGE.sub("", unquote(path))
    return path.casefold().startswith(_CONTACT_LINKS) or scrub_contacts(path)[1] > 0


def _form(node: GedNode | None) -> str | None:
    """`image/jpeg` and `JPEG` -> `jpg`; the kind of the medium below it (photo, book…) is not read."""
    form = (node.value or "").strip().rpartition("/")[2].lower() if node else ""
    return _FORMS.get(form, form) or None


def _is_restricted(value: str | None) -> bool:
    """`RESN`: confidential or private; `locked` alone only says that the record is not to be edited."""
    return any(word.strip().casefold() not in ("", "locked") for word in (value or "").split(","))
