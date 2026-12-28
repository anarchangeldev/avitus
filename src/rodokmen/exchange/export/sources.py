"""Records as citations (`SOUR` under a fact), and the sources and repositories the citations need."""

import re
from collections.abc import Iterable, Mapping
from typing import Final
from uuid import UUID

from rodokmen.exchange.export.data import ExportData, RecordAccess
from rodokmen.exchange.export.events import date_line
from rodokmen.exchange.export.marks import Marks
from rodokmen.exchange.export.nodes import group, line, notes, pointer, text, uid, xref_of
from rodokmen.exchange.export.pictures import PictureWriter
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.dates import Period
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import Certainty, SourceKind
from rodokmen.model.ids import RepositoryId, SearchId, SourceId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, Record, Repository, Source
from rodokmen.model.uids import entity_uid
from rodokmen.model.values import SourceLocator

_NAMED_TITLES: Final[Mapping[SourceKind, str]] = {
    SourceKind.FAMILY_STORY: "Rodinné vyprávění",
    SourceKind.FAMILY_TREE: "Rodinný strom",
}
_NAMED_TITLE: Final = "Soukromý pramen"
_NAMED_REPOSITORY: Final = "Soukromá sbírka"
_WORD: Final = re.compile(r"[^\W\d_]{2}")  # „12a“ and „č. 12“ have none


class SourceWriter:
    """Cites records and remembers their sources: `records` writes only the sources something cited."""

    def __init__(
        self, data: ExportData, marks: Marks, pictures: PictureWriter, version: GedcomVersion, namespace: UUID
    ) -> None:
        self._data = data
        self._marks = marks
        self._pictures = pictures
        self._version = version
        self._namespace = namespace
        self._cited: set[SourceId] = set()

    def citations(self, evidence: Iterable[EvidenceRef | SearchId], certainty: Certainty) -> tuple[GedNode, ...]:
        """One citation per record, for what stands on it with that certainty."""
        refs: dict[str, EvidenceRef] = {}
        for ref in evidence:
            if isinstance(ref, EvidenceRef):
                refs.setdefault(ref.record, ref)
        return tuple(self.citation(ref, certainty) for ref in refs.values())

    def citation(self, ref: EvidenceRef, certainty: Certainty, remark: str = "") -> GedNode:
        record = self._data.records[ref.record]
        persona = self._data.personas[ref.persona] if ref.persona is not None else None
        self._cited.add(record.source)
        access = self._data.access(record.id)
        if access is RecordAccess.HIDDEN:
            place = _where(_safe(_locator(record, persona)))
            out = [line("PAGE", place)] if place else []
        else:
            out = self._details(record, persona, with_content=access is RecordAccess.OPEN)
        out += notes([remark])
        if (quay := certainty.quay()) is not None:
            out.append(line("QUAY", str(quay)))
        return pointer("SOUR", xref_of("S", record.source), *out)

    def records(self) -> tuple[GedNode, ...]:
        sources = [self._data.sources[i] for i in sorted(self._cited, key=lambda i: i.number)]
        repositories = {s.repository for s in sources if s.repository is not None}
        return (
            *(self._source(s) for s in sources),
            *(self._repository(self._data.repositories[i]) for i in sorted(repositories, key=lambda i: i.number)),
        )

    def _details(self, record: Record, persona: Persona | None, *, with_content: bool) -> list[GedNode]:
        out: list[GedNode] = []
        where = self._marks.plain(_where(_locator(record, persona)), record.id)
        page = " – ".join(filter(None, (where, self._marks.plain(record.title or "", record.id))))
        if page:
            out.append(line("PAGE", page))
        inside: list[GedNode] = []
        if record.date is not None:
            inside += date_line(self._marks.date(record.date, record.id), self._version)
        content = self._content(record) if with_content else ""
        if content:
            inside.append(text("TEXT", content))
        if inside:
            out.append(group("DATA", *inside))
        if with_content:
            out += self._pictures.nodes(record.media)
        url = (persona.url if persona is not None else None) or record.url
        out += notes([f"Odkaz na snímek: {url}" if url else ""])
        if with_content and record.note:
            out += notes([self._marks.plain(record.note, record.id)])
        return out

    def _content(self, record: Record) -> str:
        parts = [self._marks.plain(record.summary or "", record.id)]
        if record.transcript is not None:
            for heading, words in (("Přepis", record.transcript.original), ("Překlad", record.transcript.czech)):
                plain = self._marks.plain(words or "", record.id)
                parts.append(f"{heading}:\n{plain}" if plain else "")
        return "\n\n".join(filter(None, parts))

    def _source(self, source: Source) -> GedNode:
        named = source.id in self._data.named_sources

        def plain(value: str) -> str:
            return self._marks.plain(value, source.id)

        out = [line("TITL", (not named and plain(source.title)) or _NAMED_TITLES.get(source.kind, _NAMED_TITLE))]
        if source.author and not named and (author := plain(source.author)):
            out.append(line("AUTH", author))
        if source.repository is not None:
            shelfmark = [line("CALN", source.shelfmark)] if source.shelfmark and not named else []
            out.append(pointer("REPO", xref_of("R", source.repository), *shelfmark))
        if not named:
            signature = f"signatura {source.shelfmark}" if source.shelfmark and source.repository is None else ""
            fond = f"fond {name}" if (name := plain(source.fond or "")) else ""
            number = plain(source.inventory_number or "")
            inventory = f"inv. č. {number}" if number else ""
            covers = f"období {_period(source.covers)}" if source.covers is not None else ""
            link = f"odkaz: {source.url}" if source.url else ""
            out += notes(
                ["; ".join(filter(None, (covers, fond, inventory, signature, plain(source.note or ""), link)))]
            )
        out.append(self._uid(source.id))
        return group("SOUR", *out, xref=xref_of("S", source.id))

    def _repository(self, repository: Repository) -> GedNode:
        named = repository.id in self._data.named_repositories
        out = [line("NAME", (not named and self._marks.plain(repository.name, repository.id)) or _NAMED_REPOSITORY)]
        out += notes([f"portál {repository.portal}" if repository.portal and not named else ""])
        out.append(self._uid(repository.id))
        return group("REPO", *out, xref=xref_of("R", repository.id))

    def _uid(self, id: SourceId | RepositoryId) -> GedNode:
        return uid(entity_uid(self._namespace, id), self._version)


