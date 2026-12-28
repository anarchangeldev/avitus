"""Portals read only in the user's browser: cache keys, snippet results, tiles from the Chromium cache, JS snippets.

Nothing here asks an archive for anything; it only reads files the browser has already saved on this computer.
Storing the image in the shared cache is up to the caller.
"""

import base64
import json
import re
import sys
from collections.abc import Iterator, Sequence
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.net.cache import is_complete
from rodokmen.snippets import SNIPPETS, snippet_names

EBADATELNA_SITE = "ebadatelna.soapraha.cz"
FAMILYSEARCH_SITE = "www.familysearch.org"
ZA_OPAVA_SITE = "images.archives.cz"
AHMP_SITE = "digi-images.ahmp.cz"
TILED_SITES = frozenset({ZA_OPAVA_SITE, AHMP_SITE})
"""Sites whose image is composed from browser tiles, so it may be cached in half or in full resolution."""

_EBADATELNA = re.compile(r"ebadatelna\.soapraha\.cz/(d|a)/(\d+)/(\d+)")
# The ARK "3:1:XXXX-XXXX-XXX" is the same in the $dist address and in the permanent link /ark:/61903/3:1:…
_FAMILYSEARCH = re.compile(r"familysearch\.org/.*?\b3:1:([0-9A-Z]{4}-[0-9A-Z-]{4,})")
_ZA_OPAVA = re.compile(r"archives\.cz/da/showZoomifySeparate\?.*?\bmyImageUuid=([0-9A-Fa-f-]{32,36})")
_AHMP = re.compile(r"digi\.ahmp\.cz/pragapublica/showZoomifySeparate\?.*?\bmyImageUuid=([0-9A-Fa-f-]{32,36})")


def browser_key(address: str) -> tuple[str, str] | None:
    """(key in the image cache, site) of an image address from the browser; None for any other address."""
    if m := _EBADATELNA.search(address):
        return f"ebadatelna/{m[1]}/{m[2]}/sn{int(m[3]):04d}.jpg", EBADATELNA_SITE
    if m := _FAMILYSEARCH.search(address):
        return f"familysearch/3_1_{m[1]}.jpg", FAMILYSEARCH_SITE
    if m := _ZA_OPAVA.search(address):
        return f"zaopava/{m[1].replace('-', '').lower()}.jpg", ZA_OPAVA_SITE
    if m := _AHMP.search(address):
        return f"ahmp/{m[1].replace('-', '').lower()}.jpg", AHMP_SITE
    return None


def permalink(address: str) -> str | None:
    """The address of the image to keep; None when there is none. That of a picture of FamilySearch holds a token."""
    if m := _FAMILYSEARCH.search(address):
        return f"https://{FAMILYSEARCH_SITE}/ark:/61903/3:1:{m[1]}"
    return address if re.fullmatch(r"https?://\S+", address) else None


# --- result of a snippet saved to a file


class BrowserImage(Frozen):
    """A complete image a snippet took from the page; width and height are what the snippet reported."""

    key: str
    site: str
    address: str
    data: bytes
    width: int | None
    height: int | None


