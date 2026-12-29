"""Porta fontium (SOA Plzeň): registers, the books of offices (land books, urbaria), chronicles and censuses.

The portal has no API, its pages are read as the old tool did. The page of a book gives its description and all its
scans, so it is kept after the first download; lists of books are always asked anew.
"""

import html
import re
import unicodedata
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import NamedTuple
from urllib.parse import quote, unquote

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
)
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import SourceKind
from rodokmen.net.cache import image_suffix
from rodokmen.net.http import Response

BASE = "https://www.portafontium.eu"
ARCHIVE = "soap-pn"  # registers of this archive go by the book alone, e.g. dolni-bela-17
ARCHIVE_NAME = "SOA Plzeň"
RETRIES = 2
PAGE_SIZE = 40
MAX_PAGES = 51
# failures after which the books found so far are still worth giving; never "certificate"
_LATER_FAILURES = (*PARTIAL_FAILURES, "too_many_results")

_LAND_BOOKS = re.compile(r"pozemkov|gruntovn|urbář", re.I)
# "1784-1820 * oo + i", also "(* N, oo O, + Z)" or "*oo+": * births, oo marriages, + deaths, i = index
_KINDS = r"(?=.*(?:[*+i]|oo))[\s,;()*+oiNOZ]+"
_YEARS = r"[^*+()a-zA-Z]*\d{4}[^*+()a-zA-Z]*"
_YEARS_AND_KINDS = re.compile(rf"(?P<years>{_YEARS})(?P<kinds>{_KINDS})")
_KINDS_AND_YEARS = re.compile(rf"(?P<kinds>{_KINDS})(?P<years>{_YEARS})")
# the same signs in the description of one book; an index has the sign "i" at the sign of its kind: "*i", "ooi", "iN"
_BOOK_SIGNS = re.compile(r"(?:\*|\+|oo|[NOZ])+|matri[kc]\w*|(?:naroz|pokřt|oddan|zemřel)\w*", re.I)
_INDEX_SIGNS = re.compile(r"(?:\*|\+|oo|[NOZ])i|i(?:\*|\+|oo|[NOZ])?|index\w*|rejstřík\w*", re.I)
_INDEX_WORD = re.compile(r"index\w*|rejstřík\w*", re.I)
_OF_EVENTS = re.compile(r"(?:naroz|pokřt|oddan|zemřel)\w*|a", re.I)
_DUPLICATE = re.compile(r"druhopis|duplik", re.I)
# next to the books of a parish the portal lists those still kept at registry offices: nothing there to open
_NOT_DIGITIZED = re.compile(r"<table\b[^>]*>(?:(?!</table>).)*?<th\b[^>]*>\s*Uložení\s*</th>.*?</table>", re.S | re.I)
# church or office of the registers: the part of the address and, where every parish ends with it, its ending
_CATEGORIES = {
    "rimskokatolicka": ("cirkev-rimskokatolicka", ""),
    "ceskoslovenska": ("cirkev-ceskoslovenska", "-ceskoslovenska"),
    "ceskobratrska-evangelicka": ("cirkev-ceskobratrska-evangelicka", ""),
    "evangelicka": ("cirkev-evangelicka", ""),
    "jednota-bratrska": ("cirkev-jednota-bratrska", ""),
    "pravoslavna": ("cirkev-pravoslavna", ""),
    "reckokatolicka": ("cirkev-reckokatolicka", ""),
    "okresni-urad": ("okresni-urad", "-okresni-urad"),
}
_OPTIONS_OF = {"place": (), "parish": ("category",), "chronicle": ("archive",), "census": ("district",)}
_SECTIONS = {"register": 2, "amtsbuch": 3, "chronicle": 2, "census": 4}  # how many parts an address has after it
_DISTRICT = re.compile(r"(?:.*/)?(?:census/)?([a-z][a-z-]*/\d{4}/(?:okres|mesto)-[a-z0-9-]+)")
_LONGEST_PARSED = 200  # the patterns above are slow on long texts
_YEARS_CELL = re.compile(r"(?=.*\d{4})(?!.*[^\W\d_]{3})")  # years and signs, no words


