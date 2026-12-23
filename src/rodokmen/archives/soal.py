"""SOA Litoměřice: Zoomify scans of the image server (port of soal_zoomify.py).

The books are found in the browser; `volume` of an image request is the address of one scan there (or, for the old
addresses, the path after `…/matriky/`). The frame number of the request means nothing here.
"""

import math
import re
from collections.abc import Mapping
from urllib.parse import quote, unquote, urlsplit

from rodokmen.archives.base import (
    ArchiveContext,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    check_options,
    deliver,
    fetch_tiles,
    not_supported,
    overview_halvings,
)
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen

_HOST = "images.soalitomerice.cz"  # the only one; the same software of ZA Opava is closed to scripts
_LEGACY = f"https://{_HOST}/ximage/matriky/zoomify/cz/archives/CZ-214000010/matriky/"
_PROPERTIES = "/ImageProperties.xml"
_RETRIES = 2  # three attempts, as before; the third failure in a row stops the site in the brake
LINK_NOTE = (
    "Odkaz je adresa snímku na obrázkovém serveru, ne stránka archivu, a číslo snímku se neověřuje: "
    "do citace napiš i signaturu knihy a číslo snímku z prohlížeče."
)
_HINT = "Knihu a adresu snímku najdi v prohlížeči Digitální badatelny (reference/archivy/soal.md)."


class _Pyramid(Frozen):
    """One Zoomify scan: `levels` from the smallest to the full resolution."""

    levels: tuple[tuple[int, int], ...]
    tile_size: int

    def tiles(self, index: int) -> int:
        width, height = self.levels[index]
        return math.ceil(width / self.tile_size) * math.ceil(height / self.tile_size)


class SoalAdapter:
    name = "soal"
    site = "soalitomerice.cz"

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        check_options(options, ())
        not_supported(self, "search", _HINT)

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        not_supported(self, "volume", _HINT)

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        base = _scan_url(req.volume)
        pyramid = _read_pyramid(ctx, base)
        full = len(pyramid.levels) - 1
        reduction = min(req.level, full)
        if req.overview:  # the coarsest level still big enough for it; `level` does not apply
            reduction = overview_halvings(*pyramid.levels[full], full)
        index = full - reduction
        width, height = pyramid.levels[index]
        columns = math.ceil(width / pyramid.tile_size)
        first = sum(pyramid.tiles(lower) for lower in range(index))

        def tile_url(column: int, row: int) -> str:
            group = (first + row * columns + column) // 256
            return f"{base}/TileGroup{group}/{index}-{column}-{row}.jpg"

        scan = fetch_tiles(
            ctx, tile_url, width=width, height=height, tile_size=pyramid.tile_size, retries=_RETRIES, box=req.box
        )
        return deliver(
            ctx,
            self,
            req,
            scan,
            link=base,
            scan_level=reduction,
            full_size=pyramid.levels[full],
            cropped=req.box is not None,
            notes=(LINK_NOTE,),
        )

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        """The address of the scan itself: the portal has no permanent link to a page for people."""
        return _scan_url(id)


def _scan_url(volume: str) -> str:
    """The address of a scan on the archive's image server, from a whole address or an old relative path."""
    text = volume.strip().removesuffix(_PROPERTIES).strip("/")
    address = text if "://" in text else _LEGACY + text
    try:
        parts = urlsplit(address)
    except ValueError:
        raise _bad_address(volume) from None
    segments = unquote(parts.path).split("/")
    if (
        not text
        or not volume.strip().isprintable()
        or "\\" in unquote(address)
        or "?" in address
        or "#" in address
        or parts.scheme != "https"
        or parts.netloc.lower() != _HOST
        or not parts.path.strip("/")
        or "." in segments
        or ".." in segments
    ):
        raise _bad_address(volume)
    return f"https://{_HOST}{quote(parts.path, safe='/%:@!$&()*+,;=~' + chr(39))}"


def _bad_address(volume: str) -> RodokmenError:
    return RodokmenError("usage", f"Adresa musí být https:// na serveru archivu ({_HOST}), ne {volume[:80]!r}", _HINT)


def _read_pyramid(ctx: ArchiveContext, base: str) -> _Pyramid:
    url = base + _PROPERTIES
    # not an image for the brake: a refusal (403) here stops the site
    response = ctx.fetcher.get(url, image=False, retries=_RETRIES)
    if response.status == 404:
        raise RodokmenError(
            "scan_not_found",
            f"Snímek nenalezen (HTTP 404): {url[:160]}\nZkontroluj, že je to celá adresa obrázku z prohlížeče "
            "(cesty se mění, i přípona .JPG). Když ji prohlížeč načte a nástroj ne, archiv nástroj odmítá – "
            "skonči a snímek ulož z prohlížeče (reference/archivy/soal.md).",
        )
    values: dict[str, int] = {}
    for key in ("WIDTH", "HEIGHT", "TILESIZE"):
        if found := re.search(rf'\b{key}="(\d{{1,6}})"', response.text()):
            values[key] = int(found.group(1))
    width, height, tile_size = values.get("WIDTH", 0), values.get("HEIGHT", 0), values.get("TILESIZE", 0)
    if response.status != 200 or width < 1 or height < 1 or not 64 <= tile_size <= 4096:
        raise RodokmenError(
            "archive_error" if response.status != 200 else "unexpected_answer",
            f"Archiv nevrátil popis snímku (HTTP {response.status}): {url[:160]}",
            "Zkontroluj adresu v prohlížeči; možná se změnil web archivu.",
        )
    levels = [(width, height)]
    while width > tile_size or height > tile_size:
        width, height = (width + 1) // 2, (height + 1) // 2
        levels.append((width, height))
    return _Pyramid(levels=tuple(reversed(levels)), tile_size=tile_size)
