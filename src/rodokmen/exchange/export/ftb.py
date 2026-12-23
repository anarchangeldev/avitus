"""What Family Tree Builder (FTB) needs in a GEDCOM file to load pictures; found out by trials with the program.

- It drops the pictures of citations, so the crop of a record is also directly at the person, and a source is one
  record with its crop (FTB keeps pictures of sources).
- Every person has a `RIN` and every picture a number (`_PHOTO_RIN`) and a size (`_FILESIZE`); when only some have
  them, it does not load the others. Low numbers collide with those it gives to pictures itself.
- The face in the tree is a second picture (`_CUTOUT`) that points to the first one (`_PRIM_CUTOUT`) by `_PARENTRIN`;
  both have `_PRIM`. This very form was tried, so keep the lines and their order.
"""

from collections.abc import Iterator, Mapping, Sequence, Set
from pathlib import PurePosixPath
from typing import Final
from uuid import UUID

from rodokmen.exchange.export.data import ExportData, RecordAccess
from rodokmen.exchange.export.marks import Marks
from rodokmen.exchange.export.nodes import group, line, uid, xref_of
from rodokmen.exchange.export.pictures import PictureWriter
from rodokmen.exchange.export.sources import SourceWriter
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import Frozen
from rodokmen.model.enums import Certainty
from rodokmen.model.ids import MediaId, PersonId, RecordId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Record
from rodokmen.model.text import ProjectPath
from rodokmen.model.uids import entity_uid
from rodokmen.model.values import Region
from rodokmen.text_norm import normalize

FIRST_PHOTO: Final = 500_001
_PORTRAIT: Final = "portret"
_AFTER_PICTURES: Final = ("OBJE", "REFN", "EXID", "_UID", "FAMC", "FAMS")


class FullCrop(Frozen):
    """Where a crop can be cut out again in full resolution."""

    original: ProjectPath
    sha256: str  # of the original the area was measured in
    region: Region


class RecordSources(SourceWriter):
    """Every cited record is a source of its own, with its crop."""

    def __init__(
        self, data: ExportData, marks: Marks, pictures: PictureWriter, version: GedcomVersion, namespace: UUID
    ) -> None:
        super().__init__(data, marks, pictures, version, namespace)
        self._cited_records: set[RecordId] = set()

    def citation(self, ref: EvidenceRef, certainty: Certainty, remark: str = "") -> GedNode:
        self._cited_records.add(ref.record)
        cited = super().citation(ref, certainty, remark)
        return GedNode(tag="SOUR", value=xref_of("S", ref.record), children=cited.children)

    def records(self) -> tuple[GedNode, ...]:
        cited = [self._data.records[i] for i in sorted(self._cited_records, key=lambda i: i.number)]
        repositories = [node for node in super().records() if node.tag == "REPO"]
        return (*(self._record_source(r) for r in cited), *repositories)

    def _record_source(self, record: Record) -> GedNode:
        """The lines of its source (already without what may name private people) under a title of its own."""
        access = self._data.access(record.id)
        volume = self._source(self._data.sources[record.source])
        hidden = access is RecordAccess.HIDDEN
        title = "" if hidden else self._marks.plain(record.title or "", record.id)
        frame = record.locator.frame or ""
        place = f"snímek {frame}" if frame.isdecimal() else "" if hidden else self._marks.plain(frame, record.id)
        out = [line("TITL", ", ".join(filter(None, (title, volume.text("TITL"), place))))]
        out += (c for c in volume.children if c.tag not in ("TITL", "_UID"))
        if access is RecordAccess.OPEN:
            out += self._pictures.nodes(record.media)
        out.append(uid(entity_uid(self._namespace, record.id), self._version))
        return group("SOUR", *out, xref=xref_of("S", record.id))


def for_ftb(
    records: Sequence[GedNode], files: Mapping[str, ProjectPath], data: ExportData, bare: Set[PersonId] = frozenset()
) -> tuple[tuple[GedNode, ...], dict[str, ProjectPath]]:
    """The records with everything FTB needs except the numbers and sizes of pictures (`PictureNumbers`). The people in
    `bare` get no pictures."""
    portraits = _portraits(files, data, bare)
    cutouts = {path: _cutout_path(path) for path in portraits.values()}
    with_portraits = [_with_portrait(r, portraits, cutouts) for r in records]
    people = pictures_on_people(with_portraits, bare={xref_of("I", p) for p in bare})
    return tuple(_with_jpeg(_with_rin(r)) for r in people), {
        **files,
        **{cutout: files[path] for path, cutout in cutouts.items()},
    }


def full_crops(files: Mapping[str, ProjectPath], data: ExportData) -> dict[str, FullCrop]:
    """Crops whose original may be read: a hidden original is not even opened."""
    found: dict[str, FullCrop] = {}
    for path in files:
        crop = data.media[_media_id(path)]
        if crop.derived_from is None or crop.region is None or crop.derived_from in data.hidden_media:
            continue
        original = data.media[crop.derived_from]
        found[path] = FullCrop(original=original.path, sha256=original.sha256, region=crop.region)
    return found