class _Address(NamedTuple):
    id: str
    url: str
    section: str  # a key of _SECTIONS

    @property
    def office(self) -> bool:
        return self.section == "amtsbuch"

    @property
    def register(self) -> bool:
        return self.section == "register"


class _Scan(NamedTuple):
    path: str
    link: str | None  # address on the portal; None = the page has none for this scan


class PortaFontiumAdapter:
    name = "portafontium"
    site = "portafontium.eu"

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        """`by=place` (default): books with the village in their description, `by=parish`: books of one parish (of
        another church or of an office with `category`), `by=chronicle`: chronicles of a village in the `archive`,
        `by=census`: districts and years, with a `district` its villages."""
        by = options.get("by", "place")
        if by not in _OPTIONS_OF:
            raise RodokmenError(
                "usage", f"Neznámé hledání by={by}.", f"Povolené hodnoty: {', '.join(sorted(_OPTIONS_OF))}."
            )
        check_options(options, ("by", *_OPTIONS_OF[by]))
        match by:
            case "parish":
                return _by_parish(ctx, query.strip(), options.get("category", "rimskokatolicka"))
            case "chronicle":
                return _chronicles(ctx, query.strip(), options.get("archive", ""))
            case "census" if "district" in options:
                return _census_villages(ctx, query.strip(), options["district"])
            case "census":
                return _census_districts(ctx, query.strip())
            case _:
                return _by_place(ctx, query.strip())

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        address = _address(id)
        return _describe(address, self._page(ctx, address))

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        address = _address(req.volume)
        path, link = _scan(address, self._page(ctx, address), req.frame)
        # Always the whole scan: the shared cache keeps it, so crops and reductions of it ask the archive no more.
        url = f"{BASE}/fcgi-bin/iipsrv.fcgi?IIIF={quote(path)}/full/full/0/default.jpg"
        response = _get(ctx, url, image=True)
        if response.cache_path is None and image_suffix(response.body) != ".jpg":
            raise RodokmenError("unexpected_answer", "Porta fontium nevrátil obrázek JPEG (zkus to později)")
        return deliver(
            ctx,
            self,
            evolve(req, volume=address.id),
            response.cache_path or response.body,
            link=link,
            from_cache=response.from_cache,
        )

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        """The address holds a number of the portal, so it is known only from the stored page of the book."""
        address = _address(id)
        page = self._stored(ctx, address)
        if page is None:
            raise RodokmenError(
                "description_missing",
                f"{address.id}: odkaz na snímek je jen na stránce knihy a ta ještě není uložená.",
                f"Spusť v projektu rodokmen archive volume {self.name} {address.id} a pak odkaz znovu.",
            )
        return _scan(address, page, frame)[1]

    def _stored(self, ctx: ArchiveContext, address: _Address) -> str | None:
        page = Descriptions(ctx.root, self.name).read_text(f"{address.id}.html")
        return page if page and _scans(page) else None

    def _page(self, ctx: ArchiveContext, address: _Address) -> str:
        stored = self._stored(ctx, address)
        if stored is not None:
            return stored
        page = _book_page(ctx, address)
        if page and not _is_whole(page):  # the number of scans would be wrong
            raise RodokmenError(
                "unexpected_answer", f"Porta fontium poslala jen část stránky knihy: {address.url}", "Zkus to později."
            )
        scans = _scans(page)
        if not scans and not _fields(page):
            raise RodokmenError(
                "unexpected_answer",
                f"Porta fontium nevrátila stránku knihy: {address.url}",
                "Zkontroluj adresu v prohlížeči; je-li tam kniha, portál asi změnil stránky.",
            )
        if scans:  # a book without them may get them later
            Descriptions(ctx.root, self.name).write(f"{address.id}.html", page)
        return page


