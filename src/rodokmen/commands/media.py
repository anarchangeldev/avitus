"""rodokmen media add: store a file of the project (the former `hledani.py soubor`)."""

from collections.abc import Sequence
from pathlib import Path

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import Agent, MediaId, SearchId
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.media import store_media
from rodokmen.write.media_list import ListedScan, Skipped, plan_listed, store_listed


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
    origin: str | None = None,
    disk_only: bool = False,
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
            origin=origin,
            disk_only=disk_only,
        )
    return MediaAddOutput(media=added.media, path=added.path, search=added.search, note=added.note)


class ListedOutput(Output):
    count: int  # of the scans to store, or stored
    size: int
    written: bool
    media: tuple[MediaId, ...] = ()
    scans: tuple[ListedScan, ...]
    skipped: tuple[Skipped, ...]

    def as_text(self) -> str:
        done = "Zapsané snímky" if self.written else "Nanečisto, k zapsání (--write)"
        lines = [f"{done}: {self.count} ({self.size / 1000**2:.0f} MB)"]
        lines += [f"- {s.path}: {s.found}, {s.origin}" for s in self.scans]
        if self.skipped:
            lines += [f"Vynechané: {len(self.skipped)}", *(f"- {s.what}: {s.why}" for s in self.skipped)]
        return "\n".join(lines)


def run_media_add_listed(start: Path, readmes: Sequence[Path], *, write: bool, by: str = "claude") -> ListedOutput:
    """Relative paths are relative to `start`."""
    with Store.open(load_project(start)) as store:
        plan = plan_listed(store, [(start / path).absolute() for path in readmes])
        media = store_listed(store, plan, Agent(by), clock.now()) if write else ()
    size = sum(s.size for s in plan.scans)
    return ListedOutput(
        count=len(plan.scans), size=size, written=write, media=media, scans=plan.scans, skipped=plan.skipped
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
