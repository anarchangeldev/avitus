"""Pictures of the export (`OBJE`) and the files they need."""

from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

from rodokmen.exchange.export.marks import Marks
from rodokmen.exchange.export.nodes import group, line, pointer, xref_of
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import MediaId
from rodokmen.model.text import ProjectPath

_WORKING_KINDS: Final = (MediaKind.QUERY_OUTPUT, MediaKind.TREE_EXPORT)  # research output, not pictures of the family
_WHOLE_PAGES: Final = (MediaKind.SCAN, MediaKind.PAGE, MediaKind.FRAME)
_FORMATS: Final = {"image/jpeg": "jpg", "image/tiff": "tif"}  # the names 5.5.1 lists


class PictureWriter:
    """Writes only pictures of `media`; the caller leaves the hidden ones out."""

    def __init__(
        self,
        root: Path,
        media: Mapping[MediaId, MediaFile],
        version: GedcomVersion,
        marks: Marks,
        *,
        with_scans: bool = False,
    ) -> None:
        self._root = root
        self._media = media
        self._version = version
        self._marks = marks
        self._with_scans = with_scans
        self._pages: set[MediaId] = set()
        self._used: dict[MediaId, str] = {}  # -> path in the export
        self._missing: set[MediaId] = set()
        self._untitled: set[MediaId] = set()

    def nodes(self, ids: Iterable[MediaId]) -> tuple[GedNode, ...]:
        return tuple(self._node(self._media[i]) for i in dict.fromkeys(ids) if self._usable(i))

    def records(self) -> tuple[GedNode, ...]:
        """The records that 7 points to; 5.5.1 has every picture in place."""
        if self._version is not GedcomVersion.V7:
            return ()
        used = sorted(self._used, key=lambda i: i.number)
        return tuple(group("OBJE", *self._file(self._media[i]), xref=xref_of("O", i)) for i in used)

    def files(self) -> dict[str, ProjectPath]:
        """Path in the export -> file of the project."""
        return {self._used[i]: self._media[i].path for i in sorted(self._used, key=lambda i: i.number)}

    def missing(self) -> tuple[MediaId, ...]:
        return tuple(sorted(self._missing, key=lambda i: i.number))

    def pages_left_out(self) -> int:
        """Whole pages that would be in the export with `with_scans`."""
        return len(self._pages)

    def untitled(self) -> tuple[MediaId, ...]:
        """Pictures written without their caption, because it names a withheld person."""
        return tuple(sorted(self._untitled, key=lambda i: i.number))

    def _usable(self, id: MediaId) -> bool:
        file = self._media.get(id)
        if file is None or file.kind in _WORKING_KINDS:
            return False
        if file.kind in _WHOLE_PAGES and not self._with_scans:
            self._pages.add(id)
            return False
        if id in self._used:
            return True
        if not (self._root / file.path).is_file():
            self._missing.add(id)
            return False
        self._used[id] = f"media/{id}{PurePosixPath(file.path).suffix.lower()}"  # the file name may name people
        return True

    def _node(self, file: MediaFile) -> GedNode:
        if self._version is GedcomVersion.V7:
            return pointer("OBJE", xref_of("O", file.id))
        return group("OBJE", *self._file(file))

    def _file(self, file: MediaFile) -> tuple[GedNode, ...]:
        title = self._title(file)
        path = self._used[file.id]
        if self._version is GedcomVersion.V7:
            return (line("FILE", path, line("FORM", file.mime), *title),)
        return (line("FILE", path, line("FORM", _format(file.mime))), *title)

    def _title(self, file: MediaFile) -> tuple[GedNode, ...]:
        if not file.caption:
            return ()
        if self._marks.names_withheld(file.caption):
            self._untitled.add(file.id)
            return ()
        return (line("TITL", self._marks.plain(file.caption, file.id)),)


def _format(mime: str) -> str:
    return _FORMATS.get(mime) or mime.partition("/")[2] or mime
