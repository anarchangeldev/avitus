"""ARON, the portal of SOA Zámrsk (port of aron_search.py and aron_img.py).

Volumes are described by one JSON answer each, a scan is one request; DeepZoom tiles only when the scan is missing.
"""

import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from typing import NamedTuple, NoReturn
from urllib.parse import quote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from rodokmen.archives.base import (
    PARTIAL_FAILURES,
    ArchiveContext,
    Descriptions,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    VolumeHit,
    check_options,
    deliver,
    fetch_tiles,
    overview_halvings,
)
from rodokmen.errors import RodokmenError
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import DateQuality, SourceKind
from rodokmen.net.cache import is_complete, is_complete_file
from rodokmen.net.http import Response

_SITE = "aron.vychodoceskearchivy.cz"
_WEB = f"https://{_SITE}"
_API = f"{_WEB}/api/aron"
_TILE_DOMAIN = ".vychodoceskearchivy.cz"
_DZI = {"d": "http://schemas.microsoft.com/deepzoom/2009"}
_REGISTERS = "Sbírka matrik Východočeského kraje"
_PAGE = 100
_MAX_HITS = 500
_RETRIES = 2  # ARON sometimes does not answer; every attempt goes through the brake
_SEARCH_TIMEOUT_S = 45  # an answer takes seconds; a silent portal would hold every attempt for 90
_JPEG = b"\xff\xd8\xff"
_FROM_TILES = "Celý sken nejde stáhnout – složeno z dlaždic (pomalejší)."

_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_KIND = re.compile(r"\b(?:matrika|index)\b")
_MORE_KINDS = re.compile(r"(?:NAROZENÝCH|ZEMŘELÝCH|ODDANÝCH)")  # "matrika NAROZENÝCH, ZEMŘELÝCH, …"
_SHELFMARK = re.compile(r"\bsign\.: (.+?)(?:, [\d.-]+)?$")
_YEARS = re.compile(r", ((?:\d{1,2}\.)?\d{4}(?:-(?:\d{1,2}\.)?\d{4})?)$")


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _Item(_Answer):
    id: str
    name: str
    description: str | None = None


class _Page(_Answer):
    count: int
    items: tuple[_Item, ...]


class _File(_Answer):
    id: str = Field(pattern=r"^[A-Za-z0-9-]+$")  # goes into addresses
    order: int
    type: str
    referencedFile: str | None = None


class _DigitalObject(_Answer):
    id: str = Field(pattern=r"^[A-Za-z0-9-]+$")
    files: tuple[_File, ...]  # required: a changed answer must not read as a volume without scans


class _Property(_Answer):
    type: str
    value: JsonValue = None


class _Part(_Answer):
    items: tuple[_Property, ...] = ()


class _Volume(_Item):
    parts: tuple[_Part, ...] = ()
    digitalObjects: tuple[_DigitalObject, ...]

    def property_text(self, kind: str) -> str | None:
        values = (item.value for part in self.parts for item in part.items if item.type == kind)
        return next((value for value in values if isinstance(value, str)), None)

    def files(self, kind: str) -> dict[int, tuple[str, _File]]:
        """Frame number -> (digital object, file) of one file type; the first one when several have the number."""
        found: dict[int, tuple[str, _File]] = {}
        for digital in self.digitalObjects:
            for file in digital.files:
                if file.type == kind:
                    found.setdefault(file.order, (digital.id, file))
        return found

    def linked_file(self, frame: int) -> tuple[str, _File]:
        """The file whose id the address of the frame needs: the viewer of ARON knows a frame by its tiles and opens
        the first one of the volume for the id of a published scan that has them. Of the part `image` downloads."""
        scan, tile = self.files("PUBLISHED").get(frame), self.files("TILE").get(frame)
        if tile is not None and (scan is None or scan[0] == tile[0]):
            return tile
        assert scan is not None  # `frames` counts only these two kinds
        return scan

    def frames(self) -> Counter[int]:
        """Frames that can be downloaded, as a whole scan or as tiles -> how many scans have that number: more than
        one when each of several digital objects is numbered from 1."""
        published, tiles = (
            Counter(file.order for digital in self.digitalObjects for file in digital.files if file.type == kind)
            for kind in ("PUBLISHED", "TILE")
        )
        return published | tiles


