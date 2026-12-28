"""What every archive adapter shares: the interface, stored descriptions, delivery of a scan and tiles.

An adapter only knows its portal: it asks `ctx.fetcher` (brake, cache and log are behind it), parses the answer
and hands the scan to `deliver`. It never writes entities; a command turns `VolumeDescription` into drafts.

Error codes of the adapters (RodokmenError.code); a stop of the brake is no error but SystemExit:

- `usage`, `not_supported`: a wrong question, nothing was sent
- `network`, `certificate`: from the client, no answer at all
- `archive_error`: the archive answered with an HTTP error
- `unexpected_answer`: the answer is not what the portal used to send, its pages have probably changed
- `not_found`, `scan_not_found`, `card_not_found`, `no_match`: the archive does not have it
- `no_scans`, `frame_out_of_range`, `ambiguous_frame`, `no_link`, `link_mismatch`: the volume has no such frame or link
- `volume_unknown`, `description_missing`: a link needs the stored description of the volume
- `link_expired` (Matricula), `card_mismatch`, `no_image` (police registrations), `too_many_results` (Porta fontium)
- `image_incomplete`, `image_invalid`, `image_write`, `tile_missing`, `out_required`: the picture or its file
- `geocoder_unavailable`: Nominatim, any failure but an unexpected answer
"""

import hashlib
import io
import itertools
import math
import os
import re
import tempfile
import threading
from collections.abc import Callable, Collection, Mapping
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, NoReturn, Protocol, Self

from PIL import Image
from pydantic import Field, model_validator

from rodokmen.errors import RodokmenError
from rodokmen.images import ops
from rodokmen.images.ops import MAX_PIXELS, Box
from rodokmen.model.base import FilePath, Frozen
from rodokmen.model.dates import Period
from rodokmen.model.enums import RecordKind, SourceKind
from rodokmen.model.values import Region
from rodokmen.net.cache import is_complete, is_complete_file
from rodokmen.net.http import Fetcher, Headers
from rodokmen.net.rules import Rules
from rodokmen.system import SYSTEM

PARTIAL_FAILURES = ("network", "archive_error", "unexpected_answer")
"""Failures of a later page or title after which the hits found so far are still worth returning."""
TILE_THREADS = 4  # like the old tools: much faster than one, no heavier for the archive than a browser

_ORIENTATION = 0x0112
_NAME_LENGTH = 120
_PLAIN_NAME = re.compile(r"[a-z0-9_][a-z0-9._-]*")
_SIZE_TOLERANCE = 2  # px; portals round a reduced level up or down, and so do the edges of a box
_temp_serial = itertools.count()


class VolumeHit(Frozen):
    """One volume in the search results; texts as the portal gives them."""

    id: str
    title: str
    shelfmark: str | None = None
    years: str | None = None
    kinds: str | None = None
    places: str | None = None
    frames: int | None = None  # 0 = the portal publishes no scans of it
    note: str | None = None


class SearchResult(Frozen):
    hits: tuple[VolumeHit, ...]
    total: int | None = None  # what the archive reports, if it does; may be more than `hits`
    complete: bool = True
    notes: tuple[str, ...] = ()
    """Czech lines for the user: a village of the same name, which page or title failed and why, no hits in a title."""

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if not self.complete and not self.notes:
            raise ValueError("neúplný výsledek hledání musí mít poznámku, co v něm chybí")
        return self


class VolumeDescription(VolumeHit):
    url: str
    archive: str | None = None  # who keeps the volume, when the portal says so: one portal may serve several archives
    source_kind: SourceKind
    covers: Period | None = None


class ImageRequest(Frozen):
    volume: str
    frame: int = Field(ge=0)
    level: int = Field(default=1, ge=0, le=10)
    """Halvings, as in the old tools: 0 = full resolution, 1 = half (default), 2 = quarter. Overview ignores it."""
    box: Box | None = None
    overview: bool = False
    out: Path | None = None

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.overview and self.box is not None:
            raise ValueError("přehled ukazuje celý snímek, výřez k němu nepatří")
        return self


class ImageResult(Frozen):
    path: FilePath
    cache_path: FilePath | None
    width: int  # of the whole scan in full resolution, not of the file at `path`
    height: int
    file_width: int  # of the file at `path`
    file_height: int
    reduction: float  # 2 = the file is half the size its area has in full resolution
    from_cache: bool
    link: str | None
    notes: tuple[str, ...] = ()  # Czech lines read with the image: names on a card, citation (karton/obraz)


