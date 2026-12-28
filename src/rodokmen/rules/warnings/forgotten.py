"""Reminders of what is easily left out when a record or a book is written down. Never an obstacle to writing."""

import re
from collections.abc import Collection, Iterable, Iterator
from typing import Final

from rodokmen.model.enums import PersonaRole, RecordKind, SourceKind, Thoroughness
from rodokmen.model.family import Article
from rodokmen.model.ids import RecordId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Coverage
from rodokmen.model.sources import Persona, Record, Source
from rodokmen.project import Project
from rodokmen.rules.warnings.base import ResearchWarning, WarningRule, each
from rodokmen.storage.store import Store

SPONSORS: Final = frozenset({PersonaRole.GODPARENT, PersonaRole.PROXY_GODPARENT, PersonaRole.WITNESS})
_SPONSORED: Final = frozenset({RecordKind.BIRTH, RecordKind.MARRIAGE})
# in the transcript, or in its translation
_NAMES_SPONSORS: Final = re.compile(r"\b(kmot[rř]|svěd[ekc]|družb|levan|patrin|test(is|es)\b|zeug|beist[aä]nd)", re.I)


def lacks_sponsors(record: Record, sponsored: Collection[RecordId]) -> bool:
    """The transcript speaks of godparents or witnesses, yet none of them is a persona."""
    if record.kind not in _SPONSORED or record.transcript is None or record.id in sponsored:
        return False
    text = f"{record.transcript.original or ''}\n{record.transcript.czech or ''}"
    return _NAMES_SPONSORS.search(text) is not None


def sponsored_records(store: Store) -> set[RecordId]:
    return {p.record for p in each(store, EntityKind.PERSONA, Persona) if p.role in SPONSORS}


def missing_in_book(source: Source) -> tuple[str, ...]:
    """What the map of coverage needs to know of a register."""
    if source.kind is not SourceKind.PARISH_REGISTER:
        return ()
    known = {"místo (places)": source.places, "období (covers)": source.covers, "obsah (contains)": source.contains}
    return tuple(what for what, value in known.items() if not value)


def no_sponsors_message(record: Record) -> str:
    return f"{record.id}: přepis mluví o kmotrech nebo svědcích, ale nejsou zapsaní jako persony"


def book_message(source: Source, missing: tuple[str, ...]) -> str:
    return f"{source.id}: mapě pokrytí chybí {', '.join(missing)}"


def lacks_surnames(store: Store, coverages: Iterable[Coverage]) -> list[str]:
    """Registers read without saying for which surname: `absent` cannot tell whose years they are."""
    read = {c.source for c in coverages if c.thoroughness is not Thoroughness.ORIENTATION and not _surnames(c)}
    books = [id for id in sorted(read) if store.get_as(Source, id).kind is SourceKind.PARISH_REGISTER]
    if not books:
        return []
    return [
        f"pokrytí {', '.join(books)} neříká, která příjmení se hledala, a absent ho proto nepočítá: doplň je do "
        "target.surnames (search cover --surname)"
    ]


def _surnames(coverage: Coverage) -> tuple[str, ...]:
    return coverage.target.surnames if coverage.target is not None else ()


def _record_no_sponsors(store: Store, _: Project) -> Iterator[ResearchWarning]:
    sponsored = sponsored_records(store)
    for record in each(store, EntityKind.RECORD, Record):
        if lacks_sponsors(record, sponsored):
            yield ResearchWarning(
                rule="record_no_sponsors",
                ids=(record.id,),
                message=no_sponsors_message(record),
                hint="dopiš je: rodokmen write, persona s role godparent nebo witness",
            )


def _source_incomplete(store: Store, _: Project) -> Iterator[ResearchWarning]:
    for source in each(store, EntityKind.SOURCE, Source):
        if missing := missing_in_book(source):
            yield ResearchWarning(
                rule="source_incomplete",
                ids=(source.id,),
                message=book_message(source, missing),
                hint=f"rodokmen edit {source.id}",
            )


def _article_no_sources(store: Store, _: Project) -> Iterator[ResearchWarning]:
    for article in each(store, EntityKind.ARTICLE, Article):
        if article.public and not article.sources:
            yield ResearchWarning(
                rule="article_no_sources",
                ids=(article.id,),
                message=f"příběh {article.id} je na webu bez zdrojů",
                hint=f"doplň do sources zápisy (ci-) a prameny (zd-), ze kterých je: rodokmen edit {article.id}",
            )


FORGOTTEN_RULES: tuple[tuple[str, WarningRule], ...] = (
    ("record_no_sponsors", _record_no_sponsors),
    ("source_incomplete", _source_incomplete),
    ("article_no_sources", _article_no_sources),
)


def reminders(store: Store, written: Collection[object], *, search_ended: bool, lead_written: bool) -> tuple[str, ...]:
    """What to think of right after writing `written`."""
    found: list[str] = []
    records = [e for e in written if isinstance(e, Record) and lacks_sponsors(e, ())]
    if records:
        sponsored = sponsored_records(store)
        found += [no_sponsors_message(r) for r in records if lacks_sponsors(r, sponsored)]
    for source in (e for e in written if isinstance(e, Source)):
        if missing := missing_in_book(source):
            found.append(book_message(source, missing))
    if search_ended and not lead_written:
        found.append("hledání skončilo bez nové stopy: co zbývá prověřit, zapiš jako lead, ne jen do deníku")
    return tuple(found)