class _UnitDate(_Answer):
    start: str = Field(alias="from")
    end: str = Field(alias="to")
    start_estimated: bool = Field(default=False, alias="valueFromEstimated")
    end_estimated: bool = Field(default=False, alias="valueToEstimated")
    format: str


class AronAdapter:
    name = "aron"
    site = _SITE

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        """Volumes whose description contains every comma separated word, ordered by parish / first village; with
        `by=sign` the words are looked for in the name, which holds the shelfmark."""
        check_options(options, ("fond", "max", "by"))
        if options.get("by", "sign") != "sign":
            raise RodokmenError("usage", f"--opt by={options['by']} neznám.", "Podle signatury: --opt by=sign.")
        field = "name" if "by" in options else "description"
        words = [word.strip() for word in query.split(",") if word.strip()]
        if not words:
            raise RodokmenError("usage", "Prázdný dotaz.", "Zadej např. obec, víc slov odděl čárkou.")
        maximum = _maximum(options.get("max"))
        filters: list[JsonValue] = [
            {"field": "type", "operation": "EQ", "value": "ARCH_DESC"},
            {"operation": "FTXF", "field": "name", "value": options.get("fond") or _REGISTERS},
            *({"operation": "FTXF", "field": field, "value": word} for word in words),
        ]
        found = _collect(ctx, filters, maximum)
        items = sorted(found.items, key=lambda item: (_place(item.description), item.name))
        return SearchResult(
            hits=tuple(_hit(item) for item in items),
            total=found.total,
            complete=not found.notes,
            notes=found.notes,
        )

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        return _describe(_load(ctx, id))

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        volume = _load(ctx, req.volume)
        scans, tiles = volume.files("PUBLISHED"), volume.files("TILE")
        _require_frame(volume, req.frame)
        link = _permalink(req.volume, volume.linked_file(req.frame))
        notes: tuple[str, ...] = ()
        if (count := volume.frames()[req.frame]) > 1:
            notes = (f"Snímek {req.frame} je ve svazku {count}× (svazek má víc částí), tohle je ten z první části.",)
            if req.frame in scans and req.frame in tiles and scans[req.frame][0] != tiles[req.frame][0]:
                del tiles[req.frame]  # of another part: a different picture
        if req.frame in scans:
            url = f"{_API}/referencedfiles/{quote(scans[req.frame][1].id, safe='')}"
            with _outages(scans=True):
                response = ctx.fetcher.get(url, image=True, retries=_RETRIES)
            if response.status == 200:
                _require_jpeg(response)
                return deliver(
                    ctx,
                    self,
                    req,
                    response.cache_path or response.body,
                    link=link,
                    from_cache=response.from_cache,
                    notes=notes,
                )
            if response.status != 404 or req.frame not in tiles:
                _http_failure(response.status)
        with _outages(scans=True):
            return self._from_tiles(ctx, req, tiles[req.frame][1].referencedFile, link, notes)

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        """The address needs ids from the description of the volume, so it works only after `volume`."""
        _require_id(id)
        volume = _stored(Descriptions(ctx.root, self.name), id)
        if volume is None:
            raise RodokmenError(
                "volume_unknown",
                f"Odkaz na snímek potřebuje popis svazku {id} a ten není stažený (svazek bez snímků se neukládá).",
                f"Spusť v projektu nejdřív `rodokmen archive volume aron {id}`.",
            )
        _require_frame(volume, frame)
        if (count := volume.frames()[frame]) > 1:
            raise RodokmenError(
                "ambiguous_frame",
                f"Snímek {frame} je ve svazku {count}× (svazek má víc částí), číslo nestačí na odkaz.",
                "Odkaz na snímek z první části vypíše jeho stažení (image); jiný najdi v prohlížeči ARON.",
            )
        return _permalink(id, volume.linked_file(frame))

    def _from_tiles(
        self, ctx: ArchiveContext, req: ImageRequest, dzi: str | None, link: str | None, notes: tuple[str, ...]
    ) -> ImageResult:
        address = _tile_address(dzi)
        response = ctx.fetcher.get(address, image=False, retries=_RETRIES)
        if response.status != 200:
            _http_failure(response.status)
        width, height, tile_size, overlap = _pyramid(response.body)
        deepest = math.ceil(math.log2(max(width, height)))
        halvings = overview_halvings(width, height, deepest) if req.overview else min(req.level, deepest)
        scale = 2**halvings
        base = f"{address.removesuffix('.dzi')}_files/{deepest - halvings}"
        picture = fetch_tiles(
            ctx,
            lambda column, row: f"{base}/{column}_{row}.jpg",
            width=math.ceil(width / scale),
            height=math.ceil(height / scale),
            tile_size=tile_size,
            overlap=overlap,
            retries=_RETRIES,
            box=req.box,
        )
        return deliver(
            ctx,
            self,
            req,
            picture,
            link=link,
            scan_level=halvings,
            full_size=(width, height),
            cropped=req.box is not None,
            notes=(_FROM_TILES, *notes),
        )


