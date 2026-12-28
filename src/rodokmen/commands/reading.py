"""rodokmen reading: what was read on a picture of an archive, kept so that nobody has to read it twice.

One file per picture, prepisy/<portal>/<volume>/<frame>.json. A reading is text, not evidence: people and facts come
from records (`rodokmen write`), whose transcripts are shown and exported here too.
"""

import json
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, Field, ValidationError, model_validator

from rodokmen import clock
from rodokmen.archives.base import safe_name
from rodokmen.commands.archive import (
    ImageOutput,
    canonical_portal,
    record_image,
    run_archive_image,
    run_archive_link,
)
from rodokmen.commands.download import recorder_for
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.media import replace_file
from rodokmen.model.base import FilePath, Frozen, evolve
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Record
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.storage.lock import write_lock
from rodokmen.storage.store import Store

FOLDER: Final = "prepisy"
DEFAULT_OUT: Final = Path("pracovni", "prepisy.json")
_PROTECTED_YEARS: Final = 110  # younger entries may be about living people

type Text = Annotated[str, Field(min_length=1)]


class ReadingInput(Frozen):
    original: Text | None = None
    czech: Text | None = None
    note: Text | None = None

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if self.original is None and self.czech is None:
            raise ValueError("chybí original i czech")
        return self


class Reading(ReadingInput):
    portal: str
    volume: str
    frame: int
    part: Text | None = None  # None = everything on the picture
    year: int  # the youngest entry
    by: str
    at: AwareDatetime

    def as_text(self) -> str:
        head = f"Snímek {self.frame}, {self.part or 'celý'} (rok {self.year}, četl {self.by} {self.at:%Y-%m-%d})"
        return "\n".join([head, *_texts(self.original, self.czech, self.note)])


class RecordText(Frozen):
    """The transcript of one entry that is already a record of the project."""

    record: str
    title: str | None
    url: str | None
    year: int | None
    original: str | None
    czech: str | None

    def as_text(self) -> str:
        return "\n".join([f"Zápis {self.record} {self.title or ''}".rstrip(), *_texts(self.original, self.czech)])


class ReadingsOutput(Output):
    readings: tuple[Reading, ...]
    records: tuple[RecordText, ...] = ()
    notes: tuple[str, ...] = ()

    def as_text(self) -> str:
        blocks = [item.as_text() for item in (*self.readings, *self.records)]
        return "\n\n".join([*blocks, *self.notes]) or "Nic přečteného tu není."


class ReadingAddOutput(Output):
    path: PurePosixPath
    replaced: bool

    def as_text(self) -> str:
        return f"Přepis {'nahrazen' if self.replaced else 'uložen'}: {self.path}"


class ReadingExportOutput(Output):
    out: FilePath
    readings: int
    records: int
    withheld: int

    def as_text(self) -> str:
        lines = [f"{self.out}: přepisů snímků {self.readings}, přepisů zápisů {self.records}"]
        if self.withheld:
            lines.append(f"Vynecháno kvůli možným žijícím nebo neznámému roku: {self.withheld}")
        return "\n".join(lines)


def run_reading_add(
    start: Path,
    portal: str,
    volume: str,
    frame: int,
    text: str | bytes,
    *,
    year: int,
    part: str | None = None,
    replace: bool = False,
    by: str = "claude",
) -> ReadingAddOutput:
    root = load_project(start).root
    name = canonical_portal(start, portal)
    try:
        given = ReadingInput.model_validate_json(text)
        reading = Reading(
            **given.model_dump(), portal=name, volume=volume, frame=frame, part=part, year=year, by=by, at=clock.now()
        )
    except ValidationError as exc:
        reason = "; ".join(error["msg"] for error in exc.errors())
        raise RodokmenError(
            "invalid_input", f"Přepis nemá správný tvar: {reason}", 'Tvar: {"original": "…", "czech": "…", "note": "…"}'
        ) from exc
    path = _file(root, name, volume, frame)
    with write_lock(root):
        stored = _load(path)
        others = tuple(r for r in stored if r.part != part)
        if len(others) < len(stored) and not replace:
            raise RodokmenError(
                "already_read", f"Snímek {frame}, {part or 'celý'}, už přepis má.", "opravený přepis zapiš s --replace"
            )
        data = [r.model_dump(mode="json", exclude_none=True) for r in (*others, reading)]
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_file(path, lambda file: file.write(_json(data)), overwrite=True)
    return ReadingAddOutput(path=PurePosixPath(path.relative_to(root)), replaced=len(others) < len(stored))


