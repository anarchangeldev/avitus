"""rodokmen media add: store a file of the project (the former `hledani.py soubor`)."""

from pathlib import Path

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import Agent, MediaId, SearchId
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.media import store_media


class MediaAddOutput(Output):
    media: MediaId
    path: str
    search: SearchId | None  # the running search that got the file
    note: str | None = None  # the file is stored, but something after that failed

    def as_text(self) -> str:
        where = f"přidán k hledání {self.search}" if self.search else "bez hledání"
        return with_note(f"Soubor {self.media} uložen ({self.path}), {where}.", self.note)


def run_media_add(
    start: Path,
    path: Path,
    kind: MediaKind,
    *,
    found: str | None = None,
    derived_from: str | None = None,
    publish: bool = False,
    search: str | None = None,
    by: str = "claude",
) -> MediaAddOutput:
    """A relative `path` is relative to `start`, not to the root of the project."""
    with Store.open(load_project(start)) as store:
        added = store_media(
            store,
            (start / path).absolute(),
            kind,
            found=found,
            why=None,
            derived_from=None if derived_from is None else _media_id(derived_from),
            region=None,
            publish=publish,
            by=Agent(by),
            now=clock.now(),
            search_id=None if search is None else _search_id(search),
        )
    return MediaAddOutput(media=added.media, path=added.path, search=added.search, note=added.note)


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