@dataclass(frozen=True)
class ArchiveContext:
    fetcher: Fetcher
    rules: Rules
    root: Path | None  # project folder; None = outside a project


class Adapter(Protocol):
    """One portal. An operation the portal does not offer calls `not_supported`."""

    @property
    def name(self) -> str:
        """The portal name in commands, file names and the registry."""
        ...

    @property
    def site(self) -> str:
        """The site (domain suffix) in the archive rules."""
        ...

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        """A list that is cut short must never pass as whole (`complete=False` and a note naming what is missing).

        When a later page or title fails with one of PARTIAL_FAILURES, return the hits found so far as incomplete;
        with no hits yet, let the error through. "certificate" is always raised, and a stop of
        the brake (SystemExit) is never caught.
        """
        ...

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription: ...

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult: ...

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        """A permanent link for people; never asks the network."""
        ...


type Operation = Literal["search", "volume", "image", "link"]
_OPERATIONS: dict[Operation, str] = {
    "search": "hledání",
    "volume": "popis svazku",
    "image": "stažení snímku",
    "link": "odkaz na snímek",
}


def not_supported(adapter: Adapter, operation: Operation, hint: str) -> NoReturn:
    raise RodokmenError("not_supported", f"Portál {adapter.name} neumí {_OPERATIONS[operation]}.", hint)


def check_options(options: Mapping[str, str], allowed: Collection[str]) -> None:
    unknown = sorted(set(options) - set(allowed))
    if unknown:
        raise RodokmenError(
            "usage",
            f"Neznámá volba --opt: {', '.join(unknown)}.",
            f"Povolené volby: {', '.join(sorted(allowed)) or 'žádné'}.",
        )


def safe_name(name: str) -> str:
    """A file name for any text. Plain names stay; a changed one gets "~" and a hash, so no two texts collide
    (not even on a disk that ignores case)."""
    ending = re.search(r"\.[A-Za-z0-9]{1,5}\Z", name)
    suffix = ending.group() if ending else ""
    return _safe_stem(name, suffix) + suffix.lower()