def run_reading_show(start: Path, portal: str, volume: str, frame: int | None = None) -> ReadingsOutput:
    """Of one picture, or of the whole volume (then without the records)."""
    root = load_project(start).root
    name = canonical_portal(start, portal)
    if frame is not None:
        return ReadingsOutput(
            readings=_load(_file(root, name, volume, frame)), records=_records_of(start, name, volume, frame)
        )
    found = [r for path in _file(root, name, volume, 0).parent.glob("*.json") for r in _load(path)]
    return ReadingsOutput(readings=tuple(sorted(found, key=lambda r: (r.frame, r.part or ""))))


def run_reading_export(start: Path, out: Path | None = None) -> ReadingExportOutput:
    root = load_project(start).root
    target = start / out if out is not None else root / DEFAULT_OUT
    newest = clock.local(clock.now()).year - _PROTECTED_YEARS
    readings = [r for path in sorted((root / FOLDER).glob("*/*/*.json")) for r in _load(path)]
    records = [r for r in _record_texts(start) if r.url is not None]
    open_readings = [r for r in readings if r.year < newest]
    open_records = [r for r in records if r.year is not None and r.year < newest]
    data = {
        "readings": [r.model_dump(mode="json", exclude_none=True) for r in open_readings],
        "records": [r.model_dump(mode="json", exclude_none=True) for r in open_records],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    replace_file(target, lambda file: file.write(_json(data)), overwrite=True)
    return ReadingExportOutput(
        out=target,
        readings=len(open_readings),
        records=len(open_records),
        withheld=len(readings) + len(records) - len(open_readings) - len(open_records),
    )


def run_archive_look(
    start: Path,
    portal: str,
    volume: str,
    frame: int,
    *,
    fresh: bool = False,
    level: int = 1,
    box: str | None = None,
    overview: bool = False,
    out: Path | None = None,
    search: str | None = None,
    found: str | None = None,
) -> ImageOutput | ReadingsOutput:
    """The picture, or the reading of the whole of it when there is one and nobody asks for a fresh picture. A picture
    saved to `vyzkum/` is written down."""
    recorder = recorder_for(start, out, search=search, found=found, preview=overview)
    known = _known(start, portal, volume, frame)
    if not fresh and any(r.part is None for r in known.readings):
        return evolve(known, notes=("Snímek už je přečtený, nic se nestahovalo. Obrázek dá --fresh.",))
    image = run_archive_image(start, portal, volume, frame, level=level, box=box, overview=overview, out=out)
    if recorder is not None:
        image = record_image(recorder, start, portal, volume, frame, image, cut=box is not None)
    if not known.readings and not known.records:
        return image
    parts = [r.part or "celý" for r in known.readings] + [f"zápis {r.record}" for r in known.records]
    note = f"z tohoto snímku už je přečteno: {', '.join(parts)} (rodokmen reading show)"
    return evolve(image, notes=(*image.notes, note))


def _known(start: Path, portal: str, volume: str, frame: int) -> ReadingsOutput:
    try:
        return run_reading_show(start, portal, volume, frame)
    except RodokmenError as exc:
        if exc.code == "project_not_found":  # the archives work without a project too
            return ReadingsOutput(readings=())
        raise


def _file(root: Path, portal: str, volume: str, frame: int) -> Path:
    return root / FOLDER / safe_name(portal) / safe_name(volume) / f"{frame}.json"


def _load(path: Path) -> tuple[Reading, ...]:
    if not path.is_file():
        return ()
    try:
        return tuple(Reading.model_validate(item) for item in json.loads(path.read_text(encoding="utf-8")))
    except (ValueError, TypeError) as exc:
        raise RodokmenError("reading_invalid", f"{path} není platný přepis.", "vrať soubor z gitu") from exc


def _records_of(start: Path, portal: str, volume: str, frame: int) -> tuple[RecordText, ...]:
    try:
        url = run_archive_link(start, portal, volume, frame).url
    except RodokmenError:  # no link without a stored description of the volume, or none to a single frame
        return ()
    return tuple(r for r in _record_texts(start) if r.url == url)


def _record_texts(start: Path) -> Iterator[RecordText]:
    with Store.open(load_project(start)) as store:
        for record in store.iter(EntityKind.RECORD):
            if isinstance(record, Record) and (text := record.transcript) and (text.original or text.czech):
                began = record.date.start if record.date else None
                yield RecordText(
                    record=str(record.id),
                    title=record.title,
                    url=record.url,
                    year=began.year if began else None,
                    original=text.original,
                    czech=text.czech,
                )


def _texts(original: str | None, czech: str | None, note: str | None = None) -> list[str]:
    named = (("Originál", original), ("Česky", czech), ("Pozn.", note))
    return [f"{name}: {text}" for name, text in named if text]


def _json(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
