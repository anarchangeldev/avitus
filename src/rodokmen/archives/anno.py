"""ANNO (Austrian National Library): full text of newspapers 1700-1950, through its REST API only.

A hit is one issue (`VolumeHit.id` = docId). There is no permanent link without asking: search gives the address
of the issue in the note, image the address of the page.
"""

import html
import math
import re
from collections.abc import Mapping, Sequence
from urllib.parse import urlencode, urlsplit

from pydantic import BaseModel, ConfigDict, ValidationError

from rodokmen.archives.base import (
    PARTIAL_FAILURES,
    ArchiveContext,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    VolumeHit,
    check_options,
    deliver,
    not_supported,
)
from rodokmen.errors import RodokmenError
from rodokmen.images.ops import OVERVIEW_PIXELS, Box
from rodokmen.model.base import evolve
from rodokmen.model.values import Region

_HOST = "anno.onb.ac.at"
_IMAGE_HOSTS = (_HOST, "digital.onb.ac.at")  # the pictures of the pages come from the library's image server
_REST = f"https://{_HOST}/anno-suche/rest/search/"
_LOSS_LISTS = ("vll", "vlv", "nvv")  # Verlustliste 1914-1919, its index, Nachrichten über Verwundete
_PER_PAGE = 10
# how the hash address of a snippet names the region it shows
_REGION = re.compile(r"&iiif=(/[^/&#]+/[^/&#]+)/(\d+),(\d+),(\d+),(\d+)/")


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class _Document(_Model):
    docId: str
    displayTitle: str
    totalHitsInDoc: int | None = None
    openUrl: str


class _SearchPage(_Model):
    totalHits: int
    lastHit: int = 0
    textQuery: str | None = None
    documents: tuple[_Document, ...] = ()


class _Snippet(_Model):
    text: str
    # needed only for a picture, checked there
    imageURL: str | None = None
    imageWidth: int | None = None
    imageHeight: int | None = None


class _SnippetPage(_Model):
    page: int
    pageLabel: str | None = None
    openURL: str | None = None
    snippets: tuple[_Snippet, ...]

    @property
    def label(self) -> str:
        return self.pageLabel or str(self.page)


class _Snippets(_Model):
    snippetPages: tuple[_SnippetPage, ...] | None = None  # absent or null = no match


class AnnoAdapter:
    name = "anno"
    site = _HOST

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        """Options: from, to (years), pages (of 10 issues), title (abbreviations with commas) or losses=1, snip=1."""
        check_options(options, ("from", "to", "pages", "title", "losses", "snip"))
        if not query.strip():
            raise RodokmenError("usage", "Prázdný dotaz.", 'Zadej hledaný text, např. "Johann Nowak" (německy).')
        years = {name: _year(options, option) for option, name in (("from", "dateFrom"), ("to", "dateTo"))}
        params = {"text": query} | {name: year for name, year in years.items() if year}
        pages = _pages(options.get("pages", "1"))
        snip = _flag(options, "snip")
        titles = [title.strip() for title in options.get("title", "").split(",") if title.strip()]
        if _flag(options, "losses"):
            if titles:
                raise RodokmenError("usage", "Volby losses a title nejdou dohromady.", "Nech jen jednu z nich.")
            titles = list(_LOSS_LISTS)
        # several filters in one request mean "and" for ANNO (no result), so each title is asked on its own
        return _search(ctx, params, titles or [None], pages, snip)

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        not_supported(self, "volume", "Číslo novin najdeš hledáním: rodokmen archive search anno.")

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        """`box`: that part of the whole page; `overview`: the whole page; neither: the surroundings of the hit.
        `volume` is "DOCID:QUERY", `frame` the page with the hit (0 = the first one)."""
        document, _, query = req.volume.partition(":")
        if not document or not query.strip():
            raise RodokmenError(
                "usage",
                f"K výřezu z ANNO chybí číslo novin nebo dotaz: {req.volume}.",
                'Zadej "ČÍSLO:DOTAZ", např. "ANNO_ptb19010101:Johann Nowak".',
            )
        pages = _snippets(ctx, document, query)
        page = _page_with_hit(pages, document, query, req.frame)
        scan = _scan(page.snippets[0])
        notes: list[str] = []
        if req.frame == 0:
            notes.append(_first_page_note(page, [other for other in pages if other is not page]))
            req = evolve(req, frame=page.page)
        if req.overview:
            region, served = "full", _overview_width(scan.width, scan.height)
        else:
            if req.box is None:  # from here on the excerpt is a crop like any other, in its name too
                area = _around(scan)
                box = _box_of(area, scan)
                if (count := len(page.snippets)) > 1:
                    notes.append(f"Shod na straně: {count}, výřez je kolem první; celou stranu ukáže --overview.")
                notes.append(_excerpt_note(box))
                req = evolve(req, box=box)
            else:
                area = req.box.region(scan.width, scan.height)
            region = f"{area.x},{area.y},{area.width},{area.height}"
            served = _served_width(area.width, req.level)
        address = f"{scan.base}&iiif={scan.image}/{region}/{served},/0/default.jpg"
        response = ctx.fetcher.get(address, image=True, timeout_s=120)
        if response.status != 200:
            raise _bad_answer("archive_error", f"HTTP {response.status} u obrázku stránky")
        cropped = not req.overview  # IIIF has cut the box already
        return deliver(
            ctx,
            self,
            req,
            response.body if cropped else response.cache_path or response.body,
            link=page.openURL,
            from_cache=response.from_cache,
            scan_level=None,  # the portal served a size of its own, nothing left to reduce
            full_size=(scan.width, scan.height),
            cropped=cropped,
            notes=tuple(notes),
        )

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        not_supported(self, "link", "Odkaz na číslo novin vrací hledání, na stránku stažení snímku.")