def _safe_stem(name: str, suffix: str = "") -> str:
    """`safe_name` without the `suffix` of `name`."""
    if len(name) <= _NAME_LENGTH and _PLAIN_NAME.fullmatch(name):
        return name.removesuffix(suffix)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", name.removesuffix(suffix))
    digest = hashlib.sha1(name.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return f"{stem[:_NAME_LENGTH].lstrip('-') or '_'}~{digest}"


class Descriptions:
    """Descriptions of volumes in `.rodokmen/archives/<adapter>/`, so that each is downloaded only once.

    `name` is the id with a suffix, e.g. `f"{id}.json"`. Without a project nothing is stored or found. Store only
    what was successfully parsed, or an error page would stay there for good. A disk error is no failure: the
    folder only saves requests.
    """

    def __init__(self, root: Path | None, adapter: str) -> None:
        self._folder = None if root is None else root / ".rodokmen" / "archives" / safe_name(adapter)

    def read(self, name: str) -> bytes | None:
        if self._folder is None:
            return None
        try:
            return (self._folder / safe_name(name)).read_bytes()
        except OSError:
            return None

    def read_text(self, name: str) -> str | None:
        data = self.read(name)
        try:
            return None if data is None else data.decode("utf-8")
        except UnicodeDecodeError:  # damaged: download it again
            return None

    def write(self, name: str, data: str | bytes) -> None:
        if self._folder is None:
            return
        path = self._folder / safe_name(name)
        temp = path.with_name(f".{os.getpid()}.{next(_temp_serial)}.tmp")
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            temp.write_bytes(data.encode() if isinstance(data, str) else data)
            SYSTEM.replace(temp, path)
        except OSError:
            with suppress(OSError):
                temp.unlink()


def deliver(
    ctx: ArchiveContext,
    adapter: Adapter,
    req: ImageRequest,
    scan: Path | bytes,
    *,
    link: str | None = None,
    from_cache: bool = False,
    scan_level: int | None = 0,
    full_size: tuple[int, int] | None = None,
    cropped: bool = False,
    notes: tuple[str, ...] = (),
) -> ImageResult:
    """Turn the whole scan into what was asked for.

    `scan` is the file in the image cache, or the bytes when it is not there: `response.cache_path or response.body`.
    Full resolution without a crop and without `out` is the cache file itself. Everything else is written to `out`
    or to `pracovni/archiv/` of the project, where a crop and an overview have names of their own (another level of
    the same picture overwrites the last one); without a project, `out` is required.

    A portal that serves reduced levels itself passes the level of `scan` in `scan_level` and the size of the full
    resolution in `full_size`; the scan may be coarser than `req.level` only for an overview.
    A portal that serves any width (IIIF) and was asked for a suitable one passes None: the scan is then neither checked
    nor reduced any more.

    `cropped`: `scan` shows only `req.box` already (`fetch_tiles` with `box`) and is only reduced to `req.level`. It has
    to be bytes, never a cache file, and `full_size` is required, as the picture itself no longer tells it.

    When `full_size` is given, a scan whose size does not fit `scan_level` and `cropped` is a ValueError.

    `notes` go into the result.
    """
    if scan_level != 0 and (full_size is None or (scan_level or 0) < 0):
        raise ValueError("scan_level needs full_size and cannot be negative")
    if scan_level is not None and scan_level > req.level and not req.overview:
        raise ValueError(f"scan_level {scan_level} is coarser than the requested level {req.level}")
    if cropped and (req.box is None or full_size is None or isinstance(scan, Path)):
        raise ValueError("a cropped scan needs a box in the request, full_size, and bytes instead of a cache file")
    cache_path = scan if isinstance(scan, Path) else None
    if not (is_complete_file(scan) if isinstance(scan, Path) else is_complete(scan)):
        raise RodokmenError(
            "image_incomplete",
            f"Snímek {req.frame} svazku {req.volume} není celý obrázek (portál {adapter.name}).",
            "Stažení se přerušilo, nebo archiv místo snímku poslal jinou stránku. Zkus to později.",
        )

    size = _upright_size(scan)
    if full_size is not None and scan_level is not None:
        _check_size(size, full_size, scan_level, req.box if cropped else None)
    width, height = full_size or size

    def result(path: Path, file_size: tuple[int, int]) -> ImageResult:
        shown = Region(x=0, y=0, width=width, height=height) if req.box is None else req.box.region(width, height)
        return ImageResult(
            path=path,
            cache_path=cache_path,
            width=width,
            height=height,
            file_width=file_size[0],
            file_height=file_size[1],
            reduction=round(max(shown.width, shown.height) / max(file_size), 2),
            from_cache=from_cache,
            link=link,
            notes=notes,
        )

    level = 0 if scan_level is None else max(0, req.level - scan_level)
    untouched = level == 0 and req.box is None and not req.overview
    if cache_path is not None and untouched and req.out is None:
        return result(cache_path, size)

    out = req.out or _default_out(ctx, adapter, req)
    if isinstance(scan, Path):
        _render(scan, size, out, req, level, cropped)
    else:
        with tempfile.TemporaryDirectory(prefix="rodokmen_") as folder:  # the image operations read files
            file = Path(folder) / "scan"
            file.write_bytes(scan)
            _render(file, size, out, req, level, cropped)
    return result(out, _upright_size(out))


def _check_size(size: tuple[int, int], full_size: tuple[int, int], scan_level: int, box: Box | None) -> None:
    """A wrong `cropped` would crop twice, or pass a part as the whole scan. `box` = the scan shows only this area."""
    expected = (math.ceil(full_size[0] / 2**scan_level), math.ceil(full_size[1] / 2**scan_level))
    if box is not None:
        region = box.region(*expected)
        expected = (region.width, region.height)
    if any(abs(found - wanted) > _SIZE_TOLERANCE for found, wanted in zip(size, expected, strict=True)):
        raise ValueError(
            f"the scan of {size[0]} x {size[1]} px does not fit full_size, scan_level and cropped: "
            f"expected {expected[0]} x {expected[1]}"
        )


def _default_out(ctx: ArchiveContext, adapter: Adapter, req: ImageRequest) -> Path:
    """A crop or an overview has its own name, so that it never overwrites the whole frame.

    Only the volume may be shortened: the frame stays at the end, `bookmap.frame_labels` reads it from there."""
    if ctx.root is None:
        raise RodokmenError(
            "out_required",
            "Mimo projekt nevím, kam snímek uložit.",
            "Přidej --out SOUBOR, nebo spusť příkaz v projektu.",
        )
    part = ""
    if req.overview:
        part = "-prehled"
    elif req.box is not None:  # per mille of the width and height
        part = "-vyrez" + "".join(f"-{round(edge * 1000)}" for edge in (req.box.x0, req.box.y0, req.box.x1, req.box.y1))
    volume = _safe_stem(f"{adapter.name}-{req.volume}")
    return ctx.root / "pracovni" / "archiv" / f"{volume}-{req.frame}{part}.jpg"


def _render(src: Path, size: tuple[int, int], out: Path, req: ImageRequest, level: int, cropped: bool) -> None:
    """Write the picture asked for; `size` is the upright size of `src`."""
    if req.overview:
        ops.overview(src, out)
    elif req.box is not None and not (cropped and level == 0):
        box = None if cropped else req.box
        sides = size if box is None else (box.region(*size).width, box.region(*size).height)
        ops.crop(src, out, box, max_side=max(1, round(max(sides) / 2**level)))
    else:
        ops.downscale(src, out, 2**level)


def _upright_size(scan: Path | bytes) -> tuple[int, int]:
    """Size as a viewer shows it (and as `Box` counts it), read from the header only."""
    try:
        with Image.open(scan if isinstance(scan, Path) else io.BytesIO(scan)) as image:
            turned = image.getexif().get(_ORIENTATION, 1) in (5, 6, 7, 8)
            return (image.height, image.width) if turned else image.size
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        name = f"Soubor {scan}" if isinstance(scan, Path) else "Stažený snímek"
        raise RodokmenError("image_invalid", f"{name} není čitelný obrázek ({exc}).", "Stáhni snímek znovu.") from exc


def overview_halvings(width: int, height: int, most: int) -> int:
    """How many times a scan may be halved, at most `most`, and still be big enough for an overview."""
    halvings = 0
    while halvings < most:
        scale = 2 ** (halvings + 1)
        if math.ceil(width / scale) * math.ceil(height / scale) < ops.OVERVIEW_PIXELS:
            break
        halvings += 1
    return halvings


def fetch_tiles(
    ctx: ArchiveContext,
    url: Callable[[int, int], str],
    *,
    width: int,
    height: int,
    tile_size: int = 256,
    overlap: int = 0,
    headers: Headers = (),
    retries: int = 0,
    box: Box | None = None,
) -> bytes:
    """Download the tiles of one level and return the composed JPEG, ready for `deliver`.

    `url(column, row)` gives the address of a tile, `width` and `height` are the size of that level. DZI: `tile_size`
    and `overlap` from the XML; Zoomify: no overlap, the caller counts the TileGroup in `url`.

    With `box` only the tiles under it are downloaded and the result is already cropped (`deliver(cropped=True)`). Its
    pixels are `box.region(width, height)` of this level: left and top edge and both sides are rounded to the nearest
    pixel, then clipped to the picture. That is the same call `ops.crop` makes, so the size equals that of a crop of
    the whole composed level. An overview shows the whole scan and has no box.

    The limit of MAX_PIXELS holds for the whole level even with a box: a bigger one is a broken description.

    The first failure ends the remaining tiles. A stop of the brake (SystemExit) wins over other errors; the errors of
    the fetcher ("network", "certificate") pass through, a tile that is missing or damaged is `tile_missing`.
    """
    if width < 1 or height < 1 or width * height > MAX_PIXELS:
        raise RodokmenError(
            "image_invalid",
            f"Archiv udává nesmyslný rozměr snímku {width} × {height}.",
            "Zkontroluj snímek v prohlížeči.",
        )
    if tile_size < 1 or overlap < 0:
        raise RodokmenError(
            "image_invalid",
            f"Archiv udává nesmyslné dlaždice (velikost {tile_size}, přesah {overlap}).",
            "Zkontroluj snímek v prohlížeči.",
        )
    columns, rows = math.ceil(width / tile_size), math.ceil(height / tile_size)
    area = Region(x=0, y=0, width=width, height=height) if box is None else box.region(width, height)
    cells = [
        (column, row)
        for row in range(area.y // tile_size, (area.y + area.height - 1) // tile_size + 1)
        for column in range(area.x // tile_size, (area.x + area.width - 1) // tile_size + 1)
    ]
    bodies = _download([url(*cell) for cell in cells], ctx.fetcher, headers, retries)

    canvas = Image.new("RGB", (area.width, area.height), "white")
    for (column, row), body in zip(cells, bodies, strict=True):
        x, y = column * tile_size, row * tile_size
        cell_width, cell_height = min(tile_size, width - x), min(tile_size, height - y)
        left, top = overlap if column else 0, overlap if row else 0
        try:
            with Image.open(io.BytesIO(body)) as opened:
                tile = opened.convert("RGB")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise _tile_missing(url(column, row), str(exc)) from exc
        # portals round the size of a reduced level up or down: the last tile may be a pixel short
        short_x = left + cell_width - tile.width - (column == columns - 1)
        short_y = top + cell_height - tile.height - (row == rows - 1)
        if short_x > 0 or short_y > 0:
            raise _tile_missing(url(column, row), f"má jen {tile.width} × {tile.height} px")
        right, bottom = min(tile.width, left + cell_width), min(tile.height, top + cell_height)
        canvas.paste(tile.crop((left, top, right, bottom)), (x - area.x, y - area.y))  # what sticks out is clipped

    file = io.BytesIO()
    try:
        canvas.save(file, "JPEG", quality=92)
    except (OSError, ValueError) as exc:  # a side over 65 535 px
        raise RodokmenError(
            "image_write",
            f"Obrázek {area.width} × {area.height} se nepodařilo složit ({exc}).",
            "Zkus větší zmenšení (--level).",
        ) from exc
    return file.getvalue()


def _download(urls: list[str], fetcher: Fetcher, headers: Headers, retries: int) -> list[bytes]:
    failed = threading.Event()

    def one(url: str) -> bytes:
        if failed.is_set():  # taken from the queue before it was cancelled
            return b""
        try:
            response = fetcher.get(url, headers=headers, image=True, retries=retries)
            if response.status != 200:
                raise _tile_missing(url, f"HTTP {response.status}")
            if not is_complete(response.body):
                raise _tile_missing(url, "není to celý obrázek")
            return response.body
        except BaseException:
            failed.set()
            raise

    pool = ThreadPoolExecutor(TILE_THREADS)
    try:
        futures = [pool.submit(one, url) for url in urls]
        wait(futures, return_when=FIRST_EXCEPTION)
    finally:  # also on Ctrl+C; waits only for the tiles already on their way
        pool.shutdown(cancel_futures=True)
    errors = [error for future in futures if not future.cancelled() and (error := future.exception()) is not None]
    if errors:
        raise next((error for error in errors if not isinstance(error, Exception)), errors[0])
    return [future.result() for future in futures]


def _tile_missing(url: str, reason: str) -> RodokmenError:
    return RodokmenError(
        "tile_missing",
        f"Dlaždice {url} chybí ({reason}), snímek nejde složit.",
        "Zkus to později, nebo jiné zmenšení (--level).",
    )


_EVENT_STEMS: Final = (
    (RecordKind.BIRTH, re.compile(r"naroz|n[aá]rod|pokřt|křt", re.I), re.compile(r"\*|N")),
    (RecordKind.MARRIAGE, re.compile(r"oddan|sňat|snub", re.I), re.compile(r"oo|O")),
    (RecordKind.DEATH, re.compile(r"zemř|úmrt", re.I), re.compile(r"\+|Z")),
)
_EVENT_SIGNS: Final = re.compile(r"(?:\*|\+|oo|[NOZi])+")


def events_in(kinds: str | None) -> tuple[RecordKind, ...]:
    """What a register holds, from the words ("matrika NAROZENÝCH, ODDANÝCH") or signs ("* N, oo O") of a portal."""
    words = [word for word in re.split(r"[\s,;()]+", kinds or "") if word]
    signs = [word for word in words if _EVENT_SIGNS.fullmatch(word)]
    return tuple(
        event
        for event, stem, sign in _EVENT_STEMS
        if any(stem.search(word) for word in words) or any(sign.search(word) for word in signs)
    )
