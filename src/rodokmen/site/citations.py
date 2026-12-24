"""„Zdroje“ under a story, put together from the records and the sources it names."""

import re
from collections.abc import Iterable

from rodokmen.model.ids import RecordId, SourceId
from rodokmen.model.sources import Record, Repository, Source
from rodokmen.site.context import SiteContext, period_text
from rodokmen.site.fact_rows import source_word, where
from rodokmen.site.model import CitedSource
from rodokmen.site.records import record_date, record_title
from rodokmen.site.texts import plain


def cited_sources(ctx: SiteContext, ids: Iterable[RecordId | SourceId]) -> tuple[CitedSource, ...]:
    """In the order of the story, each once; the overview knows only the words, so there may be fewer. A record that a
    restricted fact stands on is left out."""
    found: list[CitedSource] = []
    for id in ids:
        record = ctx.store.get_as(Record, id) if isinstance(id, RecordId) else None
        if record is not None and record.id in ctx.restricted.records:
            continue
        source = ctx.store.get_as(Source, record.source if record is not None else SourceId(id))
        if not ctx.full:
            found.append(CitedSource(label=source_word(source.kind), detail=None, record=None, url=None))
        elif record is not None:
            found.append(_record(ctx, record, source))
        else:
            detail = _joined(_years(source), kept_in(ctx, source, beside_title=True))
            found.append(CitedSource(label=_title(ctx, source), detail=detail, record=None, url=source.url))
    return tuple(dict.fromkeys(found))


def _record(ctx: SiteContext, record: Record, source: Source) -> CitedSource:
    return CitedSource(
        label=", ".join(x for x in (record_title(ctx, record), record_date(ctx, record)) if x),
        detail=_joined(_title(ctx, source), kept_in(ctx, source, beside_title=True), where(ctx, record)),
        record=record.id if ctx.has_record_page(record.id) else None,
        url=record.url or source.url,
    )


def _title(ctx: SiteContext, source: Source) -> str:
    author = "" if source.author is None or source.author in source.title else f"{source.author}: "
    return plain(ctx, author + source.title, entity=source.id, field="title")


def _years(source: Source) -> str:
    """The title of a book often says them already."""
    return "" if re.search(r"\b1[0-9]{3}\b|\b20[0-9]{2}\b", source.title) else period_text(source.covers)


def _joined(*parts: str) -> str | None:
    return ", ".join(p for p in parts if p) or None


def kept_in(ctx: SiteContext, source: Source, *, beside_title: bool = False) -> str:
    """The archive, and under what the source is kept there; beside its title without what that says already."""
    parts: list[str] = []
    if source.repository is not None:
        repository = ctx.store.get_as(Repository, source.repository)
        parts.append(plain(ctx, repository.name, entity=repository.id, field="name"))
    signature = (
        ("fond ", source.fond, "fond"),
        ("inv. č. ", source.inventory_number, "inventory_number"),
        ("", source.shelfmark, "shelfmark"),
    )
    parts += [
        f"{word}{plain(ctx, text, entity=source.id, field=field)}"
        for word, text, field in signature
        if text and not (beside_title and text in source.title)
    ]
    return ", ".join(parts)
