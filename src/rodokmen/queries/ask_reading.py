"""A request for help with reading a record, in the form genealogical forums ask for: a subject like „N Brno 1848,
němčina“, the way to the original, one's own attempt and the places one is not sure of. Nothing is ever sent."""

import re
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.common import MediaFile, Place
from rodokmen.model.enums import IdentificationState, RecordKind
from rodokmen.model.ids import PersonId, RecordId
from rodokmen.model.sources import Record, Source
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.citation import locator_text, source_text
from rodokmen.rules.living_names import NameWatch
from rodokmen.rules.privacy import limits_of
from rodokmen.storage.store import Store

_LETTERS: Final = {RecordKind.BIRTH: "N", RecordKind.MARRIAGE: "O", RecordKind.DEATH: "Z"}
_DOUBT: Final = re.compile(r"(?:\S+\s+){0,3}\S*(?:\(\?\)|\[…\]|…)\S*(?:\s+\S+){0,2}")


class AskReadingOutput(Output):
    record: RecordId
    subject: str
    body: str
    pictures: tuple[str, ...]  # to attach
    missing: tuple[str, ...]  # what a forum will ask for

    def as_text(self) -> str:
        lines = [f"Předmět: {self.subject}", "", self.body]
        lines += ["", "K přiložení:", *(f"  {p}" for p in self.pictures)] if self.pictures else []
        lines += ["", "Chybí:", *(f"  {m}" for m in self.missing)] if self.missing else []
        return "\n".join([*lines, "", "Nic se neposlalo, text vlož sám."])


def ask_reading(store: Store, project: Project, id: RecordId, language: str | None) -> AskReadingOutput:
    record = store.get_as(Record, id)
    source = store.get_as(Source, record.source)
    town = _town(store, record, source)
    url = record.url or source.url
    attempt = record.transcript.original if record.transcript else None
    parts = [
        "Dobrý den,\nprosím o pomoc s přečtením zápisu.",
        f"Kniha: {source_text(store, source)}",
        f"Místo v knize: {where}" if (where := locator_text(record.locator)) else "",
        f"Odkaz: {url}" if url else "",
        f"Můj pokus o přečtení:\n{attempt}" if attempt else "",
        "Nejistá místa:\n" + "\n".join(f"- {d}" for d in doubts) if (doubts := _doubts(attempt)) else "",
        "Předem děkuji.",
    ]
    subject = _subject(record, town, language)
    body = "\n\n".join(p for p in parts if p)
    _refuse_living(store, project, record, f"{subject}\n{body}")
    missing = (
        ("obec do předmětu", town),
        ("jazyk zápisu: --language němčina", language),
        ("odkaz na originál (url zápisu)", url),
        ("snímek, strana nebo folio", where),
        ("kde na stránce zápis je", record.locator.entry or record.locator.line or record.locator.text),
        ("vlastní pokus o přečtení (přepis)", attempt),
    )
    return AskReadingOutput(
        record=id,
        subject=subject,
        body=body,
        pictures=tuple(store.get_as(MediaFile, m).path for m in record.media),
        missing=tuple(what for what, value in missing if not value),
    )


def _subject(record: Record, town: str | None, language: str | None) -> str:
    start = record.date.start if record.date else None
    what = _LETTERS.get(record.kind, label(record.kind).capitalize())
    return ", ".join(p for p in (" ".join(str(w) for w in (what, town, start and start.year) if w), language) if p)


def _town(store: Store, record: Record, source: Source) -> str | None:
    """Of the record, else of a book that has only one."""
    if record.place is not None and record.place.place is None:
        return record.place.original
    places = (record.place.place,) if record.place is not None else source.places
    return store.get_as(Place, places[0]).current_name if len(places) == 1 and places[0] else None


def _doubts(text: str | None) -> list[str]:
    return list(dict.fromkeys(" ".join(m[0].split()) for m in _DOUBT.finditer(text or "")))


def _refuse_living(store: Store, project: Project, record: Record, text: str) -> None:
    """A forum is public for good: nothing of who may be living, and nothing so new that somebody in it may be."""
    watch = NameWatch.of(store, project.config)
    states = (IdentificationState.ACCEPTED, IdentificationState.PROPOSED)
    seen = [record.id, *([record.annotates] if record.annotates else [])]
    people = {
        PersonId(str(row[0]))
        for id in seen
        for row in store.conn.execute(
            """select i.person from identification i join persona p on p.id = i.persona
               where p.record = ? and i.state in (?, ?)""",
            (id, *states),
        ).fetchall()
    }
    bounds = record.date.bounds() if record.date else None
    latest = bounds.latest if bounds else None
    old = latest is not None and latest <= limits_of(project.config).born_by
    known = bounds is None and bool(people)  # undated, but the people in it are known to be dead
    if not (old or known) or people & watch.private or watch.find(text):
        raise RodokmenError(
            "living",
            f"{record.id} může mluvit o někom, kdo žije; na veřejné fórum nepatří.",
            "je-li zápis starý, doplň mu datum",
        )