@contextmanager
def _outages(*, scans: bool = False) -> Generator[None]:
    """A bad certificate or a dead server on the archive's side, told the way aron_img.py told it."""
    try:
        yield
    except RodokmenError as error:
        if error.code == "certificate":
            if scans:
                raise _broken_server(error.message) from error
            raise RodokmenError(
                "certificate",
                f"ARON má neplatný certifikát – chyba na straně archivu ({error.message}). Zkus to později. "
                "Kontrolu certifikátu nevypínej.",
            ) from error
        if error.code == "network":
            raise RodokmenError("network", f"ARON neodpovídá ({error.message}) – zkus to později.") from error
        raise


def _broken_server(reason: str, code: str = "certificate") -> RodokmenError:
    return RodokmenError(
        code,
        "ARON: obrázkový server má neplatný certifikát nebo místo snímku vrací jinou stránku – chyba na straně "
        f"archivu ({reason}). Zkus to později; `rodokmen archive volume` a `rodokmen archive link` fungují dál, "
        "svazky jde plánovat. Kontrolu certifikátu nevypínej.",
    )


def _http_failure(status: int) -> NoReturn:
    raise RodokmenError("archive_error", f"ARON vrátil chybu HTTP {status} – chyba na straně archivu, zkus to později.")


def _unexpected(what: str) -> RodokmenError:
    return RodokmenError(
        "unexpected_answer",
        f"ARON vrátil nečekanou odpověď ({what}).",
        "Zkus to později; když potíž trvá, portál se nejspíš změnil.",
    )


def _maximum(text: str | None) -> int:
    if text is None:
        return _MAX_HITS
    if not text.isdecimal() or int(text) < 1:
        raise RodokmenError("usage", f"--opt max={text} není kladné celé číslo.", f"Výchozí je {_MAX_HITS}.")
    return int(text)


def _search_page(ctx: ArchiveContext, filters: list[JsonValue], offset: int) -> _Page:
    body: JsonValue = {"filters": filters, "sort": [], "offset": offset, "size": _PAGE, "aggregations": []}
    with _outages():
        response = ctx.fetcher.post_json(
            f"{_API}/apu/listview?listType=SEARCH", body, retries=_RETRIES, timeout_s=_SEARCH_TIMEOUT_S
        )
    if response.status != 200:
        _http_failure(response.status)
    try:
        return _Page.model_validate_json(response.body)
    except ValidationError as error:
        raise _unexpected("výsledky hledání") from error


class _Found(NamedTuple):
    items: list[_Item]  # unique, in the order of the portal
    total: int
    notes: tuple[str, ...]  # why the list is not complete


def _collect(ctx: ArchiveContext, filters: list[JsonValue], maximum: int) -> _Found:
    """All pages up to `maximum` hits. What is missing is said in notes, never left out silently."""
    items: dict[str, _Item] = {}
    received, total = 0, 0
    while True:
        try:
            page = _search_page(ctx, filters, received)
        except RodokmenError as error:
            if not items or error.code not in PARTIAL_FAILURES:
                raise
            note = (
                f"Další stránku hledání se nepodařilo stáhnout, vypsáno jen {len(items)} z {total} svazků. "
                f"{error.message}"
            )
            return _Found(list(items.values()), total, (note,))
        total = max(total, page.count)
        received += len(page.items)
        for item in page.items:
            items.setdefault(item.id, item)
        if not page.items or received >= min(total, maximum):
            break
    found = len(items)
    if found < min(total, maximum):
        if not found:
            raise _unexpected(f"ohlásil {total} svazků a neposlal žádný")
        note = f"ARON ohlásil {total} svazků, ale poslal jen {found}. Zkus hledání zopakovat nebo zúžit."
    elif found < total:
        note = f"Vypsáno {found} z {total} svazků, chybí {total - found} – přidej `--opt max={total}`."
    else:
        return _Found(list(items.values()), total, ())
    return _Found(list(items.values()), total, (note,))