def _locator(record: Record, persona: Persona | None) -> SourceLocator:
    """The persona's own one when it says a place; the number of a person in a tree is none."""
    own = persona.locator if persona is not None else None
    if own is None or own == SourceLocator(external_ref=own.external_ref):
        return record.locator
    return own


def _safe(locator: SourceLocator) -> SourceLocator:
    """Only the numbers: a text may name whom the record is about."""

    def number(value: str | None) -> str | None:
        return None if value is None or _WORD.search(value) else value

    return SourceLocator(
        frame=number(locator.frame),
        page=number(locator.page),
        folio=number(locator.folio),
        entry=number(locator.entry),
        line=number(locator.line),
    )


def _where(locator: SourceLocator) -> str:
    parts = (
        ("snímek", locator.frame),
        ("strana", locator.page),
        ("folio", locator.folio),
        ("zápis č.", locator.entry),
        ("řádek", locator.line),
        ("", locator.text),
        ("osoba nebo rodina", (locator.external_ref or "").strip("@")),
    )
    # a value that already says what it is („kniha hrobů“) needs no word before it
    return ", ".join(v if _WORD.search(v) and w != parts[-1][0] else f"{w} {v}".strip() for w, v in parts if v)


def _period(period: Period) -> str:
    start = format_cs(period.start) if period.start is not None else ""
    end = format_cs(period.end) if period.end is not None else ""
    return f"{start}–{end}"
