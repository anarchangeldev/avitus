"""Book map and register columns: quick orientation in a book (port of mapa_knihy.py)."""

import re
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from rodokmen.errors import RodokmenError
from rodokmen.images.ops import MAX_PIXELS, Box, ImageInfo, load, save, shrunk
from rodokmen.model.values import Region

MAX_PART = 1500  # tallest part of a column strip: a taller picture gets shrunk for Claude and small script is lost
OVERLAP = 80  # pixels shared by neighbouring strips and parts, so that no line falls between them
_TILE_WIDTH = 1600
_RED = "#B00000"
_DERIVED = re.compile(  # what this app adds to names: kind of an aid, hash with the part of an aid, crop, overview
    r"^(?:nahled|ramecek)_|~[0-9a-f]{6,}(?:_s\d+(?:_\d+)?|_[hv]_\d)?|-vyrez(-\d+){4}|-prehled"
)
_OPAQUE = re.compile(  # names whose digits say nothing: image cache, AHMP and ZA Opava identifiers, FamilySearch
    r"[0-9a-fA-F]{16,}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|3_1_.*"
)


def parse_columns(text: str) -> int | tuple[float, ...]:
    """`4` = that many equal strips; `0.3,0.55,0.8` = the borders between them, as fractions of the width."""
    try:
        if text.strip().isdecimal():
            count = int(text)
            column_bounds(12, count)  # refused here, before anything is downloaded
            return count
        borders = tuple(float(part) for part in text.split(","))
    except ValueError:
        borders = ()
    increasing = all(a < b for a, b in pairwise((0.0, *borders, 1.0)))
    if not borders or len(borders) > 11 or not increasing:
        raise RodokmenError(
            "usage",
            f"--columns {text}: počet pruhů 2–12, nebo rostoucí hranice mezi 0 a 1.",
            "Např. --columns 4, nebo --columns 0.3,0.55,0.8.",
        )
    return borders


def column_bounds(width: int, columns: int | Sequence[float], overlap_px: int = OVERLAP) -> list[tuple[int, int]]:
    """(left, right) of the vertical strips, `columns` equal ones or divided at the given fractions; neighbours share
    `overlap_px` pixels."""
    if isinstance(columns, int):
        if not 2 <= columns <= 12:
            raise RodokmenError("usage", f"--columns {columns}: počet pruhů 2–12", "Zadej počet sloupců rejstříku.")
        columns = [k / columns for k in range(1, columns)]
    edges = [0, *(round(border * width) for border in columns), width]
    half, last = overlap_px // 2, len(edges) - 2
    return [
        (max(0, edges[k] - (half if k else 0)), min(width, edges[k + 1] + (half if k < last else 0)))
        for k in range(last + 1)
    ]


