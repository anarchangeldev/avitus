"""„Zdroje“ under a story, put together from the records and the sources it names."""

import re
from collections.abc import Collection, Iterable, Iterator
from typing import Final, NamedTuple
from urllib.parse import unquote

from rodokmen.model.dates import has_misread_year
from rodokmen.model.enums import DateModifier, DateQuality, RepositoryKind, SourceKind
from rodokmen.model.ids import PlaceId, RecordId, SourceId
from rodokmen.model.sources import Record, Repository, Source
from rodokmen.site.context import SiteContext, period_text
from rodokmen.site.fact_rows import source_word, where
from rodokmen.site.model import CitedSource
from rodokmen.site.records import record_date, record_title
from rodokmen.site.texts import plain

# published, so anybody may look them up; the rest (what the family told or keeps) stays a word in the overview
_PUBLISHED: Final = frozenset({SourceKind.BOOK, SourceKind.WEB, SourceKind.NEWSPAPER, SourceKind.CASUALTY_LIST})
_REGISTERS: Final = frozenset({SourceKind.PARISH_REGISTER, SourceKind.PARISH_REGISTER_DUPLICATE})


class _Cited(NamedTuple):
    source: Source
    record: Record | None


def cited_sources(ctx: SiteContext, ids: Iterable[RecordId | SourceId]) -> tuple[CitedSource, ...]:
    """In the order of the story, each once. A record that a restricted fact stands on is left out."""
    cited: list[_Cited] = []
    for id in ids:
        record = ctx.store.get_as(Record, id) if isinstance(id, RecordId) else None
        if record is None or record.id not in ctx.restricted.records:
            cited.append(_Cited(ctx.store.get_as(Source, record.source if record else SourceId(id)), record))
    found = (_in_full(ctx, *c) for c in cited) if ctx.full else _in_overview(ctx, cited)
    return tuple(dict.fromkeys(found))


def _in_full(ctx: SiteContext, source: Source, record: Record | None) -> CitedSource:
    if record is not None:
        return _record(ctx, record, source)
    detail = _joined(_years(source), kept_in(ctx, source, beside_title=True))
    return CitedSource(label=_title(ctx, source), detail=detail, record=None, url=source.url)


# ---------------------------------------------------------------- the overview


def _in_overview(ctx: SiteContext, cited: Iterable[_Cited]) -> Iterator[CitedSource]:
    """What is published by its title, then where and when the registers are from, then a word for the rest."""
    registers: dict[str, set[int]] = {}
    placed: set[SourceId] = set()
    others: list[Source] = []
    for source, record in cited:
        is_private = record is not None and ctx.is_private_record(record.id)
        if not is_private and _is_public(ctx, source):
            yield CitedSource(label=_title(ctx, source), detail=None, record=None, url=source.url)
        elif not is_private and source.kind in _REGISTERS and (place := _place_of(source, record)):
            name = plain(ctx, ctx.place(place).current_name, entity=place, field="names")
            registers.setdefault(name, set()).update(_sure_year(record))
            placed.add(source.id)
        else:
            others.append(source)
    if registers:
        more = any(s.kind in _REGISTERS and s.id not in placed for s in others)
        word = "matriky" if more or len(registers) > 1 else "matrika"
        where_from = "; ".join(_with_years(name, years) for name, years in registers.items())
        yield _only(f"{word}: {where_from}{' a další' if more else ''}")
    yield from (_only(source_word(s.kind)) for s in others if not (registers and s.kind in _REGISTERS))


def _place_of(source: Source, record: Record | None) -> PlaceId | None:
    if record is not None and record.place is not None and record.place.place is not None:
        return record.place.place
    return source.places[0] if len(source.places) == 1 else None


def _only(label: str) -> CitedSource:
    return CitedSource(label=label, detail=None, record=None, url=None)


def _is_public(ctx: SiteContext, source: Source) -> bool:
    """Published, not of the family, and naming nobody living, not even as a namesake: such a one stays a word instead
    of stopping the release."""
    shelf = ctx.store.get_as(Repository, source.repository) if source.repository is not None else None
    is_of_family = source.informant is not None or (shelf is not None and shelf.kind is RepositoryKind.PRIVATE)
    if source.kind not in _PUBLISHED or is_of_family:
        return False
    address = re.sub(r"[\W_]+", " ", unquote(source.url or ""))
    return not any(ctx.watch.find(text) for text in (_authored(source), address))


def _sure_year(record: Record | None) -> tuple[int, ...]:
    d = record.date if record is not None else None
    if d is None or d.start is None or d.uncertain_reading or has_misread_year(d):
        return ()
    return (d.start.year,) if d.modifier is DateModifier.EXACT and d.quality is DateQuality.STATED else ()


def _with_years(name: str, years: Collection[int]) -> str:
    if not years:
        return name
    first, last = min(years), max(years)
    return f"{name} {first}" if first == last else f"{name} {first}–{last}"


# ---------------------------------------------------------------- the full edition


def _record(ctx: SiteContext, record: Record, source: Source) -> CitedSource:
    return CitedSource(
        label=", ".join(x for x in (record_title(ctx, record), record_date(ctx, record)) if x),
        detail=_joined(_title(ctx, source), kept_in(ctx, source, beside_title=True), where(ctx, record)),
        record=record.id if ctx.has_record_page(record.id) else None,
        url=record.url or source.url,
    )


def _title(ctx: SiteContext, source: Source) -> str:
    return plain(ctx, _authored(source), entity=source.id, field="title")


def _authored(source: Source) -> str:
    author = "" if source.author is None or source.author in source.title else f"{source.author}: "
    return author + source.title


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