# --- requests --------------------------------------------------------------------------------------------------------


def _get(ctx: ArchiveContext, url: str, *, image: bool | None = None, code_404: str = "unexpected_answer") -> Response:
    try:
        response = ctx.fetcher.get(url, image=image, retries=RETRIES)
    except RodokmenError as err:
        if err.code != "network":
            raise
        raise RodokmenError("network", f"Porta fontium neodpovídá ({err.message}): {url}", err.hint) from err
    status = response.status
    if status == 200:
        return response
    if status == 404:
        raise RodokmenError(code_404, f"Porta fontium: stránka nenalezena (404): {url}")
    if 400 <= status < 500:
        raise RodokmenError("archive_error", f"Porta fontium odmítl požadavek ({status}): {url}")
    raise RodokmenError("archive_error", f"Porta fontium neodpovídá (HTTP {status}): {url}", "Zkus to později.")


def _book_page(ctx: ArchiveContext, address: _Address) -> str:
    if address.section != "census":
        return _get(ctx, address.url).text()
    try:
        return _get(ctx, address.url, code_404="not_found").text()
    except RodokmenError as err:
        if err.code != "not_found":
            raise
        raise RodokmenError(
            "not_found",
            f"Porta fontium: dům {address.id} ve sčítání není.",
            "Číslo domu se píše na tři místa (cp008). Zkontroluj tvar obce v adrese; dům mohl mít jiné číslo.",
        ) from err


def _is_whole(page: str) -> bool:
    return "</html>" in page.lower()


def _address(volume: str) -> _Address:
    """The book from its id or its whole address. Only the part after /register/ or /amtsbuch/ is used, so the
    request never goes to another host or path."""
    text = re.split(r"[?#]", volume.strip(), maxsplit=1)[0].strip("/")
    marker = re.search(rf"(?:^|/)({'|'.join(_SECTIONS)})/(.*)", text, re.S)
    parts = [unquote(part) for part in (marker[2] if marker else text).split("/")]
    expected = (_SECTIONS[marker[1]],) if marker else (1, 2, 3)
    if len(parts) not in expected or not all(_is_name(part) for part in parts):
        raise RodokmenError(
            "usage",
            f"„{volume}“ není kniha na Porta fontium.",
            "Matrika = část adresy (dolni-bela-17), úřední kniha = archiv/fond/kniha (soap-kt/am-kolinec/k05), "
            "kronika = chronicle/archiv/kniha, dům ve sčítání = census/archiv/rok/obec/cp008, "
            "nebo celá adresa z portálu.",
        )
    section = marker[1] if marker else "amtsbuch" if len(parts) == 3 else "register"
    if len(parts) == 1:
        parts = [ARCHIVE, *parts]
    path = "/".join(quote(part, safe="") for part in parts)
    if section in ("chronicle", "census"):
        id = "/".join((section, *parts))
    else:
        id = parts[1] if parts[0] == ARCHIVE and section == "register" else "/".join(parts)
    return _Address(id, f"{BASE}/{section}/{path}", section)


def _is_name(part: str) -> bool:
    return part not in ("", ".", "..") and part.isprintable() and not set(part) & set("/\\")


# --- lists of books --------------------------------------------------------------------------------------------------


class _Row(NamedTuple):
    id: str
    cells: list[str]  # as on the page, also empty


class _Listing(NamedTuple):
    rows: list[_Row]
    missing: str | None  # what is missing in the list; None = it is whole


