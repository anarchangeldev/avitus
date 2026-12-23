"""`rodokmen image book-map` and `columns` over a book in an archive (mapa_knihy.py <archiv> <kniha> <od> <do>).

The frames are downloaded through the adapter of the portal, so with its cache, pace and limits, one after another.
"""

import hashlib
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from rodokmen.archives import ADAPTERS
from rodokmen.archives.base import ImageRequest, ImageResult, safe_name
from rodokmen.commands.archive import open_archive
from rodokmen.commands.image import (
    COLUMNS_NOTE,
    TOP_STRIP,
    BookMapOutput,
    ImagesOutput,
    assemble_map,
    checked_out,
)
from rodokmen.errors import RodokmenError
from rodokmen.images.bookmap import parse_columns, strips
from rodokmen.images.ops import Box, ImageInfo
from rodokmen.model.base import Frozen, evolve
from rodokmen.project import load_project

_MAP_FRAMES: Final = 60  # one map must not turn into a download of the whole book
_MAP_STEP: Final = 10
_COLUMN_FRAMES: Final = 4  # each in full resolution and several pictures to read
_HINT: Final = "Tvar: PORTÁL SVAZEK OD DO [KROK], např. aron SVAZEK 10 200 10."


class BookRange(Frozen):
    portal: str
    volume: str
    frames: tuple[int, ...]


def names_a_book(items: Sequence[str]) -> bool:
    """A portal and not a file of that name."""
    return bool(items) and items[0] in ADAPTERS and not Path(items[0]).is_file()


def map_range(items: Sequence[str]) -> BookRange:
    return _range(items, step=_MAP_STEP, most=_MAP_FRAMES)


def column_range(items: Sequence[str]) -> BookRange:
    return _range(items, step=1, most=_COLUMN_FRAMES)


def run_book_map_of_book(
    start: Path, book: BookRange, out: Path, *, columns: int, box: str | None, level: int
) -> BookMapOutput:
    if not 1 <= columns <= 12:
        raise RodokmenError("usage", "Mapa knihy chce --columns 1 až 12.", "rodokmen image book-map --help")
    area = Box.parse(box or TOP_STRIP)
    out = checked_out(out)
    with tempfile.TemporaryDirectory(prefix="mapa_") as folder:
        found, failure = _download(start, book, Path(folder), area, level)
        result = assemble_map(
            [image.path for _, image in found],
            out,
            columns=columns,
            labels=[f"sn. {frame}" for frame, _ in found],
            sources=None,
        )
    return result if failure is None else evolve(result, note=failure)


def run_columns_of_book(start: Path, book: BookRange, columns: str, box: str | None) -> ImagesOutput:
    """The regions are in pixels of the whole scan, also with a box."""
    borders = parse_columns(columns)
    area = None if box is None else Box.parse(box)
    out_dir = load_project(start).root / "pracovni" / "sloupce"
    variant = hashlib.sha1((box or "").encode()).hexdigest()[:6]
    files: list[ImageInfo] = []
    with tempfile.TemporaryDirectory(prefix="sloupce_") as folder:
        found, failure = _download(start, book, Path(folder), area, 0)
        for frame, image in found:
            name = f"{book.portal}-{safe_name(book.volume)}-{frame}~{variant}"
            cut = strips(image.path, out_dir, columns=borders, name=name)
            files += cut if area is None else _in_scan(cut, area, image)
    note = COLUMNS_NOTE if failure is None else f"{failure} {COLUMNS_NOTE}"
    return ImagesOutput(files=tuple(files), note=note)


def _range(items: Sequence[str], *, step: int, most: int) -> BookRange:
    numbers = items[2:]
    if len(numbers) not in (2, 3) or not all(number.isdecimal() for number in numbers):
        raise RodokmenError("usage", "Snímky knihy se zadávají čísly OD DO [KROK].", _HINT)
    first, last, every = [*map(int, numbers), step][:3]
    if first > last or every < 1:
        raise RodokmenError("usage", "Rozsah: OD nejvýš DO, KROK aspoň 1.", _HINT)
    frames = range(first, last + 1, every)
    if len(frames) > most:
        raise RodokmenError(
            "usage",
            f"{len(frames)} snímků je moc, nejvýš {most} – šetři archiv.",
            "Zvětši krok, nebo zuž rozsah.",
        )
    return BookRange(portal=items[0], volume=items[1], frames=tuple(frames))


def _download(
    start: Path, book: BookRange, folder: Path, box: Box | None, level: int
) -> tuple[list[tuple[int, ImageResult]], str | None]:
    """The first failure ends it, so that a broken portal is not asked again and again; what came before is kept.
    A stop of the brake ends the command."""
    archive = open_archive(start, book.portal, None, None)
    found: list[tuple[int, ImageResult]] = []
    for frame in book.frames:
        request = ImageRequest(volume=book.volume, frame=frame, level=level, box=box, out=folder / f"{frame}.jpg")
        try:
            found.append((frame, archive.adapter.image(archive.ctx, request)))
        except RodokmenError as exc:
            if not found:
                raise
            return found, f"Snímek {frame} se nepodařilo stáhnout ({exc.message.rstrip('.')}), dál jsem nestahoval."
    return found, None


def _in_scan(strips_: Sequence[ImageInfo], box: Box, image: ImageResult) -> list[ImageInfo]:
    """Regions of strips of a downloaded box, moved to where the box lies in the scan."""
    area = box.region(image.width, image.height)
    return [
        evolve(part, region=evolve(part.region, x=part.region.x + area.x, y=part.region.y + area.y))
        for part in strips_
        if part.region is not None
    ]