def _search(
    ctx: ArchiveContext, params: dict[str, str], titles: Sequence[str | None], pages: int, snip: bool
) -> SearchResult:
    hits: list[VolumeHit] = []
    notes: list[str] = []
    total = 0
    complete = True
    for index, title in enumerate(titles):
        filters = {} if title is None else {"selectedFilters": f"title:{title}"}  # ANNO ignores a "title" parameter
        for number in range(pages):
            paging = {"from": str(1 + number * _PER_PAGE), "facets": "false"}
            try:
                found = _ask(ctx, "complex", params | paging | filters, _SearchPage)
            except RodokmenError as error:
                if error.code not in PARTIAL_FAILURES or not hits:
                    raise
                notes.append(_unfinished(titles[index:], number, error))
                counted = None if number == 0 else total  # a title never asked is missing from the sum
                return SearchResult(hits=tuple(hits), total=counted, complete=False, notes=tuple(notes))
            if number == 0:
                total += found.totalHits
                if title is not None:
                    notes.append(f"{title}: {found.totalHits}")
            query = found.textQuery or params["text"]
            for document in found.documents:
                excerpts: list[str] = []
                if snip:
                    try:
                        excerpts = _excerpts(ctx, document.docId, query)
                    except RodokmenError as error:
                        if error.code not in PARTIAL_FAILURES:
                            raise
                        note = f"Úryvek čísla {document.docId} se nepodařilo načíst: {error.message}"
                        if error.code == "network":  # a third outage in a row would stop the site
                            snip = False
                            note += " Další úryvky už nestahuji."
                        notes.append(note)
                hits.append(_hit(document, excerpts))
            if found.lastHit >= found.totalHits:
                break
            if number == pages - 1:
                complete = False
                scope = "všechny listy" if title is None else f"list {title}"
                counts = f"prvních {found.lastHit} z {found.totalHits} čísel"
                notes.append(f"{scope}: načteno {counts}, další přidá --opt pages={pages + 1}")
    return SearchResult(hits=tuple(hits), total=total, complete=complete, notes=tuple(notes))


def _unfinished(titles: Sequence[str | None], page: int, error: RodokmenError) -> str:
    """What is missing: the failed title from that page on, and the titles after it."""
    failed, *rest = titles
    scope = "všechny listy" if failed is None else f"list {failed}"
    note = f"Hledání se nedokončilo: {scope}, strana {page + 1} ({error.message})"
    return note + (f"; nehledané listy: {', '.join(str(title) for title in rest)}" if rest else "")


def _hit(document: _Document, excerpts: list[str]) -> VolumeHit:
    lines: list[str] = []
    if document.totalHitsInDoc is not None:
        lines.append(f"shod v čísle: {document.totalHitsInDoc}")
    lines += [document.openUrl, *excerpts]
    return VolumeHit(
        id=document.docId, title=document.displayTitle, years=_issue_date(document.docId), note="\n".join(lines)
    )


def _excerpts(ctx: ArchiveContext, document: str, query: str) -> list[str]:
    """Up to two excerpts from each of the first three pages."""
    pages = _snippets(ctx, document, query)
    return [f"p.{page.label}: {_plain(snippet.text)}" for page in pages[:3] for snippet in page.snippets[:2]]


def _snippets(ctx: ArchiveContext, document: str, query: str) -> tuple[_SnippetPage, ...]:
    answer = _ask(ctx, "snippet", {"documentId": document, "query": query}, _Snippets)
    return tuple(page for page in answer.snippetPages or () if page.snippets)


def _ask[T: _Model](ctx: ArchiveContext, path: str, params: dict[str, str], model: type[T]) -> T:
    response = ctx.fetcher.get(f"{_REST}{path}?{urlencode(params)}")
    if response.status != 200:
        raise _bad_answer("archive_error", f"HTTP {response.status}")
    try:
        return model.model_validate_json(response.body)
    except ValidationError as exc:
        raise _bad_answer("unexpected_answer", "nečekaný tvar odpovědi") from exc