def _by_parish(ctx: ArchiveContext, query: str, category: str) -> SearchResult:
    if category not in _CATEGORIES:
        raise RodokmenError(
            "usage", f"Neznámá kategorie {category}.", f"Povolené hodnoty: {', '.join(sorted(_CATEGORIES))}."
        )
    folder, ending = _CATEGORIES[category]
    # „Mýto“ → „myto“, „Dolní Bělá“ → „dolni-bela“: the address of a parish has no diacritics
    name = re.split(r"[?#]", query, maxsplit=1)[0].strip("/ ").split("/")[-1]
    slug = _slug(name)
    if slug is None:
        raise RodokmenError("usage", f"„{query}“ není název fary.", "Zadej název nebo část adresy, např. dolni-bela.")
    slug = slug if slug.endswith(ending) else slug + ending
    parishes = f"/contents/register/{ARCHIVE}/{folder}"
    known = True
    pager = re.compile(rf'(?:/{re.escape(slug)}|")\?(?:[^"]*?[&;])?page=(\d+)\b')
    try:
        listing = _list(ctx, f"{BASE}{parishes}/{slug}", "?", pager, mark=parishes, code_404="not_found")
        found = f"Fara „{query}“ nemá na portálu žádné knihy"
    except RodokmenError as err:
        if err.code != "not_found":
            raise
        listing, known = _Listing([], None), False
        found = f"Portál faru „{query}“ nezná, nebo změnil adresu hledání (HTTP 404)"
    if not listing.rows:
        return _nothing(
            f"{found} – zkontroluj část adresy (např. dolni-bela).",
            "Stejnojmenné fary mají příponu okresu (plana-ps, radnice-ro): správnou adresu ukáže "
            f'rodokmen archive search portafontium "{name}" --opt by=place.',
            complete=known,
        )
    return _result([_hit(row.id, row.cells, 300) for row in listing.rows], listing.missing)


