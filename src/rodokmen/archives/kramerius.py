"""Kramerius of the Czech National Library (API v5): full-text search in scanned pages, nothing else.

A hit is one page (`VolumeHit.id` = its PID). The query is Solr syntax, e.g.
`text_ocr:"Jan Novák" AND datum_begin:[1900 TO 1910]`.
"""

import re
from collections.abc import Mapping
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, ValidationError

from rodokmen.archives.base import (
    ArchiveContext,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    VolumeHit,
    check_options,
    not_supported,
)
from rodokmen.errors import RodokmenError

_HOST = "kramerius5.nkp.cz"
_SEARCH = f"https://{_HOST}/search/api/v5.0/search"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class _Page(_Model):
    PID: str
    root_title: str | None = None
    datum_str: str | None = None
    details: tuple[str, ...] = ()
    dostupnost: str | None = None


class _Response(_Model):
    numFound: int
    docs: tuple[_Page, ...]


class _Highlight(_Model):
    text_ocr: tuple[str, ...] = ()


class _Answer(_Model):
    response: _Response
    highlighting: dict[str, _Highlight] = {}


class KrameriusAdapter:
    name = "kramerius"
    site = _HOST

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        """Options: rows (number of pages returned, default 30)."""
        check_options(options, ("rows",))
        rows = options.get("rows", "30")
        if not re.fullmatch(r"[1-9][0-9]{0,3}", rows):
            raise RodokmenError("usage", f"Volba rows musí být kladné číslo, ne {rows}.", "Např. --opt rows=100.")
        if not query.strip():
            raise RodokmenError("usage", "Prázdný dotaz.", "Zadej dotaz, např. 'text_ocr:\"Jan Novák\"'.")
        answer = _ask(ctx, query, rows)
        hits = tuple(_hit(page, answer.highlighting.get(page.PID, _Highlight())) for page in answer.response.docs)
        total = answer.response.numFound
        missing = f"Vypsáno {len(hits)} z {total} stránek. Další přidá větší --opt rows=…, nebo zúži dotaz."
        notes = (missing,) if len(hits) < total else ()
        return SearchResult(hits=hits, total=total, complete=not notes, notes=notes)

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        not_supported(self, "volume", "Stránku otevři v prohlížeči Krameria.")

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        not_supported(self, "image", "Stránku otevři v prohlížeči Krameria.")

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        not_supported(self, "link", "Stránku najdeš v prohlížeči Krameria podle PID z hledání.")


def _ask(ctx: ArchiveContext, query: str, rows: str) -> _Answer:
    params = {
        "q": f"({query}) AND fedora.model:page",  # brackets: an OR in the query must not escape the filter
        "fl": "PID,root_title,root_pid,datum_str,details,dostupnost",
        "rows": rows,
        "wt": "json",
        "hl": "true",
        "hl.fl": "text_ocr",
        "hl.fragsize": "250",
    }
    response = ctx.fetcher.get(f"{_SEARCH}?{urlencode(params)}")
    if response.status != 200:
        raise _bad_answer("archive_error", f"HTTP {response.status}")
    try:
        return _Answer.model_validate_json(response.body)
    except ValidationError as exc:
        raise _bad_answer("unexpected_answer", "nečekaný tvar odpovědi") from exc


def _hit(page: _Page, highlight: _Highlight) -> VolumeHit:
    # e.g. "269\xa0\n      ##TableOfContents": split() also takes the no-break space
    details = " ".join(word for detail in page.details for word in detail.replace("##", " ").split())
    access = f"dostupnost: {page.dostupnost}" if page.dostupnost else ""
    excerpt = re.sub(r"</?em>", "", " | ".join(highlight.text_ocr))
    note = [
        " | ".join(part for part in (details, access) if part),
        re.sub(r"\s+", " ", excerpt)[:400],
    ]
    return VolumeHit(
        id=page.PID,
        title=page.root_title or "(bez názvu)",
        years=page.datum_str,
        note="\n".join(line for line in note if line) or None,
    )


def _bad_answer(code: str, reason: str) -> RodokmenError:
    return RodokmenError(
        code,
        f"Kramerius neodpověděl, jak se čeká ({reason}).",
        "Zkontroluj syntaxi dotazu (Solr), nebo to zkus později.",
    )