def pictures_on_people(records: Sequence[GedNode], *, bare: Set[str] = frozenset()) -> tuple[GedNode, ...]:
    """The pictures of citations (also of the marriages) once more directly at the person, each once; not at the people
    in `bare` (xrefs)."""
    of_families: dict[str, list[GedNode]] = {}
    for family in (r for r in records if r.tag == "FAM"):
        for partner in (*family.all("HUSB"), *family.all("WIFE")):
            of_families.setdefault(partner.value or "", []).extend(_pictures(family))

    def with_pictures(node: GedNode) -> GedNode:
        if node.tag != "INDI" or node.xref in bare or node.first("RESN") is not None:  # a private one has none
            return node
        own = {_path(p) for p in node.all("OBJE")}
        cited = (p for p in (*_pictures(node), *of_families.get(node.xref or "", ())) if _path(p) not in own)
        added = tuple({_path(p): p for p in cited}.values())
        at = next((i for i, c in enumerate(node.children) if c.tag in _AFTER_PICTURES), len(node.children))
        return _with_children(node, (*node.children[:at], *added, *node.children[at:]))

    return tuple(with_pictures(r) for r in records)


class PictureNumbers:
    """The number, size and link to the whole photo, for pictures in the order of the file."""

    def __init__(self) -> None:
        self._next = FIRST_PHOTO
        self._whole = FIRST_PHOTO  # the photo a cutout that follows belongs to

    def lines(self, picture: GedNode, size: int) -> tuple[GedNode, ...]:
        number = self._next
        self._next += 1
        if picture.first("_PRIM_CUTOUT") is not None:
            self._whole = number
        parent = (GedNode(tag="_PARENTRIN", value=f"@P{self._whole}@"),) if picture.first("_CUTOUT") is not None else ()
        return (line("_PHOTO_RIN", f"MH:P{number}"), line("_FILESIZE", str(size)), *parent)


def _portraits(files: Mapping[str, ProjectPath], data: ExportData, bare: Set[PersonId]) -> dict[str, str]:
    """xref of a person -> path of their portrait: the first picture called one that belongs to nobody else."""
    owners: dict[MediaId, int] = {}
    for person in data.everyone.values():
        for media in set(person.media):
            owners[media] = owners.get(media, 0) + 1
    exported = {_media_id(path): path for path in files}
    found: dict[str, str] = {}
    for person in (p for p in data.persons if p.id not in bare):
        for media in person.media:
            if media not in exported or owners[media] != 1 or not data.is_public(person.id):
                continue
            file = data.media[media]
            if _PORTRAIT in normalize(f"{file.caption or ''} {PurePosixPath(file.path).name}"):
                found[xref_of("I", person.id)] = exported[media]
                break
    return found


def _with_portrait(node: GedNode, portraits: Mapping[str, str], cutouts: Mapping[str, str]) -> GedNode:
    """The portrait as a pair of pictures, before the other pictures of the card."""
    path = portraits.get(node.xref or "")
    portrait = next((c for c in node.all("OBJE") if _path(c) == path), None)
    if node.tag != "INDI" or path is None or portrait is None:
        return node
    whole = _with_children(portrait, (*portrait.children, line("_PRIM", "Y"), line("_PRIM_CUTOUT", "Y")))
    renamed = tuple(
        GedNode(tag="FILE", value=cutouts[path], children=c.children) if c.tag == "FILE" else c
        for c in portrait.children
    )
    cutout = _with_children(portrait, (*renamed, line("_PRIM", "Y"), line("_CUTOUT", "Y")))
    others = [c for c in node.children if c is not portrait]
    at = next((i for i, c in enumerate(node.children) if c.tag == "OBJE"), len(others))
    return _with_children(node, (*others[:at], whole, cutout, *others[at:]))


def _with_rin(node: GedNode) -> GedNode:
    if node.tag != "INDI":
        return node
    return _with_children(node, (line("RIN", f"MH:{(node.xref or '').strip('@')}"), *node.children))


def _with_jpeg(node: GedNode) -> GedNode:
    """`jpeg` is what the trials with the program used, not the `jpg` of the standard."""
    value = "jpeg" if node.tag == "FORM" and node.value == "jpg" else node.value
    return GedNode(tag=node.tag, xref=node.xref, value=value, children=tuple(_with_jpeg(c) for c in node.children))


def _pictures(node: GedNode) -> Iterator[GedNode]:
    """Pictures of the citations anywhere under `node`."""
    for child in node.children:
        if child.tag == "SOUR":
            yield from child.all("OBJE")
        else:
            yield from _pictures(child)


def _with_children(node: GedNode, children: tuple[GedNode, ...]) -> GedNode:
    return GedNode(tag=node.tag, xref=node.xref, value=node.value, children=children)


def _path(picture: GedNode) -> str | None:
    return picture.text("FILE")


def _cutout_path(path: str) -> str:
    pure = PurePosixPath(path)
    return str(pure.with_name(f"{pure.stem}_cutout{pure.suffix}"))


def _media_id(path: str) -> MediaId:
    return MediaId(PurePosixPath(path).stem.removesuffix("_cutout"))