def _page_with_hit(pages: tuple[_SnippetPage, ...], document: str, query: str, frame: int) -> _SnippetPage:
    if not pages:
        raise RodokmenError(
            "no_match",
            f"V čísle {document} se „{query}“ nenašlo (ANNO nevrátilo žádnou stránku se shodou).",
            "Zkontroluj dotaz (přesný tvar slova, OCR bývá chybné) nebo číslo novin z výsledků "
            "rodokmen archive search anno.",
        )
    for page in pages:
        if frame == 0 or frame == page.page or str(frame) == page.pageLabel:
            return page
    labels = ", ".join(page.label for page in pages)
    raise RodokmenError("no_match", f"Shoda je jen na stránkách {labels}, ne na stránce {frame}.")


class _Scan(_Model):
    """The page behind a snippet: how to ask IIIF for it, its size, and where the hit is."""

    base: str
    image: str
    width: int
    height: int
    hit: tuple[int, int, int, int]  # x, y, width, height


def _scan(snippet: _Snippet) -> _Scan:
    if snippet.imageURL is None or snippet.imageWidth is None or snippet.imageHeight is None:
        raise _bad_answer("unexpected_answer", "u shody chybí adresa nebo rozměr obrázku")
    parts = urlsplit(snippet.imageURL)
    found = _REGION.search(snippet.imageURL)
    if parts.scheme != "https" or parts.netloc not in _IMAGE_HOSTS or found is None:
        raise _bad_answer("unexpected_answer", "nečekaná adresa obrázku")
    if snippet.imageWidth < 1 or snippet.imageHeight < 1:
        raise _bad_answer("unexpected_answer", "nesmyslný rozměr stránky")
    x, y, width, height = (int(number) for number in found.groups()[1:])
    return _Scan(
        base=snippet.imageURL[: found.start()],
        image=found.group(1),
        width=snippet.imageWidth,
        height=snippet.imageHeight,
        hit=(x, y, width, height),
    )


def _around(scan: _Scan) -> Region:
    """The surroundings of the hit: 700 px above and below, 150 px on each side."""
    x, y, hit_width, hit_height = scan.hit
    left, top = max(0, x - 150), max(0, y - 700)
    width = min(scan.width - left, hit_width + 300)
    height = min(scan.height - top, hit_height + 1400)
    if width < 1 or height < 1:
        raise _bad_answer("unexpected_answer", "shoda leží mimo stránku")
    return Region(x=left, y=top, width=width, height=height)


def _box_of(area: Region, scan: _Scan) -> Box:
    """`area` as fractions of the page, rounded as the note prints them."""
    return Box(
        x0=round(area.x / scan.width, 4),
        y0=round(area.y / scan.height, 4),
        x1=round((area.x + area.width) / scan.width, 4),
        y1=round((area.y + area.height) / scan.height, 4),
    )


def _first_page_note(taken: _SnippetPage, others: Sequence[_SnippetPage]) -> str:
    """Names the pages both as printed and by the number to ask for."""

    def named(page: _SnippetPage) -> str:
        return f"{page.label} (SNÍMEK {page.page})"

    note = f"Vzata první strana se shodou: {named(taken)}."
    return f"{note} Shoda je i na stranách: {', '.join(map(named, others))}." if others else note


def _excerpt_note(box: Box) -> str:
    edges = ",".join(f"{edge:.4f}" for edge in (box.x0, box.y0, box.x1, box.y1))
    return f"Bez --box je to jen výřez kolem shody; na celé stránce odpovídá --box {edges}."


def _served_width(width: int, level: int) -> int:
    """Never coarser than the level, never enlarged, and at the default level still readable (1400 px, as before)."""
    return max(1, width >> level, min(width, 2800 >> level))


def _overview_width(width: int, height: int) -> int:
    """The width at which the whole page fits the size of an overview."""
    return max(1, min(width, int(width * math.sqrt(OVERVIEW_PIXELS / (width * height)))))


def _issue_date(document: str) -> str | None:
    found = re.match(r"ANNO_[A-Za-z]+(\d{4})(\d\d)(\d\d)", document)
    return "-".join(found.groups()) if found else None


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()[:400]


def _year(options: Mapping[str, str], option: str) -> str:
    value = options.get(option, "")
    if value and not re.fullmatch(r"[0-9]{4}", value):
        raise RodokmenError("usage", f"Volba {option} musí být rok, ne {value}.", f"Např. --opt {option}=1914.")
    return value


def _pages(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,3}", value):
        raise RodokmenError("usage", f"Volba pages musí být kladné číslo, ne {value}.", "Např. --opt pages=3.")
    return int(value)


def _flag(options: Mapping[str, str], option: str) -> bool:
    value = options.get(option, "0")
    if value not in ("0", "1"):
        raise RodokmenError("usage", f"Volba {option} je 0 nebo 1, ne {value}.", f"Např. --opt {option}=1.")
    return value == "1"


def _bad_answer(code: str, reason: str) -> RodokmenError:
    return RodokmenError(
        code,
        f"ANNO neodpovědělo, jak se čeká ({reason}).",
        "Zkus to později; když to trvá, web ANNO se nejspíš změnil.",
    )