def _require_id(id: str) -> None:
    if not _UUID.fullmatch(id):
        raise RodokmenError(
            "usage",
            f"„{id}“ není id svazku v ARONu.",
            "Zadej celé id z `rodokmen archive search aron OBEC`.",
        )


def _stored(store: Descriptions, id: str) -> _Volume | None:
    data = store.read(f"{id}.json")
    if data is None:
        return None
    try:
        volume = _Volume.model_validate_json(data)
    except ValidationError:
        return None
    return volume if volume.frames() else None  # the archive may have added the scans since


def _load(ctx: ArchiveContext, id: str) -> _Volume:
    """The description of a volume, downloaded once per project (one without scans always anew)."""
    _require_id(id)
    store = Descriptions(ctx.root, AronAdapter.name)
    stored = _stored(store, id)
    if stored is not None:
        return stored
    with _outages():
        response = ctx.fetcher.get(f"{_API}/apu/{id}", retries=_RETRIES)
    if response.status == 404:
        raise RodokmenError(
            "not_found",
            f"Svazek {id} v ARONu není (HTTP 404) – zkontroluj apu_id (celé id z `rodokmen archive search aron`); "
            "některé svazky z hledání ARON samotný nezveřejňuje, zkus jiný svazek fary.",
        )
    if response.status != 200:
        _http_failure(response.status)
    try:
        volume = _Volume.model_validate_json(response.body)
    except ValidationError as error:
        raise _unexpected("popis svazku") from error
    if volume.frames():
        store.write(f"{id}.json", response.body)
    return volume


def _place(description: str | None) -> str:
    """Sort key: the description without the leading kind of book, i.e. from the parish / first village."""
    return re.sub(r"^\(?(farnost|soudní okres) ", "", ", ".join(_split_description(description)[1]))


def _split_description(description: str | None) -> tuple[list[str], list[str]]:
    """Comma separated parts: the kind of book in front, and the rest."""
    parts = (description or "").split(", ")
    count = 0
    while count < len(parts) and (_KIND.search(parts[count]) or (count and _MORE_KINDS.fullmatch(parts[count]))):
        count += 1
    return parts[:count], parts[count:]


def _hit(item: _Item) -> VolumeHit:
    first, _, rest = (item.description or "").strip().partition("\n")
    kinds, places = _split_description(first)
    shelfmark, years = _SHELFMARK.search(item.name), _YEARS.search(item.name)
    return VolumeHit(
        id=item.id,
        title=item.name,
        shelfmark=shelfmark.group(1) if shelfmark else None,
        years=years.group(1) if years else None,
        kinds=", ".join(kinds) or None,
        # without a known kind in front there is no telling whether the text is a list of places
        places=(", ".join(places).strip() or None) if kinds else None,
        # a description of an unknown shape is kept whole, or it would be lost
        note=" ".join((rest if kinds else f"{first}\n{rest}").split()) or None,
    )


def _describe(volume: _Volume) -> VolumeDescription:
    hit = _hit(volume)
    counts = volume.frames()
    frames = counts.total()
    fields = hit.model_dump()
    fields["shelfmark"] = volume.property_text("OTHERID~SIG") or hit.shelfmark
    fields["frames"] = frames
    if not frames:
        fields["note"] = " ".join(filter(None, (_no_scans(volume), hit.note)))
    if repeated := frames - len(counts):
        warning = (
            f"Snímků je {frames}, ale svazek má víc částí číslovaných od 1: {repeated} z nich má stejné číslo jako jiný"
        )
        fields["note"] = " ".join(filter(None, (f"{warning}.", hit.note)))
    archive, colon, _ = volume.name.partition(": ")
    return VolumeDescription(
        **fields,
        archive=archive if colon and not archive.endswith("sign.") else None,
        url=f"{_WEB}/apu/{quote(volume.id, safe='')}",
        source_kind=_source_kind(volume, hit.kinds),
        covers=_covers(volume.property_text("UNIT~DATE")),
    )