def part_bounds(height: int, max_height: int = MAX_PART, overlap_px: int = OVERLAP) -> list[tuple[int, int]]:
    """(top, bottom) of the parts of a strip, each at most `max_height` tall."""
    count = max(1, -(-(height - overlap_px) // (max_height - overlap_px)))
    part = -(-(height + (count - 1) * overlap_px) // count)
    tops = [min(k * (part - overlap_px), max(0, height - part)) for k in range(count)]
    return [(top, top + min(part, height)) for top in tops]


def strips(
    src: Path, out_dir: Path, *, columns: int | Sequence[float], box: Box | None = None, name: str | None = None
) -> tuple[ImageInfo, ...]:
    """Cut a register page (or its `box`) into labelled column strips at full resolution, long strips into parts.

    The regions are in pixels of the whole source picture, also with a box."""
    image = load(src, upright=True).image
    x, y = 0, 0
    if box is not None:
        area = box.region(image.width, image.height)
        x, y = area.x, area.y
        image = image.crop((x, y, x + area.width, y + area.height))
    across, down = column_bounds(image.width, columns), part_bounds(image.height)
    frame = frame_labels([src])[0]
    result: list[ImageInfo] = []
    for k, (left, right) in enumerate(across, 1):
        for d, (top, bottom) in enumerate(down, 1):
            label = f"{frame} · sloupec {k}/{len(across)}"
            suffix = ""
            if len(down) > 1:  # "from the top"; the built-in font has no Czech letters such as í ("díl")
                label += f" · shora {d}/{len(down)}"
                suffix = f"_{d}"
            sheet = _labelled(image.crop((left, top, right, bottom)), label, above=True, band=48, size=32)
            out = out_dir / f"{name or src.stem}_s{k}{suffix}.jpg"
            save(sheet, out, quality=92, subsampling=0)
            region = Region(x=x + left, y=y + top, width=right - left, height=bottom - top)
            result.append(ImageInfo(path=out, width=sheet.width, height=sheet.height, region=region))
    return tuple(result)


def frame_labels(paths: list[Path]) -> list[str]:
    """`sn. 12` by the last number in the name; without one `obr. 3`, the position among all the pictures."""
    labels: list[str] = []
    for position, path in enumerate(paths, 1):
        stem = _DERIVED.sub("", path.stem)
        numbers: list[str] = [] if _OPAQUE.fullmatch(stem) else re.findall(r"\d+", stem)
        labels.append(f"sn. {numbers[-1]}" if numbers else f"obr. {position}")
    return labels


def montage(
    paths: list[Path], out: Path, *, columns: int, max_rows: int = 15, labels: list[str] | None = None
) -> ImageInfo:
    """One sheet of pictures labelled with their frame numbers: 1 column = book map, more = side by side.

    `labels` (one per path) are needed when the paths do not carry the numbers, or are one part of a longer row."""
    if not paths or columns < 1 or len(paths) > columns * max_rows:
        room = max(columns, 0) * max_rows
        raise RodokmenError(
            "usage",
            f"Do mapy se vejde 1 až {room} obrázků ({columns} vedle sebe), dostal jsem {len(paths)}.",
            "Rozděl snímky do víc map.",
        )
    tiles: list[Image.Image] = []
    for path, label in zip(paths, labels or frame_labels(paths), strict=True):
        image = load(path, upright=True).image
        image = shrunk(image, (_TILE_WIDTH, image.height))
        above = columns > 1
        tile = _labelled(image, label, above=above, band=56 if above else 170, size=40)
        tiles.append(ImageOps.expand(tile, border=2, fill="#888888"))
    across = min(columns, len(tiles))
    widths = [max(tile.width for tile in tiles[k::across]) for k in range(across)]
    rows = [tiles[k : k + across] for k in range(0, len(tiles), across)]
    heights = [max(tile.height for tile in row) for row in rows]
    if sum(widths) * sum(heights) > MAX_PIXELS:
        raise RodokmenError("usage", "Mapa by byla příliš velká.", "Vyřízni z obrázků jen potřebnou část.")
    sheet = Image.new("RGB", (sum(widths), sum(heights)), "white")
    for r, row in enumerate(rows):
        for c, tile in enumerate(row):
            sheet.paste(tile, (sum(widths[:c]), sum(heights[:r])))
    save(sheet, out, quality=85)
    return ImageInfo(path=out, width=sheet.width, height=sheet.height)


def _labelled(image: Image.Image, label: str, *, above: bool, band: int, size: int) -> Image.Image:
    """The picture with a white band above (or left of) it carrying the label."""
    left, top = (0, band) if above else (band, 0)
    sheet = Image.new("RGB", (image.width + left, image.height + top), "white")
    sheet.paste(image, (left, top))
    font = ImageFont.load_default(size)
    if above:
        ImageDraw.Draw(sheet).text((sheet.width / 2, 6), label, fill=_RED, font=font, anchor="ma")
    else:
        ImageDraw.Draw(sheet).text((12, sheet.height / 2), label, fill=_RED, font=font, anchor="lm")
    return sheet
