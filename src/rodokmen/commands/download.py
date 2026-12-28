"""Writing down a scan by the command that downloaded it: what is saved to `vyzkum/` is evidence of a search.

A look (`pracovni/`, an overview, anything outside the project) is never written down."""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import Agent, MediaId, SearchId
from rodokmen.model.research import Search
from rodokmen.project import Project, load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.research.current import env_search, in_session, stored_search
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.media import NewMedia, record_download

RESEARCH: Final = "vyzkum"


class Recorded(Frozen):
    media: MediaId
    path: str  # of the record: the same picture may be stored under another name already
    search: SearchId | None
    note: str | None = None

    def as_text(self) -> str:
        where = f"k hledání {self.search}" if self.search else "bez hledání (dá se určit volbou --search hl-…)"
        return "\n".join([f"Zapsáno jako {self.media} ({self.path}), {where}.", *([self.note] if self.note else [])])


@dataclass(frozen=True)
class Recorder:
    """Where the scans of one command go. The search is decided before the first download: the current one may change
    while a long queue runs."""

    project: Project
    start: Path
    search: SearchId | None
    found: str | None

    def record(self, path: Path, origin: str | None, *, cut: bool = False, overwritten: bool = True) -> Recorded | str:
        """What was written, or why nothing was: the picture is on the disk either way, so it is no error."""
        if origin is None and not cut:
            return (
                f"{path} se nezapsal, archiv k němu nedává odkaz: "
                f"rodokmen media add {path} --kind scan --disk-only --origin ODKAZ"
            )
        new = NewMedia(
            path=(self.start / path).absolute(),
            kind=MediaKind.CROP if cut else MediaKind.SCAN,
            found=self.found,
            origin=origin,
            disk_only=not cut,
        )
        try:
            with Store.open(self.project) as store:
                added = record_download(
                    store, new, by=Agent("claude"), now=clock.now(), search_id=self.search, overwritten=overwritten
                )
        except (RodokmenError, OSError) as exc:
            said = f"{exc.message} {exc.hint or ''}".strip() if isinstance(exc, RodokmenError) else str(exc)
            return f"{path} je na disku, ale nezapsal se: {said}"
        return Recorded(media=added.media, path=added.path, search=added.search, note=added.note)


def recorder_for(
    start: Path | None, out: Path | None, *, search: str | None, found: str | None, preview: bool = False
) -> Recorder | None:
    """None when the picture is only a look; then `search` and `found` would be lost, which is refused."""
    project = None if start is None or out is None or preview else _project(start)
    if start is None or out is None or project is None or not _in_research(project.root, start / out):
        if search is not None or found is not None:
            raise RodokmenError(
                "usage",
                "--search a --found patří jen ke snímku, který se zapíše.",
                f"Zapisuje se celý snímek nebo výřez uložený přes --out do {RESEARCH}/, náhled ne.",
            )
        return None
    with Store.open(project) as store, store.read():
        return Recorder(project, start, _search(store, search), found)


def _project(start: Path) -> Project | None:
    try:
        return load_project(start)
    except RodokmenError:  # the archives work without a project, and with a broken one
        return None


def _in_research(root: Path, path: Path) -> bool:
    target, base = path.resolve(), root.resolve()
    return target.is_relative_to(base) and target.relative_to(base).parts[0].casefold() == RESEARCH


def _search(store: Store, named: str | None) -> SearchId | None:
    """The search asked for, or that of the environment, also an ended one; else the running one of this session.
    The current search that everybody without a session shares may be somebody else's."""
    asked = _search_id(named) if named is not None else env_search()
    if asked is not None:
        return SearchId(resolve_id(store, asked).id)
    own = stored_search(store.root) if in_session() else None
    try:
        current = None if own is None else store.get(resolve_id(store, own).id)
    except RodokmenError:  # it is gone
        return None
    return current.id if isinstance(current, Search) and current.result is None else None


def _search_id(text: str) -> SearchId:
    try:
        return SearchId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(SearchId)) from exc