def _slug(name: str) -> str | None:
    """A name as the portal writes it in addresses: „Dolany - Habrová“ → „dolany-habrova“."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[\s-]+", "-", plain).strip("-")
    return slug if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", slug) else None


def _chronicles(ctx: ArchiveContext, query: str, archive: str) -> SearchResult:
    slug = _slug(query)
    if slug is None or not re.fullmatch(r"[a-z]+(?:-[a-z]+)*", archive):
        raise RodokmenError(
            "usage",
            "Ke kronikám patří název obce a archiv okresu.",
            "Např. --opt by=chronicle --opt archive=soap-ro (Rokycany), soap-ps (Plzeň-sever), soap-kt (Klatovy); "
            f"přehled archivů je na {BASE}/contents/chronicle.",
        )
    villages = f"/contents/chronicle/{archive}"
    url = f"{BASE}{villages}/{slug}"
    try:
        listing = _list(
            ctx,
            url,
            "?",
            re.compile(r"\?(?:[^\"]*?[&;])?page=(\d+)\b"),
            mark=villages,
            code_404="not_found",
            section="chronicle",
        )
    except RodokmenError as err:
        if err.code != "not_found":
            raise
        listing = None
    if listing is None or not listing.rows:
        return _nothing(
            f"Kroniky obce „{query}“ v archivu {archive} portál nemá, nebo je jejich adresa jiná.",
            "Zkus jiný okres nebo obec, ke které ves patřila; mladší kroniky bývají jen v badatelně.",
            complete=listing is not None,
        )
    return _result([_hit(row.id, row.cells, 300) for row in listing.rows], listing.missing)


def _census_districts(ctx: ArchiveContext, query: str) -> SearchResult:
    """The table of districts and years; an empty query gives all of them."""
    address = f"{BASE}/contents/census"
    page = _get(ctx, address).text()
    found = [
        VolumeHit(id=f"census/{path}", title=name, years=path.split("/")[1])
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.S | re.I)
        for name in [_plain(row.split("</td>", 1)[0])]
        for path in re.findall(r'href="/census/([^/"]+/\d{4}/[^/"?#]+)"', row)
    ]
    if not found or not _is_whole(page):
        raise _no_list(address)
    hits = [hit for hit in found if _folded(query) in _folded(hit.title)]
    if not hits:
        return _nothing(
            f"Soudní okres „{query}“ v přehledu sčítání není.", "Zkus jiný okres; prázdný dotaz vypíše vše."
        )
    return _result(hits, None, "Obce okresu vypíše --opt by=census --opt district=ARCHIV/ROK/OKRES (id bez census/).")


def _census_villages(ctx: ArchiveContext, query: str, district: str) -> SearchResult:
    match = _DISTRICT.fullmatch(district.strip().rstrip("/"))
    if match is None:
        raise RodokmenError(
            "usage",
            f"„{district}“ není okres sčítání.",
            "Např. district=amp/1880/okres-plzen; okresy vypíše by=census.",
        )
    address = f"{BASE}/census/{match[1]}"
    page = _get(ctx, address).text()
    archive, year, _ = match[1].split("/")
    hits: dict[str, VolumeHit] = {}
    # the page lists every village twice, in Czech and in German, with both names in the title
    for title, houses in re.findall(r'<a href="/iipimage/\d+[^"]*" title="([^"]+)">[^<]*</a>\s*\((\d+[^,)<]*)', page):
        name = html.unescape(title)
        slug = _slug(re.sub(r"\s*\([^()]*\)\s*$", "", name))
        if slug is not None:
            id = f"census/{archive}/{year}/{slug}"
            hits.setdefault(id, VolumeHit(id=id, title=name, years=year, note=houses.strip()))
    if not hits or not _is_whole(page):
        raise _no_list(address)
    found = [hit for hit in hits.values() if _folded(query) in _folded(hit.title)]
    if not found:
        return _nothing(f"Obec „{query}“ v okrese {match[1]} není.", "Zkus část názvu nebo sousední soudní okres.")
    return _result(
        found,
        None,
        "Kniha je jeden dům: k id přidej číslo popisné na tři místa (…/cp008). Adresa obce je odvozená z názvu.",
    )


def _folded(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().split())


def _by_place(ctx: ArchiveContext, query: str) -> SearchResult:
    if not query:
        raise RodokmenError("usage", "Chybí název obce.")
    field = "search_api_views_fulltext_1"
    url = f"{BASE}/searching/register?{field}={quote(query, safe='')}"
    listing = _list(ctx, url, "&", re.compile(r"[?&](?:amp;)?page=(\d+)\b"), mark=f'name="{field}"')
    if not listing.rows:
        return _nothing(
            f"Obec „{query}“ v popisu knih nenalezena.",
            "Zkus jiný tvar názvu (Stajanovice × Stojanovice, německý název) nebo sousední obec.",
        )
    return _result(
        _grouped([_hit(row.id, row.cells[1:], 160) for row in listing.rows]),  # the first column is the archive
        listing.missing,
        "Pozor: portál hledá i historické a podobné názvy – podle sloupce obcí vyřaď stejnojmenné obce jiných far. "
        "Obec mohla v různých letech patřit k různým farám (viz roky); knihy okresních úřadů jsou civilní matriky.",
    )


def _nothing(found: str, advice: str, *, complete: bool = True) -> SearchResult:
    """The portal answered and has nothing: a valid negative search, unless the address itself is in doubt."""
    return SearchResult(hits=(), total=0, complete=complete, notes=(f"{found} {advice}",))


def _result(hits: list[VolumeHit], missing: str | None, *notes: str) -> SearchResult:
    return SearchResult(
        hits=tuple(hits), complete=missing is None, notes=(*((missing,) if missing is not None else ()), *notes)
    )


def _list(
    ctx: ArchiveContext,
    url: str,
    separator: str,
    pager: re.Pattern[str],
    *,
    mark: str,
    code_404: str = "unexpected_answer",
    section: str = "register",
) -> _Listing:
    """The books on all pages of a list; no rows = the list is really empty. `mark` is a text by which a list without
    books is told from another page, `code_404` the error when the list itself does not exist."""
    found: list[_Row] = []
    known: set[str] = set()
    announced = 0  # the highest page any page so far links
    number = 0
    while True:
        address = f"{url}{separator}page={number}" if number else url
        try:
            page = _get(ctx, address, code_404="unexpected_answer" if number else code_404).text()
            rows = _books(page, address, None if number else mark, section)
            linked = _linked_pages(page, pager)
            announced = max(announced, *linked, 0)
            if not rows and announced:
                raise _no_list(address)
        except RodokmenError as err:
            if not found or err.code not in _LATER_FAILURES:
                raise
            return _Listing(found, f"Seznam není úplný: chybí stránka {number + 1} a další ({err.message})")
        new = [row for row in rows if row.id not in known]
        if rows and not new:
            return _Listing(
                found, f"Seznam není úplný: stránka {number + 1} jen opakuje předchozí knihy. Zkontroluj ji: {address}"
            )
        found += new
        known.update(row.id for row in new)
        if not linked and len(rows) >= PAGE_SIZE:
            return _Listing(
                found,
                f"Seznam možná není úplný: stránka má {len(rows)} knih a žádný odkaz na další. "
                f"Zkontroluj ji v prohlížeči: {address}",
            )
        number += 1
        if number not in linked:
            if announced < number:
                return _Listing(found, None)
            return _Listing(
                found,
                f"Seznam není úplný: chybí stránka {number + 1} a další (portál jich ohlásil {announced + 1}, "
                f"ale odkaz na ni chybí). Zkontroluj ji v prohlížeči: {address}",
            )


def _books(page: str, address: str, mark: str | None, section: str) -> list[_Row]:
    """Books of one page; none only when the page holds `mark`."""
    rows: list[_Row] = []
    unread = False
    lists = _NOT_DIGITIZED.sub("", page)
    table_rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", lists, re.S | re.I)
    for content in table_rows:
        cells = [_plain(cell[1]) for cell in re.finditer(r"<td\b[^>]*>(.*?)</td>", content, re.S | re.I)]
        link = re.search(rf'href="/{section}/([^/"]+)/([^"?#]+)"', content, re.I)
        if link is not None:
            archive, book = unquote(link[1]), unquote(link[2])
            id = book if archive == ARCHIVE else f"{archive}/{book}"
            rows.append(_Row(id if section == "register" else f"{section}/{archive}/{book}", cells))
        elif cells:
            unread = True
    unclosed = len(re.findall(r"<tr\b", lists, re.I)) > len(table_rows)  # it would swallow the next row
    broken = unread or unclosed or not _is_whole(page)
    if not rows and (broken or mark is None or mark not in page or f'href="/{section}/' in page.lower()):
        raise _no_list(address)
    if broken:
        reason = "neuzavřený řádek" if unclosed else "řádek bez odkazu na knihu" if unread else "stránka není celá"
        raise RodokmenError(
            "unexpected_answer",
            f"Porta fontium: seznam knih nejde spolehlivě přečíst ({reason}): {address}",
            "Zkontroluj adresu v prohlížeči; portál asi změnil stránky.",
        )
    return rows


def _no_list(address: str) -> RodokmenError:
    return RodokmenError(
        "unexpected_answer",
        f"Porta fontium: na stránce není seznam knih – prázdný výsledek nejde odlišit od změněné stránky: {address}",
        "Neber to jako negativní hledání; otevři adresu v prohlížeči.",
    )


def _linked_pages(page: str, pager: re.Pattern[str]) -> set[int]:
    linked = {int(match[1]) for match in pager.finditer(page)}
    last = max(linked, default=0)
    if last >= MAX_PAGES:
        raise RodokmenError(
            "too_many_results",
            f"Porta fontium našla příliš mnoho knih (stránek seznamu: {last + 1}).",
            "Zpřesni název obce, nebo hledej podle fary (--opt by=parish).",
        )
    return linked


def _hit(id: str, cells: list[str], limit: int) -> VolumeHit:
    """Cells: title | villages | years and kinds | description, some may be empty or missing, so the years are found
    by look."""
    title, *rest = [cell for cell in cells if cell and cell != ">"] or [id]
    at = next((index for index, cell in enumerate(rest) if _YEARS_CELL.match(cell)), 1)
    years, kinds = _years_and_kinds(rest[at]) if at < len(rest) else (None, None)
    return VolumeHit(
        id=id,
        title=title,
        places=_shortened("; ".join(rest[:at]), limit) or None,
        years=years,
        kinds=kinds,
        note=_shortened("; ".join(rest[at + 1 :]), limit) or None,
    )


def _years_and_kinds(cell: str) -> tuple[str, str | None]:
    """Kinds that have years of their own ("* 1784-1820, oo 1790-1811") stay together with them."""
    if len(cell) > _LONGEST_PARSED:
        return cell, None
    match = _YEARS_AND_KINDS.fullmatch(cell) or _KINDS_AND_YEARS.fullmatch(cell)
    return (match["years"].strip(" ,;"), match["kinds"].strip(" ,;()")) if match else (cell, None)


def _grouped(hits: list[VolumeHit]) -> list[VolumeHit]:
    """Books of one parish (or office) together, parishes and books by their first year: a village that moved to
    another parish is easy to see."""
    groups: dict[tuple[str, str], list[VolumeHit]] = {}
    for hit in sorted(hits, key=_first_year):  # so the groups come by their oldest book too
        key = (re.sub(r"\s+\S*\d+\w*$", "", hit.title), re.sub(r"-\d+\w*$", "", hit.id))
        groups.setdefault(key, []).append(hit)
    return [hit for group in groups.values() for hit in group]


def _first_year(hit: VolumeHit) -> int:
    match = re.search(r"\d{4}", hit.years or "")
    return int(match.group()) if match else 9999


def _shortened(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


# --- the page of a book ----------------------------------------------------------------------------------------------


def _plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _fields(page: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for match in re.finditer(
        r'<div class="field-label">(.*?)</div>\s*<div class="field-items">(.*?)</div>\s*</div>', page, re.S
    ):
        if text := _plain(match[2]):
            fields.setdefault(_plain(match[1]).rstrip(":"), text)
    return fields


def _scans(page: str) -> list[_Scan]:
    """Scans in the order of the page. A link belongs to the scan whose thumbnail it wraps, not to the one at the same
    position: any other link on the page would shift them and a citation would lead to the neighbouring scan."""
    links = {
        match[2]: match[1]
        for match in re.finditer(
            r'<a\s[^>]*?href="(/iipimage/\d+/[^"]+)"[^>]*>\s*<img\s[^>]*?data-iip-path="([^"]+)"', page
        )
    }
    return [
        _Scan(html.unescape(match[1]), html.unescape(links[match[1]]) if match[1] in links else None)
        for match in re.finditer(r'data-iip-path="([^"]+)"', page)
    ]


def _scan(address: _Address, page: str, frame: int) -> tuple[str, str]:
    """The path of a scan on the image server and its permanent link."""
    scans = _scans(page)
    if not 1 <= frame <= len(scans):
        raise RodokmenError(
            "frame_out_of_range",
            f"{address.id}: snímek {frame} neexistuje (kniha má {len(scans)} snímků)",
            f"Snímky se číslují od 1 do {len(scans)}." if scans else "Portál u knihy žádné snímky nezveřejňuje.",
        )
    path, link = scans[frame - 1]
    stem = PurePosixPath(path).stem
    # the link must carry the same file name as the scan; only a version in it („…_1900-n!1919“) may be left out
    if link is None or link.rsplit("/", 1)[-1] not in (stem, stem.partition("!")[0]):
        raise RodokmenError(
            "link_mismatch",
            f"{address.id}: k snímku {frame} ({stem}) se nepodařilo najít jeho odkaz – portál asi změnil stránku.",
            "Odkaz neuváděj, nahlas to (poznamky_pro_skill.md).",
        )
    return path, BASE + link


def _describe(address: _Address, page: str) -> VolumeDescription:
    fields = _fields(page)
    shelfmark = fields.pop("Signatura – ev./ukl. j. č." if address.office else "Signatura", None)
    kinds = fields.pop("Typ knihy" if address.office else "Typ", None)
    years, places = fields.pop("Datace", None) or _span(fields), fields.pop("Místo", None)
    # whole: the contents say on which folios each village is
    note = "; ".join(f"{label}: {value}" for label, value in fields.items())
    title = None
    if address.section in ("chronicle", "census"):
        heading = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
        title = _plain(heading[1]).removesuffix("| Porta fontium").strip() if heading else None
        source_kind = SourceKind.CENSUS if address.section == "census" else SourceKind.DOCUMENT
        if address.section == "census":
            years = years or address.id.split("/")[2]
    elif address.register:
        source_kind = _register_kind(kinds or "")
        if source_kind is None or (source_kind is SourceKind.PARISH_REGISTER and _DUPLICATE.search(note)):
            source_kind = SourceKind.PARISH_REGISTER
            check = f"Pozor: druh knihy ({kinds or 'portál ho neuvádí'}) ověř – může to být i index nebo druhopis."
            note = f"{note}\n{check}".strip()
    else:
        source_kind = SourceKind.LAND_RECORD if _LAND_BOOKS.search(kinds or "") else SourceKind.DOCUMENT
    usual = address.url.startswith(f"{BASE}/{address.section}/{ARCHIVE}/")
    return VolumeDescription(
        id=address.id,
        title=title or ", ".join(filter(None, (shelfmark or address.id, kinds))),
        shelfmark=shelfmark,
        years=years,
        kinds=kinds,
        places=places,
        frames=len(_scans(page)),
        note=note or None,
        url=address.url,
        archive=_archive(fields.get("Archiv"), usual),
        source_kind=source_kind,
        covers=_covers(years or ""),
    )


def _span(fields: Mapping[str, str]) -> str | None:
    """A register has no "Datace", only "Narození od", "Zemřelí do" and so on."""
    found = [
        int(value)
        for label, value in fields.items()
        if label.endswith((" od", " do")) and re.fullmatch(r"[1-9]\d{3}", value)
    ]
    return f"{min(found)}-{max(found)}" if found else None


def _archive(field: str | None, usual: bool) -> str | None:
    """The portal writes its own archive as "Plzeň (státní archiv)"."""
    if field in (None, "Plzeň (státní archiv)"):
        return ARCHIVE_NAME if usual or field else None
    return field


def _register_kind(kinds: str) -> SourceKind | None:
    """None = cannot be told. A register with an index in it ("N, O, Z, i") is still a register."""
    if _DUPLICATE.search(kinds):
        return SourceKind.PARISH_REGISTER_DUPLICATE
    words = [word for word in re.split(r"[\s,;()]+", kinds) if word]
    if words and _INDEX_WORD.fullmatch(words[0]) and all(_OF_EVENTS.fullmatch(word) for word in words[1:]):
        return SourceKind.INDEX  # "rejstřík zemřelých"
    indexes = [_INDEX_SIGNS.fullmatch(word) is not None for word in words]
    if not words or not all(index or _BOOK_SIGNS.fullmatch(word) for index, word in zip(indexes, words, strict=True)):
        return None
    if all(indexes):
        return SourceKind.INDEX
    return None if indexes[0] else SourceKind.PARISH_REGISTER  # "i N, O" may be an index of both


def _covers(years: str) -> Period | None:
    """Only plain years; anything uncertain stays just a text in `years`."""
    match = re.fullmatch(r"([1-9]\d{3})(?:\s*[-–]\s*([1-9]\d{3}))?", years)
    if match is None:
        return None
    start, end = match[1], match[2] or match[1]
    if start > end:
        return None
    return Period(
        start=GenDate(original=start, start=PartialDate(year=int(start))),
        end=GenDate(original=end, start=PartialDate(year=int(end))),
    )
