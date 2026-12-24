"""Where a record is, written so that a stranger finds it: the book, the archive, the page and the address."""

from rodokmen.labels import label
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.sources import Record, Repository, Source
from rodokmen.model.values import SourceLocator
from rodokmen.rules.warnings.base import find
from rodokmen.storage.store import Store


def record_heading(record: Record) -> str:
    title = record.title or label(record.kind).capitalize()
    when = format_cs(record.date) if record.date else ""
    return title if not when or when in title else f"{title}, {when}"


def source_text(store: Store, source: Source) -> str:
    archive = find(store, Repository, source.repository) if source.repository else None
    parts = (
        source.title,
        archive.name if archive is not None and archive.person is None else "",  # a private owner is not named
        f"fond {source.fond}" if source.fond else "",
        f"sign. {source.shelfmark}" if source.shelfmark else "",
        f"inv. č. {source.inventory_number}" if source.inventory_number else "",
    )
    return ", ".join(p for p in parts if p)


def locator_text(where: SourceLocator) -> str:
    named = (
        ("snímek", where.frame),
        ("s.", where.page),
        ("fol.", where.folio),
        ("zápis", where.entry),
        ("řádek", where.line),
    )
    parts = [*(f"{word} {value}" for word, value in named if value), where.text or ""]
    return ", ".join(p for p in parts if p)


def cite(store: Store, record: Record) -> str:
    source = store.get_as(Source, record.source)
    parts = (record_heading(record), source_text(store, source), locator_text(record.locator))
    return "; ".join(p for p in parts if p) + (f"; {record.url or source.url}" if record.url or source.url else "")
