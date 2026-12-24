"""What a work session starts with: the state of the research on one screen.

It reads a damaged database too: what cannot be read is left out, silently. The number of broken rules tells of
broken content (as `check` does), not of a file made unreadable after it was indexed."""

import contextlib
from collections import Counter
from collections.abc import Callable
from typing import Final

from pydantic import Field

from rodokmen.errors import RodokmenError
from rodokmen.git import recent_commits
from rodokmen.labels import label
from rodokmen.model.base import evolve
from rodokmen.model.enums import QuestionState, RequestState
from rodokmen.model.family import Contribution, FamilyQuestion
from rodokmen.model.ids import PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import ArchiveRequest, Search
from rodokmen.model.text import mark_targets, replace_marks
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.facts import display_name
from rodokmen.queries.next import NextPath, next_paths, open_leads
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import Clipped, LeadRef, SearchLine, ShortText, clip, cut, lead_ref, search_line
from rodokmen.research.current import SEARCH_ENV, current_path, env_search, stored_search
from rodokmen.rules.warnings import check_warnings
from rodokmen.rules.warnings.base import ReadOnce, column, each, find
from rodokmen.storage.layout import DATA_DIR
from rodokmen.storage.store import Store

_NEXT_LIMIT: Final = 5
_COMMITS: Final = 5
_COUNTED: Final = (  # key of `counts`, its Czech name, the kind
    ("persons", "osoby", EntityKind.PERSON),
    ("facts", "fakty", EntityKind.FACT),
    ("records", "zápisy", EntityKind.RECORD),
    ("personas", "persony", EntityKind.PERSONA),
    ("sources", "zdroje", EntityKind.SOURCE),
    ("searches", "hledání", EntityKind.SEARCH),
    ("leads", "stopy", EntityKind.LEAD),
)


class StatusOutput(Output):
    project: str
    counts: dict[str, int]
    active_search: SearchLine | None
    open_searches: Clipped[SearchLine]  # running ones, the active one too
    leads: Clipped[LeadRef]  # new and running ones
    next: Clipped[NextPath]  # the paths to take now
    questions_open: int
    contributions_new: int  # neither processed nor put aside
    requests: dict[str, int]  # by state; a state without a request is left out
    integrity: int  # number of violations
    warnings: dict[str, int]  # by rule
    recent: tuple[ShortText, ...]  # the last commits of the data
    note: str | None = None  # why the current search is not active
    names: dict[str, str] = Field(default={}, exclude=True)  # of the persons marked in the titles, only for the text

    def as_text(self) -> str:
        counts = ", ".join(f"{name} {self.counts[key]}" for key, name, _ in _COUNTED)
        lines = [f"{self.project}: {counts}"]
        active = self.active_search
        lines.append(f"Aktuální hledání: {_search(active)}" if active else "Žádné aktuální hledání.")
        if self.note:
            lines.append(self.note)
        lines += _section("Otevřená hledání:", [_search(s) for s in self.open_searches.items], self.open_searches.more)
        leads = [f"{x.id} ({label(x.state)}) {_named(x.title, self.names)}" for x in self.leads.items]
        lines += _section("Stopy:", leads, self.leads.more)
        paths = [f"{p.lead.id}: {p.text}" for p in self.next.items]
        lines += _section("Na řadě:", paths, self.next.more)
        lines.append(f"Otevřené otázky: {self.questions_open}, nové příspěvky: {self.contributions_new}")
        if self.requests:
            requests = {label(RequestState(state)): n for state, n in self.requests.items()}
            lines.append(f"Žádosti: {_numbers(requests)}")
        broken = f"Integrita porušena ({self.integrity}×): rodokmen check"
        lines.append(broken if self.integrity else "Integrita v pořádku.")
        if self.warnings:
            lines.append(f"Upozornění: {_numbers(self.warnings)}")
        lines += _section("Poslední změny dat:", list(self.recent), 0)
        return "\n".join(lines)