def _source_kind(volume: _Volume, kinds: str | None) -> SourceKind:
    if "sčít" in f"{volume.name} {volume.description}".lower():
        return SourceKind.CENSUS
    if kinds is None:
        return SourceKind.DOCUMENT
    if "druhopis" in (volume.description or "").lower():
        return SourceKind.PARISH_REGISTER_DUPLICATE
    return SourceKind.PARISH_REGISTER if "matrika" in kinds else SourceKind.INDEX


def _covers(text: str | None) -> Period | None:
    """UNIT~DATE is JSON in a string; its "format" says how precise each end is, e.g. "YM-Y"."""
    if text is None:
        return None
    try:
        unit = _UnitDate.model_validate_json(text)
        first, _, last = unit.format.partition("-")
        return Period(
            start=_date(unit.start, first, unit.start_estimated), end=_date(unit.end, last, unit.end_estimated)
        )
    except ValueError:  # ValidationError is one too
        return None


def _date(stamp: str, precision: str, estimated: bool) -> GenDate:
    year, month, day = (int(part) for part in stamp[:10].split("-"))
    match precision:
        case "Y":
            date, original = PartialDate(year=year), f"{year}"
        case "YM":
            date, original = PartialDate(year=year, month=month), f"{month}.{year}"
        case "YMD":
            date, original = PartialDate(year=year, month=month, day=day), f"{day}.{month}.{year}"
        case _:
            raise ValueError(f"unknown precision {precision!r}")
    return GenDate(original=original, start=date, quality=DateQuality.ESTIMATED if estimated else DateQuality.STATED)


def _no_scans(volume: _Volume) -> str:
    return (
        f"Svazek „{volume.name}“ nemá v ARONu zveřejněné snímky (scans: 0) – zkus jiný svazek fary "
        "(bývá i samostatný rejstřík nebo druhopis), nebo ho najdi v prohlížeči ARON."
    )


def _require_frame(volume: _Volume, frame: int) -> None:
    frames = volume.frames()
    if not frames:
        raise RodokmenError("no_scans", _no_scans(volume))
    if frame not in frames:
        raise RodokmenError(
            "frame_out_of_range",
            f"Snímek {frame} ve svazku není – svazek má snímky {min(frames)}–{max(frames)} "
            f"(rodokmen archive volume aron {volume.id}).",
        )


def _permalink(volume: str, scan: tuple[str, _File]) -> str:
    digital, file = scan
    return f"{_WEB}/apu/{volume}/dao/{digital}/file/{file.id}"


def _require_jpeg(response: Response) -> None:
    if response.cache_path is not None:
        with response.cache_path.open("rb") as file:
            head = file.read(len(_JPEG))
        whole = is_complete_file(response.cache_path)
    else:
        head, whole = response.body[: len(_JPEG)], is_complete(response.body)
    if head != _JPEG or not whole:
        raise _broken_server("místo snímku přišlo něco jiného než celý JPEG", "unexpected_answer")


def _tile_address(address: str | None) -> str:
    """The address of the DZI description, only on the archive's own domain."""
    parts = urlsplit(address or "")
    own = parts.scheme == "https" and parts.netloc == parts.hostname and parts.netloc.endswith(_TILE_DOMAIN)
    if address is None or not own or not parts.path.endswith(".dzi") or parts.query or parts.fragment:
        raise _unexpected("adresa dlaždic")
    return address


def _pyramid(body: bytes) -> tuple[int, int, int, int]:
    """Width, height, tile size and overlap from the DZI XML; anything else is the server showing another page."""
    try:
        root = ET.fromstring(body)
        size = root.find("d:Size", _DZI)
        if size is None:
            raise ValueError("no Size")
        width, height = int(size.attrib["Width"]), int(size.attrib["Height"])
        tile_size, overlap = int(root.attrib["TileSize"]), int(root.attrib["Overlap"])
        if min(width, height, tile_size) < 1 or overlap < 0:
            raise ValueError("bad sizes")
    except (ET.ParseError, ValueError, KeyError) as error:
        raise _broken_server(type(error).__name__, "unexpected_answer") from error
    return width, height, tile_size, overlap