class _SnippetResult(BaseModel):
    """What the snippets return; the Czech keys are part of the snippets."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    address: str = Field(default="", alias="adresa")
    data: str = ""
    width: int | None = Field(default=None, alias="w")
    height: int | None = Field(default=None, alias="h")
    missing: JsonValue = Field(default=None, alias="chybi")


def read_snippet_result(path: Path) -> BrowserImage:
    """Read and check the file with a snippet result: a JSON object, or a JSON string with it (Playwright)."""
    result = _parse_result(path)
    if result.missing:
        raise RodokmenError(
            "missing_tiles",
            f"chybějící dlaždice: {result.missing} – prohlížeč je nenačetl",
            "spusť úryvek pro dlaždice znovu (doplní jen chybějící) a pak skládání",
        )
    source = browser_key(result.address)
    if source is None or not result.data.startswith("data:image/"):
        raise _not_a_result()
    try:
        data = base64.b64decode("".join(result.data.partition(",")[2].split()), validate=True)
    except ValueError:  # bad padding or characters that do not belong there
        data = b""
    if not is_complete(data):
        raise RodokmenError(
            "incomplete_image",
            "snímek z prohlížeče není celý (chybí konec obrázku)",
            "počkej na načtení a ulož ho znovu",
        )
    key, site = source
    return BrowserImage(key=key, site=site, address=result.address, data=data, width=result.width, height=result.height)


def _parse_result(path: Path) -> _SnippetResult:
    try:
        raw = path.read_bytes()
    except OSError as err:
        raise RodokmenError(
            "file_unreadable", f"soubor {path} nejde přečíst: {err.strerror}", "zkontroluj cestu"
        ) from err
    try:
        value: JsonValue = json.loads(raw)
    except ValueError as err:
        raise _not_a_result() from err
    if isinstance(value, str):
        sentence = value
        try:
            value = json.loads(sentence)
        except ValueError as err:  # the snippet returned a sentence, for example that the page is still loading
            raise RodokmenError(
                "not_snippet_result", f"úryvek nevrátil snímek: {sentence}", "oprav příčinu a spusť úryvek znovu"
            ) from err
    try:
        return _SnippetResult.model_validate(value)
    except ValidationError as err:
        raise _not_a_result() from err


def _not_a_result() -> RodokmenError:
    return RodokmenError(
        "not_snippet_result",
        "soubor není výsledek úryvku pro eBadatelnu, FamilySearch ani ZA Opava (chybí adresa snímku nebo obrázek)",
        "úryvky vypíše „rodokmen archive snippet NÁZEV“",
    )


# --- tiles from the browser cache (ZA Opava, AHMP)

TILE_SIZE = 256
_ENTRY_MAGIC = (0xFCFB6D1BA7725C30).to_bytes(8, "little")
_ENTRY_EOF = (0xF4FA6F45970D41D8).to_bytes(8, "little")
_ENTRY_HEADER = 24
_TILE = re.compile(r"/TileGroup\d+/(\d+)-(\d+)-(\d+)\.jpg$", re.IGNORECASE)
_IMAGE_PATH = re.compile(r"/ximage/\S+\.jpg", re.IGNORECASE)
_BROWSERS_MACOS = ("Google/Chrome", "Microsoft Edge", "BraveSoftware/Brave-Browser", "Chromium")
_BROWSERS_LINUX = ("google-chrome", "microsoft-edge", "BraveSoftware/Brave-Browser", "chromium")


class ComposedImage(Frozen):
    """An image composed from tiles. When tiles are missing, `data` is None and `missing` lists their (column, row)."""

    width: int
    height: int
    data: bytes | None
    missing: tuple[tuple[int, int], ...] = ()


def default_cache_folders(home: Path | None = None) -> tuple[Path, ...]:
    """Cache_Data folders of all profiles of Chrome, Edge, Brave and Chromium (macOS, Linux)."""
    home = home or Path.home()
    bases = [home / "Library" / "Caches" / name for name in _BROWSERS_MACOS]
    bases += [home / ".cache" / name for name in _BROWSERS_LINUX]
    return tuple(folder for base in bases for folder in sorted(base.glob("*/Cache/Cache_Data")))


def zoomify_levels(width: int, height: int) -> tuple[tuple[int, int], ...]:
    """Sizes of the Zoomify levels from the smallest (0) to the full resolution."""
    levels = [(width, height)]
    while width > TILE_SIZE or height > TILE_SIZE:
        width, height = (width + 1) // 2, (height + 1) // 2
        levels.insert(0, (width, height))
    return tuple(levels)


def compose_from_browser(
    image_path: str, width: int, height: int, *, full: bool = False, folders: Sequence[Path] | None = None
) -> ComposedImage:
    """Compose an image from the tiles the viewer has loaded into the browser cache; the archive gets no request.

    `image_path`, `width` and `height` are Z.imagePath, Z.imageW and Z.imageH of the viewer. Half resolution
    unless `full`. `folders` are Cache_Data folders, by default those of the installed browsers.
    """
    path = "/" + urlsplit(image_path).path.strip("/")
    if not _IMAGE_PATH.fullmatch(path) or width < 1 or height < 1:
        raise RodokmenError(
            "usage",
            f"neplatný snímek: „{image_path}“, rozměr {width}x{height}",
            "zadej celou cestu Z.imagePath (/ximage/….jpg) a Z.imageW x Z.imageH z prohlížeče snímků",
        )
    if folders is None:
        if sys.platform == "win32":
            raise RodokmenError(
                "unsupported_browser_cache",
                "mezipaměť prohlížeče na Windows zatím neumím číst",
                "snímek čti ze snímků obrazovky",
            )
        folders = default_cache_folders()
    if not folders:
        raise RodokmenError(
            "no_browser_cache",
            "nenašel jsem mezipaměť Chromu, Edge ani Brave",
            "snímek čti ze snímků obrazovky",
        )
    if all(_is_unknown_format(folder) for folder in folders):
        raise RodokmenError(
            "unsupported_browser_cache",
            "neznámý formát mezipaměti prohlížeče – umím jen „simple“ (Chrome, Edge, Brave na macOS a Linuxu)",
            "snímek čti ze snímků obrazovky",
        )
    levels = zoomify_levels(width, height)
    level = len(levels) - 1 if full else max(0, len(levels) - 2)
    w, h = levels[level]
    tiles = _read_tiles(folders, path, level, levels)
    columns, rows = -(-w // TILE_SIZE), -(-h // TILE_SIZE)
    grid = [(x, y) for y in range(rows) for x in range(columns)]
    missing = tuple(position for position in grid if position not in tiles)
    if missing:
        return ComposedImage(width=w, height=h, data=None, missing=missing)
    canvas = Image.new("RGB", (w, h), "white")
    for x, y in grid:
        canvas.paste(tiles[x, y], (x * TILE_SIZE, y * TILE_SIZE))
    out = BytesIO()
    canvas.save(out, "JPEG", quality=92, subsampling=0)
    return ComposedImage(width=w, height=h, data=out.getvalue())


def _read_tiles(
    folders: Sequence[Path], path: str, level: int, levels: Sequence[tuple[int, int]]
) -> dict[tuple[int, int], Image.Image]:
    """Readable tiles of one level by (column, row).

    Tiles that do not fit `levels` are an error: with too small dimensions a part would pass for the whole picture."""
    tiles: dict[tuple[int, int], Image.Image] = {}
    for folder in folders:
        for key, body in _cache_entries(folder, f"{path}/TileGroup"):
            m = _TILE.search(key)
            if m is None or not body.startswith(b"\xff\xd8") or not is_complete(body):
                continue
            tile_level, column, row = int(m[1]), int(m[2]), int(m[3])
            if tile_level >= len(levels):
                raise _size_mismatch(levels[-1], f"dlaždice {tile_level}-{column}-{row} patří k většímu snímku")
            if tile_level != level:
                continue
            try:
                with Image.open(BytesIO(body)) as image:
                    tile = image.convert("RGB")
            except (OSError, Image.DecompressionBombError):  # damaged inside: the same as a tile that is not there
                continue
            if not _fits(tile.size, column, row, levels[level]):
                found = f"dlaždice {tile_level}-{column}-{row} má {tile.width}x{tile.height}"
                raise _size_mismatch(levels[-1], found)
            tiles[column, row] = tile
    return tiles


def _fits(tile: tuple[int, int], column: int, row: int, level: tuple[int, int]) -> bool:
    """Does a tile fill its cell of the grid? Only the last column and row may differ by a pixel of level rounding."""
    for size, index, whole in zip(tile, (column, row), level, strict=True):
        rest = whole - index * TILE_SIZE
        tolerance = 1 if rest <= TILE_SIZE else 0
        if rest < 1 or abs(size - min(TILE_SIZE, rest)) > tolerance:
            return False
    return True


def _size_mismatch(size: tuple[int, int], found: str) -> RodokmenError:
    return RodokmenError(
        "size_mismatch",
        f"rozměry nesouhlasí s dlaždicemi v mezipaměti prohlížeče: zadáno {size[0]}x{size[1]}, {found}",
        "zadej Z.imageW x Z.imageH téhož snímku, ze kterého je Z.imagePath",
    )


def _is_unknown_format(folder: Path) -> bool:
    """The "blockfile" format, or entries none of which has the known header. An empty cache is not unknown."""
    if (folder / "data_1").exists():
        return True
    entries = False
    for file in folder.glob("*_0"):
        entries = True
        try:
            with file.open("rb") as f:
                if f.read(len(_ENTRY_MAGIC)) == _ENTRY_MAGIC:
                    return False
        except OSError:  # deleted by the browser meanwhile
            continue
    return entries


def _cache_entries(folder: Path, wanted: str) -> Iterator[tuple[str, bytes]]:
    """(key, response body) of the entries of a "simple" Chromium cache whose key contains `wanted`."""
    for file in sorted(folder.glob("*_0")):
        try:
            with file.open("rb") as f:
                header = f.read(_ENTRY_HEADER)
                if len(header) < _ENTRY_HEADER or not header.startswith(_ENTRY_MAGIC):
                    continue
                key = f.read(int.from_bytes(header[12:16], "little")).decode("utf-8", "replace")
                if wanted not in key:
                    continue
                body = f.read()
        except OSError:  # the browser may delete a file at any time
            continue
        yield key, body.partition(_ENTRY_EOF)[0]


# --- JavaScript snippets for the browser


def snippet(name: str) -> str:
    """The text of a snippet to run in the page of the portal."""
    names = snippet_names()
    if name not in names:
        raise RodokmenError("unknown_snippet", f"úryvek „{name}“ neznám", f"úryvky: {', '.join(names)}")
    return (SNIPPETS / f"{name}.js").read_text(encoding="utf-8")
