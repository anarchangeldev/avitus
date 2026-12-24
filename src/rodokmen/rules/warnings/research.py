"""Warnings about research: what was not written down, leads without a way on, privacy and checked records."""

import contextlib
import os
import zlib
from collections.abc import Callable, Collection, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter, ValidationError

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import LeadState, PathState, ReasoningState, SearchResult, SiteTextKey
from rodokmen.model.family import Article, Note, SiteText
from rodokmen.model.ids import AnyId, EntityId, PersonId, SearchId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.log import LogEntry, NetworkLog
from rodokmen.model.research import Lead, Reasoning, Search
from rodokmen.model.sources import Record
from rodokmen.model.text import Timestamp, mark_targets
from rodokmen.project import Project
from rodokmen.queries.resolve import resolve_id
from rodokmen.research.current import SEARCH_ENV, all_stored, current_search, stored_search
from rodokmen.rules.living_names import NameWatch
from rodokmen.rules.privacy import is_withheld
from rodokmen.rules.warnings.base import ResearchWarning, WarningRule, each
from rodokmen.storage.log import day_lines
from rodokmen.storage.store import Store
from rodokmen.write.media_file import file_identity, sha256_of

_ZONE = ZoneInfo("Europe/Prague")
_LOG_ENTRY: TypeAdapter[LogEntry] = TypeAdapter(LogEntry)
_MEDIA_FOLDERS = ("dokumenty", "vyzkum")
_STALE_DAYS = 30
_SESSION_DAYS = 2


# --- debt: what a search left unwritten ---------------------------------------------------------------------------


def _debt_open_search(store: Store, project: Project) -> Iterator[ResearchWarning]:
    """A search nobody works on, without a result and without a word on how to go on."""
    current = {_current(store, read, project.root) for read in (current_search, stored_search)}
    current |= {_current(store, lambda _, id=id: id, project.root) for id in _of_other_sessions(project.root)}
    for search in each(store, EntityKind.SEARCH, Search):
        if search.result is None and not search.next_step and search.id not in current:
            yield ResearchWarning(
                rule="debt_open_search",
                ids=(search.id,),
                message=f"{search.id} není uzavřené a neříká, jak pokračovat",
                hint=f'uzavři ho: {SEARCH_ENV}={search.id} rodokmen search end VÝSLEDEK --finding "…", '
                f"nebo doplň next_step: rodokmen edit {search.id}",
            )


def _of_other_sessions(root: Path) -> Iterator[SearchId]:
    """Set lately: a session that is gone leaves its file behind and its search is a debt."""
    since = clock.now().timestamp() - _SESSION_DAYS * 86400
    for path, id in all_stored(root):
        with contextlib.suppress(OSError):  # just ended
            if path.stat().st_mtime >= since:
                yield id


def _current(store: Store, read: Callable[[Path], SearchId | None], root: Path) -> EntityId | None:
    """The search meant now: the commands follow a merged ID."""
    try:
        id = read(root)
        return None if id is None else resolve_id(store, id).id
    except (RodokmenError, OSError, ValueError):  # a broken value names no search; the search commands report it
        return None


