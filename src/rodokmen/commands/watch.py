"""rodokmen watch: searches of the archive portals repeated from time to time, to learn of newly published books.

The file keeps what each search has found so far. A check reports only what is new since then, once. A portal whose
search does not tell the number of scans (ARON) shows a new volume, not new scans of a volume it already listed.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import AwareDatetime, TypeAdapter, ValidationError

from rodokmen import clock as wall_clock
from rodokmen.archives.base import VolumeHit
from rodokmen.commands.archive import canonical_portal, run_archive_search
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.media import replace_file
from rodokmen.model.base import Frozen, evolve
from rodokmen.net.brake import Stopped
from rodokmen.net.clock import Clock
from rodokmen.net.http import Transport
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.storage.lock import write_lock
from rodokmen.storage.store import Store

FILE: Final = "hlidane.json"


class Watch(Frozen):
    portal: str
    query: str
    related: tuple[str, ...] = ()  # the request, lead or person that waits for the book
    known: dict[str, int | None]  # volume → number of scans, when the portal tells it
    checked: AwareDatetime

    @property
    def key(self) -> tuple[str, str]:
        return self.portal, self.query


_WATCHES: Final = TypeAdapter(tuple[Watch, ...])


class WatchOutput(Output):
    portal: str
    query: str
    known: int

    def as_text(self) -> str:
        return f"Hlídá se {self.portal} „{self.query}“, teď je tam svazků: {self.known}."


class RemovedOutput(Output):
    removed: str

    def as_text(self) -> str:
        return f"Už se nehlídá: {self.removed}"


class News(Frozen):
    portal: str
    query: str
    related: tuple[str, ...]
    volumes: tuple[VolumeHit, ...]


class Trouble(Frozen):
    portal: str
    query: str
    message: str


class WatchCheckOutput(Output):
    checked: int
    news: tuple[News, ...]
    troubles: tuple[Trouble, ...]

    def as_text(self) -> str:
        lines: list[str] = []
        for one in self.news:
            waiting = f" (čeká {', '.join(one.related)})" if one.related else ""
            lines.append(f"NOVÉ {one.portal} „{one.query}“{waiting}:")
            lines += [f"  {v.id}  {v.title}{f', snímků: {v.frames}' if v.frames else ''}" for v in one.volumes]
        lines += [f"POZOR {t.portal} „{t.query}“: {t.message}" for t in self.troubles]
        if not self.news:
            lines.append("Nic nového.")
        return "\n".join([*lines, f"Zkontrolováno: {self.checked}"])


def run_watch_add(
    start: Path,
    portal: str,
    query: str,
    related: Sequence[str],
    *,
    clock: Clock | None = None,
    transport: Transport | None = None,
) -> WatchOutput:
    project = load_project(start)
    name = canonical_portal(start, portal)
    with Store.open(project) as store, store.read():
        ids = tuple(str(resolve_id(store, text).id) for text in related)
    if any(w.key == (name, query) for w in _load(project.root)):
        raise _twice(name, query)
    found = run_archive_search(start, portal, query, [], clock=clock, transport=transport)
    if not found.complete:  # what is missing now would be news later
        raise RodokmenError(
            "incomplete", f"Seznam je neúplný: {'; '.join(found.notes)}", "zužuj dotaz, nebo to zkus později"
        )
    watch = Watch(portal=name, query=query, related=ids, known=_known(found.hits), checked=wall_clock.now())
    with write_lock(project.root):
        stored = _load(project.root)
        if any(w.key == watch.key for w in stored):
            raise _twice(name, query)
        _save(project.root, (*stored, watch))
    return WatchOutput(portal=name, query=query, known=len(watch.known))


def run_watch_remove(start: Path, portal: str, query: str) -> RemovedOutput:
    root, name = load_project(start).root, canonical_portal(start, portal)
    with write_lock(root):
        stored = _load(root)
        kept = tuple(w for w in stored if w.key != (name, query))
        if len(kept) == len(stored):
            asked = ", ".join(f"{w.portal} „{w.query}“" for w in stored) or "nic"
            raise RodokmenError("not_found", f"{name} „{query}“ se nehlídá.", f"hlídá se: {asked}")
        _save(root, kept)
    return RemovedOutput(removed=f"{name} „{query}“")


def run_watch_check(start: Path, *, clock: Clock | None = None, transport: Transport | None = None) -> WatchCheckOutput:
    """Asks for every watch; one that fails does not stop the others, only when all fail, the first error is raised."""
    root = load_project(start).root
    news: list[News] = []
    troubles: list[Trouble] = []
    errors: list[RodokmenError | Stopped] = []
    watches = _load(root)
    for watch in watches:
        try:
            found = run_archive_search(start, watch.portal, watch.query, [], clock=clock, transport=transport)
        except (RodokmenError, Stopped) as exc:
            errors.append(exc)
            troubles.append(Trouble(portal=watch.portal, query=watch.query, message=exc.message))
            continue
        if not found.complete:
            message = "; ".join(found.notes)
            troubles.append(Trouble(portal=watch.portal, query=watch.query, message=message))
        if volumes := tuple(hit for hit in found.hits if _is_news(watch, hit)):
            news.append(News(portal=watch.portal, query=watch.query, related=watch.related, volumes=volumes))
        # a volume missing now stays known: it may be an outage of the portal
        _update(root, evolve(watch, known=watch.known | _known(found.hits), checked=wall_clock.now()))
    if errors and len(errors) == len(watches):
        raise errors[0]
    return WatchCheckOutput(checked=len(watches) - len(errors), news=tuple(news), troubles=tuple(troubles))


def _is_news(watch: Watch, hit: VolumeHit) -> bool:
    return hit.id not in watch.known or (watch.known[hit.id] == 0 and bool(hit.frames))


def _known(hits: Sequence[VolumeHit]) -> dict[str, int | None]:
    return {hit.id: hit.frames for hit in hits}


def _twice(portal: str, query: str) -> RodokmenError:
    return RodokmenError("exists", f"{portal} „{query}“ už se hlídá.", "rodokmen watch check")


def _update(root: Path, watch: Watch) -> None:
    with write_lock(root):
        _save(root, tuple(watch if w.key == watch.key else w for w in _load(root)))


def _load(root: Path) -> tuple[Watch, ...]:
    try:
        return _WATCHES.validate_json((root / FILE).read_bytes())
    except FileNotFoundError:
        return ()
    except (OSError, ValidationError) as exc:
        raise RodokmenError("watches_invalid", f"{FILE} nejde přečíst: {exc}", "vrať ho z gitu, nebo oprav") from exc


def _save(root: Path, watches: tuple[Watch, ...]) -> None:
    data = json.dumps(_WATCHES.dump_python(watches, mode="json"), ensure_ascii=False, indent=1) + "\n"
    replace_file(root / FILE, lambda file: file.write(data.encode()), overwrite=True)