def status(store: Store, project: Project, limit: int | None) -> StatusOutput:
    """`limit`: of the lists (of the next paths at most five); None (`--detail`) keeps all, with whole texts."""
    recent = recent_commits(project.root, DATA_DIR, _COMMITS)  # git first: a reader keeps writers waiting
    short: Callable[[str], str] = str if limit is None else cut
    reads = ReadOnce(project, store.conn)
    with reads.read():
        by_kind = dict(reads.conn.execute("select kind, count(distinct id) from entity group by kind"))
        running = column(reads, "select id from search where result is null")
        searches = [search_line(reads, s.id) for i in running if (s := find(reads, Search, i))]
        leads = [lead_ref(reads, lead.id) for lead in open_leads(reads)]
        paths = next_paths(reads, None, None if limit is None else min(limit, _NEXT_LIMIT)).ready
        states = Counter(r.state for r in each(reads, EntityKind.ARCHIVE_REQUEST, ArchiveRequest))
        active, note = _active_search(reads)
        shown = clip([_short_lead(x, short) for x in leads], limit)
        return StatusOutput(
            project=project.config.name,
            counts={key: by_kind.get(kind.value, 0) for key, _, kind in _COUNTED},
            active_search=_short_search(active, short) if active else None,
            open_searches=clip([_short_search(s, short) for s in searches], limit),
            leads=shown,
            next=Clipped(items=tuple(_short_path(p, short) for p in paths.items), more=paths.more),
            questions_open=sum(
                q.state is QuestionState.OPEN for q in each(reads, EntityKind.FAMILY_QUESTION, FamilyQuestion)
            ),
            contributions_new=sum(
                not (c.processed or c.not_relevant) for c in each(reads, EntityKind.CONTRIBUTION, Contribution)
            ),
            requests={state.value: states[state] for state in RequestState if states[state]},
            integrity=len(reads.integrity()),
            warnings=dict(Counter(w.rule for w in check_warnings(reads, project))),
            recent=recent,
            note=note,
            names=_names(reads, [x.title for x in shown.items]),
        )


def _names(store: Store, texts: list[str]) -> dict[str, str]:
    """Of the persons marked in `texts`, by the ID as written; one that cannot be read is left out."""
    found: dict[str, str] = {}
    for id in (target for text in texts for target in mark_targets(text)):
        with contextlib.suppress(RodokmenError):
            if isinstance(now := resolve_id(store, id).id, PersonId):
                found[id] = display_name(store, now)
    return found


def _named(text: str, names: dict[str, str]) -> str:
    """The marks as words: their own text, else the name; what has neither stays an ID."""
    return replace_marks(text, lambda id, own, _: own or names.get(id, str(id)))


def _active_search(store: Store) -> tuple[SearchLine | None, str | None]:
    """The current search while it runs; else, when something names one, a note why and what to do."""
    try:
        from_env = env_search()
        id = from_env or stored_search(store.root)
    except RodokmenError as err:
        return None, f"Aktuální hledání je rozbité: {cut(err.message)}; {err.hint}."
    except (OSError, ValueError) as err:
        problem = cut(f"{current_path()} nejde přečíst ({err})")
        return None, f"Aktuální hledání je rozbité: {problem}; smaž {current_path()}."
    if id is None:
        return None, None
    with contextlib.suppress(RodokmenError):  # not there: the note below says so
        id = resolve_id(store, id).id  # it may have been merged meanwhile
    search = find(store, Search, id)
    if search is not None and search.result is None:
        return search_line(store, search.id), None
    what = "v databázi není nebo nejde přečíst" if search is None else "už skončilo"
    remedy = f"zruš {SEARCH_ENV}" if from_env else 'začni nové: rodokmen search start "CÍL"'
    return None, f"Aktuální hledání {id} {what}; {remedy}."


def _short_search(line: SearchLine, short: Callable[[str], str]) -> SearchLine:
    return evolve(line, goal=short(line.goal))


def _short_lead(ref: LeadRef, short: Callable[[str], str]) -> LeadRef:
    return evolve(ref, title=short(ref.title))


def _short_path(line: NextPath, short: Callable[[str], str]) -> NextPath:
    return evolve(line, text=short(line.text), lead=_short_lead(line.lead, short))


def _search(line: SearchLine) -> str:
    return f"{line.id} {line.goal} (od {line.started:%Y-%m-%d}, pokrytí: {line.coverage})"


def _numbers(numbers: dict[str, int]) -> str:
    return ", ".join(f"{name} {n}" for name, n in numbers.items())


def _section(title: str, items: list[str], more: int) -> list[str]:
    if not items and not more:
        return []
    rest = [f"… a {more} další (--detail)"] if more else []
    return [title, *(f"- {item}" for item in items), *rest]