def _debt_no_coverage(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """An ended search that does not say what was gone through; where nothing could be read, there is nothing to say."""
    for search in each(store, EntityKind.SEARCH, Search):
        if search.result not in (None, SearchResult.UNAVAILABLE) and not search.coverage:
            yield ResearchWarning(
                rule="debt_no_coverage",
                ids=(search.id,),
                message=f"{search.id} je uzavřené bez pokrytí (co se prošlo a jak důkladně)",
                hint=f"rodokmen edit {search.id}",
            )


def _debt_log(_: Store, project: Project) -> Iterator[ResearchWarning]:
    """Requests to archives outside any search, only of yesterday and today: older ones are history."""
    today = clock.now().astimezone(_ZONE).date()
    count = sum(_requests_without_search(project.root, day) for day in (today - timedelta(days=1), today))
    if count:
        yield ResearchWarning(
            rule="debt_log",
            ids=(),
            message=f"dotazy na archivy mimo hledání (včera a dnes): {count}",
            hint='před hledáním v archivu: rodokmen search start "CÍL"',
        )


def _requests_without_search(root: Path, day: date) -> int:
    try:
        lines = day_lines(root, day)
    except (OSError, EOFError, zlib.error):  # unreadable; a day without a log has no lines
        return 0
    return sum(_is_request_without_search(line, day) for line in lines)


def _is_request_without_search(line: bytes, day: date) -> bool:
    try:
        entry = _LOG_ENTRY.validate_json(line)
    except ValidationError:  # broken, or just being appended
        return False
    if not isinstance(entry, NetworkLog) or entry.search is not None:
        return False
    return entry.at.astimezone(_ZONE).date() == day  # a packed month has all its days


def _debt_media(store: Store, project: Project) -> Iterator[ResearchWarning]:
    """A file among the research files that the database does not know, neither its path nor its content."""
    stored = list(each(store, EntityKind.MEDIA, MediaFile))
    known, contents = {m.path for m in stored}, {(m.size, m.sha256) for m in stored}
    sizes = {m.size for m in stored}
    files = list(_research_files(project.root))
    other_spelling = {file_identity(project.root / k) for k in known.difference(files)}
    for path in files:
        if path in known or file_identity(project.root / path) in other_spelling:
            continue
        if not _is_copy(project.root / path, sizes, contents):
            yield ResearchWarning(
                rule="debt_media",
                ids=(path,),
                message=f"soubor {path} není v databázi",
                hint="rodokmen media add",
            )


def _is_copy(file: Path, sizes: Collection[int], contents: Collection[tuple[int, str]]) -> bool:
    """Of a stored file: `media add` refuses it. Only a file as long as a stored one has to be read."""
    try:
        size = file.stat().st_size
        return size in sizes and (size, sha256_of(file)) in contents
    except OSError:  # unreadable
        return False


def _research_files(root: Path) -> Iterator[str]:
    """Paths relative to the project. Links are left out: their target is either listed itself, or outside."""
    for top in _MEDIA_FOLDERS:
        if (root / top).is_symlink():
            continue
        for folder, folders, names in os.walk(root / top):  # does not enter linked folders
            folders[:] = [f for f in folders if not f.startswith(".")]
            for name in names:
                file = Path(folder, name)
                if not name.startswith(".") and name != "README.md" and not file.is_symlink():
                    yield str(PurePosixPath(file.relative_to(root)))


# --- leads --------------------------------------------------------------------------------------------------------


def _lead_no_path(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A lead to follow that does not say how."""
    for lead in each(store, EntityKind.LEAD, Lead):
        if lead.state not in (LeadState.NEW, LeadState.IN_PROGRESS):
            continue
        if not any(p.state is PathState.OPEN for p in lead.paths):
            yield ResearchWarning(
                rule="lead_no_path",
                ids=(lead.id,),
                message=f"{lead.id} nemá žádnou otevřenou cestu",
                hint=f"přidej cestu (paths), nebo stopu uzavři: rodokmen edit {lead.id}",
            )


def _lead_stale(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A lead nobody has started to follow for a long time."""
    today = _day(clock.now())
    for lead in each(store, EntityKind.LEAD, Lead):
        if lead.state is not LeadState.NEW or lead.attribution.at is None:
            continue
        days = (today - _day(lead.attribution.at)).days
        if days > _STALE_DAYS:
            yield ResearchWarning(
                rule="lead_stale",
                ids=(lead.id,),
                message=f"{lead.id} je nová už {days} dní",
                hint=f"začni ji prověřovat, nebo ji odlož: rodokmen edit {lead.id}",
            )


def _lead_closed_unexplained(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A lead given up without a reason: neither its own, nor a valid reasoning about it."""
    valid = [r for r in each(store, EntityKind.REASONING, Reasoning) if r.state is ReasoningState.VALID]
    reasonings = {r.id for r in valid}
    explained = {id for r in valid for id in r.about}
    for lead in each(store, EntityKind.LEAD, Lead):
        if lead.state not in (LeadState.REJECTED, LeadState.PARKED) or lead.justification:
            continue
        if lead.id not in explained and lead.attribution.reasoning not in reasonings:
            yield ResearchWarning(
                rule="lead_closed_unexplained",
                ids=(lead.id,),
                message=f"{lead.id} je uzavřená ({label(lead.state)}) bez zdůvodnění i bez platné úvahy",
                hint=f"doplň justification: rodokmen edit {lead.id}",
            )


# --- privacy and checked records ----------------------------------------------------------------------------------


def _privacy_mark(store: Store, project: Project) -> Iterator[ResearchWarning]:
    """A text for the website, or the caption of a published file, that names a private person."""
    watch = NameWatch.of(store, project.config, skip_broken=True)
    for id, about, texts in _published(store):
        for who in dict.fromkeys(t for text in texts for t in mark_targets(text)):
            if who in watch.private:
                yield _names_private(id, who, "zmiňuje soukromou osobu")
        for who in about:
            if who in watch.private:
                yield _names_private(id, who, "je o soukromé osobě")
        # a person is said to be only a namesake when no text names them for certain
        named: dict[PersonId, bool] = {}
        for hit in (hit for text in texts for hit in watch.find(text)):
            named[hit.person] = named.get(hit.person, True) and hit.namesake
        for who, namesake in named.items():
            also = " (nebo někoho zemřelého, kdo se jmenuje podobně)" if namesake else ""
            yield _names_private(id, who, f"bez značky jmenuje soukromou osobu{also}")


def _names_private(id: str, who: EntityId, what: str) -> ResearchWarning:
    return ResearchWarning(
        rule="privacy_mark",
        ids=(id, who),
        message=f"{id} je na webu a {what} {who}",
        hint=f"rodokmen person show {who}; pak uprav text, nebo ho nezveřejňuj",
    )


def _published(store: Store) -> Iterator[tuple[str, tuple[AnyId, ...], list[str]]]:
    """What goes to the website: the key, whom a note is about and the texts."""
    for note in each(store, EntityKind.NOTE, Note):
        if note.public and not is_withheld(note):
            yield note.id, note.about, [note.text]
    for lead in each(store, EntityKind.LEAD, Lead):
        if lead.public:
            items = [text for item in lead.items for text in (item.text, item.note)]
            paths = [text for path in lead.paths for text in (path.text, path.benefit, path.note)]
            yield lead.id, (), _given(lead.title, lead.description, lead.justification, *items, *paths)
    for article in each(store, EntityKind.ARTICLE, Article):
        if article.public:
            yield article.id, (), _given(article.title, article.text, article.teaser)
    for key in SiteTextKey:
        text = _site_text(store, key)
        if text is not None:
            yield key.value, (), _given(text.title, *text.paragraphs, text.caption)
    for file in each(store, EntityKind.MEDIA, MediaFile):
        if file.publish and not is_withheld(file):
            yield file.id, (), _given(file.caption, file.found)


def _given(*texts: str | None) -> list[str]:
    return [text for text in texts if text]


def _site_text(store: Store, key: SiteTextKey) -> SiteText | None:
    try:
        return store.site_text(key)
    except RodokmenError:  # broken: the integrity rules report it
        return None


def _verified_changed(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A record changed after somebody checked it against the image."""
    for record in each(store, EntityKind.RECORD, Record):
        read = record.read_by.at if record.read_by is not None else None
        changed = record.attribution.changed
        if record.verified and read is not None and changed is not None and _later(changed, read):
            yield ResearchWarning(
                rule="verified_changed",
                ids=(record.id,),
                message=f"{record.id} se změnil až po ověření",
                hint=f"ověř ho znovu a do read_by.at dej dnešní datum (bez času): rodokmen edit {record.id}",
            )


def _later(a: Timestamp, b: Timestamp) -> bool:
    """By days unless both have a time."""
    if isinstance(a, datetime) and isinstance(b, datetime):
        return a > b
    return _day(a) > _day(b)


def _day(at: Timestamp) -> date:
    return at.astimezone(_ZONE).date() if isinstance(at, datetime) else at


RESEARCH_RULES: tuple[tuple[str, WarningRule], ...] = (
    ("debt_open_search", _debt_open_search),
    ("debt_no_coverage", _debt_no_coverage),
    ("debt_log", _debt_log),
    ("debt_media", _debt_media),
    ("lead_no_path", _lead_no_path),
    ("lead_stale", _lead_stale),
    ("lead_closed_unexplained", _lead_closed_unexplained),
    ("privacy_mark", _privacy_mark),
    ("verified_changed", _verified_changed),
)
