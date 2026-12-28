"""rodokmen media add: store a file of the project (the former `hledani.py soubor`)."""

from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

from pydantic import Field, JsonValue, TypeAdapter, ValidationError

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import Agent, MediaId, SearchId
from rodokmen.model.text import Url
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.json_input import BadJson, parse_json
from rodokmen.write.media import NewMedia, store_files
from rodokmen.write.problems import describe_errors


class MediaAddOutput(Output):
    media: MediaId
    path: str
    search: SearchId | None  # the running search that got the file
    note: str | None = None  # the file is stored, but something after that failed

    def as_text(self) -> str:
        where = f"přidán k hledání {self.search}" if self.search else "bez hledání"
        return with_note(f"Soubor {self.media} uložen ({self.path}), {where}.", self.note)


class MediaAddManyOutput(Output):
    files: tuple[MediaAddOutput, ...]
    search: SearchId | None
    note: str | None = None

    def as_text(self) -> str:
        where = f"přidány k hledání {self.search}" if self.search else "bez hledání"
        lines = [f"Souborů uloženo: {len(self.files)}, {where}.", *(f"- {f.media}: {f.path}" for f in self.files)]
        return with_note("\n".join(lines), self.note)


class MediaOptions(Frozen):
    """What `media add` may say of a file; None = not said."""

    kind: MediaKind | None = None
    found: str | None = None
    derived_from: MediaId | None = None
    publish: bool | None = None
    origin: Url | None = None
    disk_only: bool | None = None


class ListedFile(MediaOptions):
    """One file of `--list`: what it says goes before the common options."""

    path: Annotated[str, Field(min_length=1)]


_LIST: TypeAdapter[tuple[ListedFile, ...]] = TypeAdapter(tuple[ListedFile, ...])


def run_media_add(
    start: Path,
    paths: Sequence[Path],
    common: MediaOptions,
    *,
    listed: bytes | None = None,
    search: str | None = None,
    by: str = "claude",
) -> MediaAddOutput | MediaAddManyOutput:
    """All the files, or none. Relative paths are relative to `start`, not to the root of the project."""
    own = () if listed is None else _listed(listed)
    named = {(start / f.path).absolute() for f in own}
    files = [*(ListedFile(path=str(p)) for p in paths if (start / p).absolute() not in named), *own]
    if not files:
        raise RodokmenError("usage", "Chybí soubor.", "zadej CESTU, i víc, nebo --list SOUBOR.json")
    new = [_new(start, f, common) for f in files]
    with Store.open(load_project(start)) as store:
        added = store_files(
            store, new, by=Agent(by), now=clock.now(), search_id=None if search is None else _search_id(search)
        )
    if listed is None and len(added) == 1:
        [one] = added
        return MediaAddOutput(media=one.media, path=one.path, search=one.search, note=one.note)
    return MediaAddManyOutput(
        files=tuple(MediaAddOutput(media=a.media, path=a.path, search=a.search) for a in added),
        search=added[0].search,
        note=added[0].note,
    )


def media_options(
    kind: MediaKind | None,
    found: str | None,
    derived_from: str | None,
    publish: bool,
    origin: str | None,
    disk_only: bool,
) -> MediaOptions:
    """The common options as they came from the command line."""
    parent = None if derived_from is None else _media_id(derived_from)
    try:
        return MediaOptions(
            kind=kind, found=found, derived_from=parent, publish=publish, origin=origin, disk_only=disk_only
        )
    except ValidationError as exc:
        raise RodokmenError("usage", f"--origin {origin} není odkaz.", "zadej celou adresu https://…") from exc


def _new(start: Path, file: ListedFile, common: MediaOptions) -> NewMedia:
    said = common.model_dump() | file.model_dump(exclude_none=True)
    if said["kind"] is None:
        raise RodokmenError("usage", f"{file.path}: chybí druh souboru.", "--kind DRUH, nebo kind v seznamu")
    return NewMedia.model_validate(said | {"path": (start / file.path).absolute()})


def _listed(data: bytes) -> tuple[ListedFile, ...]:
    raw: JsonValue = None
    try:
        raw = parse_json(data)
        return _LIST.validate_python(raw)
    except BadJson as exc:
        problem = str(exc)
    except ValidationError as exc:
        problem = "; ".join(describe_errors(exc, raw))
    raise RodokmenError(
        "bad_list", f"Seznam souborů nesedí: {problem}", 'tvar: [{"path": "…", "kind": "scan", "found": "…"}, …]'
    )


def _search_id(text: str) -> SearchId:
    try:
        return SearchId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(SearchId)) from exc


def _media_id(text: str) -> MediaId:
    try:
        return MediaId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(MediaId)) from exc
