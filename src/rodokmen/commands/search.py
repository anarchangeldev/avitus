"""rodokmen search …: the life of a search and what has been searched already.

The output of every command stays within `BUDGET` characters of JSON; `--detail` prints everything."""

from collections.abc import Callable, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import Field

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.base import evolve
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import RecordKind, SearchResult, Thoroughness
from rodokmen.model.ids import Agent, EntityId, LeadId, PersonId, SearchId, SourceId
from rodokmen.model.research import Coverage, Search, SearchTarget
from rodokmen.model.text import Timestamp
from rodokmen.output import Output, redirect_text, with_note
from rodokmen.project import load_project
from rodokmen.queries.coverage import CoverageHit, covered
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import cut
from rodokmen.research.current import SEARCH_ENV, current_search, env_search, stored_search
from rodokmen.rules.warnings.forgotten import lacks_surnames
from rodokmen.storage.store import Store, id_hint
from rodokmen.write.finding import SearchEnd, SearchStep
from rodokmen.write.problems import note_failure, note_unfinished
from rodokmen.write.search import SEARCH_DONE, apply_search_step, finish_search_step, start_search

BUDGET: Final = 1000
_LIMITS: Final = (10, 5, 3, 1)  # items of a list, the first limit that keeps the budget


class SearchStartOutput(Output):
    search: SearchId
    redirected_from: dict[str, str] | None = None  # merged IDs that were asked for, each with the one it is now
    note: str | None = None

    def as_text(self) -> str:
        moved = "".join(redirect_text(old, new) for old, new in (self.redirected_from or {}).items())
        return with_note(f"Začalo hledání {self.search}.{moved}", self.note)


class SearchStepOutput(Output):
    search: SearchId
    coverage: int  # how many coverages the search has now
    result: SearchResult | None
    source: SourceId | None = None  # of the coverage just added
    # the merged ID that was asked for instead of the one above
    redirected_from: str | None = None  # of the current search
    source_redirected_from: str | None = None
    note: str | None = None  # the search is written, but something after that failed

    def as_text(self) -> str:
        state = f"skončilo ({label(self.result)})" if self.result else "běží"
        text = f"Hledání {self.search} {state}, pokrytí: {self.coverage}."
        text += redirect_text(self.redirected_from, self.search)
        if self.source:
            text += redirect_text(self.source_redirected_from, self.source)
        return with_note(text, self.note)


class SearchView(Output):
    id: SearchId
    current: bool
    goal: str
    started: Timestamp
    ended: Timestamp | None
    result: SearchResult | None  # None = running
    persons: tuple[PersonId, ...]
    sources: tuple[SourceId, ...]
    coverage: tuple[str, ...]  # the last ones
    coverage_cs: tuple[str, ...] = Field(default=(), exclude=True)  # for `--text`; not in the JSON
    finding: str | None
    next_step: str | None
    more: int = 0  # items left out of the lists above
    redirected_from: str | None = None  # the merged ID that was asked for, or is current
    note: str | None = None

    def as_text(self) -> str:
        state = f"skončilo: {label(self.result)}" if self.result else "běží"
        lines = [f"{self.id} ({state}{', aktuální' if self.current else ''}): {self.goal}"]
        lines[0] += redirect_text(self.redirected_from, self.id)
        lines.append(f"Od {self.started.isoformat()}" + (f" do {self.ended.isoformat()}" if self.ended else ""))
        if self.persons:
            lines.append(f"Osoby: {', '.join(self.persons)}")
        if self.sources:
            lines.append(f"Prameny: {', '.join(self.sources)}")
        lines += [f"- {c}" for c in self.coverage_cs]
        if self.finding:
            lines.append(f"Zjištění: {self.finding}")
        if self.next_step:
            lines.append(f"Dál: {self.next_step}")
        return with_note("\n".join([*lines, *_more(self.more)]), self.note)


class CoveredOutput(Output):
    source: SourceId
    hits: tuple[str, ...]  # the most thorough first
    hits_cs: tuple[str, ...] = Field(default=(), exclude=True)  # for `--text`; not in the JSON
    more: int = 0
    redirected_from: str | None = None  # the merged ID that was asked for

    def as_text(self) -> str:
        moved = redirect_text(self.redirected_from, self.source)
        if not self.hits:
            return f"{self.source}: tohle ještě nikdo neprošel.{moved}"
        return "\n".join([f"{self.source} už prošlo:{moved}", *(f"- {h}" for h in self.hits_cs), *_more(self.more)])


def run_search_start(
    start: Path,
    goal: str,
    persons: Sequence[str] = (),
    sources: Sequence[str] = (),
    leads: Sequence[str] = (),
    *,
    replace: bool = False,
    beside: bool = False,
    by: str = "claude",
) -> SearchStartOutput:
    overridden = env_search()  # first: a bad value must not come up after the search is written
    notes: list[str] = []
    moved: dict[str, str] = {}
    with Store.open(load_project(start)) as store:

        def now[I: EntityId](cls: type[I], text: str) -> I:
            id, old = _resolve(store, cls, text)
            if old:
                moved[old] = str(id)
            return id

        id = start_search(
            store,
            goal,
            [now(PersonId, p) for p in persons],
            [now(SourceId, s) for s in sources],
            [now(LeadId, x) for x in leads],
            Agent(by),
            clock.now(),
            replace,
            beside,
            notes,
        )
    if beside and stored_search(load_project(start).root) != id:
        notes.append(f"Hledání, které už běželo, zůstalo aktuální. U každého příkazu k tomuhle dej {SEARCH_ENV}={id}.")
    elif overridden and overridden != id:
        notes.append(
            f"Pozor: nové hledání {id} není aktuální, {SEARCH_ENV} dál určuje {overridden}. "
            f"Na novém pracuj s {SEARCH_ENV}={id}."
        )
    return SearchStartOutput(search=id, redirected_from=moved or None, note="\n".join(notes) or None)


def run_search_cover(
    start: Path,
    source: str,
    thoroughness: Thoroughness,
    *,
    frames: str | None = None,
    years: tuple[int, int] | None = None,
    surnames: Sequence[str] = (),
    kinds: Sequence[RecordKind] = (),
    first: str | None = None,
    last: str | None = None,
) -> SearchStepOutput:
    target = (
        SearchTarget(surnames=tuple(map(_surname, surnames)), record_kinds=tuple(kinds)) if surnames or kinds else None
    )
    coverage = Coverage(
        source=_id(SourceId, source),
        frames=frames,
        years=_years(years),
        target=target,
        thoroughness=thoroughness,
        first_entry=first,
        last_entry=last,
    )
    with Store.open(load_project(start)) as store:
        now, old = _resolve(store, SourceId, source)
        output = _step(store, SearchStep(cover=(evolve(coverage, source=now),)))
    return evolve(output, source=now, source_redirected_from=old)


def run_search_end(start: Path, result: SearchResult, finding: str, next_step: str | None = None) -> SearchStepOutput:
    with Store.open(load_project(start)) as store:
        return _step(store, SearchStep(end=SearchEnd(result=result, finding=finding, next_step=next_step)))


def run_search_show(start: Path, id: str | None = None, *, detail: bool = False) -> SearchView:
    with Store.open(load_project(start)) as store, store.read():
        asked = current_search(store.root)
        current, moved = (None, None) if asked is None else _current(store, asked)
        if id is not None:
            wanted, moved = _resolve(store, SearchId, id)
        elif asked is None:
            raise RodokmenError("no_active_search", "Není aktuální hledání.", 'rodokmen search start "CÍL"')
        elif current is None:
            raise RodokmenError(
                "no_active_search", f"Aktuální hledání {asked} v databázi není.", 'rodokmen search start "CÍL"'
            )
        else:
            wanted = current
        search = store.get_as(Search, wanted)
    return _fit(lambda limit: _view(search, search.id == current, moved, limit), detail)


def run_search_covered(
    start: Path,
    source: str,
    *,
    years: tuple[int, int] | None = None,
    surname: str | None = None,
    kind: RecordKind | None = None,
    detail: bool = False,
) -> CoveredOutput:
    with Store.open(load_project(start)) as store, store.read():
        source_id, moved = _resolve(store, SourceId, source)
        hits = covered(store, source_id, _years(years), _surname(surname) if surname is not None else None, kind)
    lines = tuple(f"{h.search} {h.result.value if h.result else 'běží'}: {_coverage_line(h, _raw)}" for h in hits)
    czech = tuple(f"{h.search} {label(h.result) if h.result else 'běží'}: {_coverage_line(h, label)}" for h in hits)

    def build(limit: int | None) -> CoveredOutput:
        shown = tuple(_short(line, limit) for line in lines[:limit])
        shown_cs = tuple(_short(line, limit) for line in czech[:limit])
        more = len(lines) - len(shown)
        return CoveredOutput(source=source_id, hits=shown, hits_cs=shown_cs, more=more, redirected_from=moved)

    return _fit(build, detail)


def _step(store: Store, step: SearchStep) -> SearchStepOutput:
    now = clock.now()
    notes: list[str] = []
    asked = current_search(store.root)
    with note_unfinished(SEARCH_DONE, notes), store.transaction() as tx:
        id = apply_search_step(tx, step, store.root, Agent("claude"), now)
        search = tx.get(id)
        redirects = tx.redirects()
    with note_failure(SEARCH_DONE, notes):
        finish_search_step(store.root, step, id, now, redirects)
    assert isinstance(search, Search)
    notes += lacks_surnames(store, step.coverages)
    return SearchStepOutput(
        search=id,
        coverage=len(search.coverage),
        result=search.result,
        redirected_from=None if asked == id else asked,
        note="\n".join(notes) or None,
    )


def _current(store: Store, asked: SearchId) -> tuple[SearchId | None, str | None]:
    """`_resolve` of the current search; None when it is not in the database."""
    try:
        return _resolve(store, SearchId, asked)
    except RodokmenError as err:
        if err.code != "not_found":
            raise
        return None, None


def _view(search: Search, current: bool, moved: str | None, limit: int | None) -> SearchView:
    persons, sources = search.persons[:limit], search.sources[:limit]
    coverage = search.coverage if limit is None else search.coverage[-limit:]
    omitted = sum(map(len, (search.persons, search.sources, search.coverage)))
    ended = current and search.result is not None
    return SearchView(
        id=search.id,
        current=current,
        goal=_short(search.goal, limit),
        started=search.started,
        ended=search.ended,
        result=search.result,
        persons=persons,
        sources=sources,
        coverage=tuple(_short(f"{c.source}: {_coverage_line(c, _raw)}", limit) for c in coverage),
        coverage_cs=tuple(_short(f"{c.source}: {_coverage_line(c, label)}", limit) for c in coverage),
        finding=_short(search.finding, limit) if search.finding is not None else None,
        next_step=_short(search.next_step, limit) if search.next_step is not None else None,
        more=omitted - len(persons) - len(sources) - len(coverage),
        redirected_from=moved,
        note='Aktuální hledání už skončilo, začni nové: rodokmen search start "CÍL"' if ended else None,
    )


def _raw(member: StrEnum) -> str:
    return member.value


def _coverage_line(c: Coverage | CoverageHit, word: Callable[[StrEnum], str]) -> str:
    """`1850–1860, snímky 15-19, with_evidence, příjmení Novák, birth`; what is not known is said. `word` says
    the enum values: as they are in JSON, in Czech in `--text`."""
    parts = [f"{c.years.start}–{c.years.end}" if c.years else "roky neuvedeny"]
    if c.frames:
        parts.append(f"snímky {c.frames}")
    parts.append(word(c.thoroughness))
    if c.target and c.target.surnames:
        parts.append(f"příjmení {', '.join(c.target.surnames)}")
    if c.target and c.target.given:
        parts.append(f"jména {', '.join(c.target.given)}")
    if c.target and c.target.record_kinds:
        parts.append(", ".join(map(word, c.target.record_kinds)))
    return ", ".join(parts)


def _fit[O: Output](build: Callable[[int | None], O], detail: bool) -> O:
    """The output with the longest lists that keep `BUDGET`; everything with `detail`."""
    if detail:
        return build(None)
    outputs = [build(limit) for limit in _LIMITS]
    return next((o for o in outputs if len(o.model_dump_json()) <= BUDGET), outputs[-1])


def _short(text: str, limit: int | None) -> str:
    return text if limit is None else cut(text)


def _more(n: int) -> list[str]:
    return [f"… a další: {n} (--detail)"] if n else []


def _years(years: tuple[int, int] | None) -> YearRange | None:
    if years is None:
        return None
    if years[0] > years[1]:
        raise RodokmenError("bad_years", f"Rozsah let {years[0]} {years[1]} je pozpátku.", "--years OD DO")
    return YearRange(start=years[0], end=years[1])


def _surname(text: str) -> str:
    if not text.strip():
        raise RodokmenError("bad_surname", "Příjmení je prázdné.", hint="vynech --surname, nebo ho vyplň")
    return text


def _id[I: EntityId](cls: type[I], text: str) -> I:
    try:
        return cls(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint(cls)) from exc


def _resolve[I: EntityId](store: Store, cls: type[I], text: str) -> tuple[I, str | None]:
    """The ID `text` means now, and the merged ID when it was one."""
    found = resolve_id(store, _id(cls, text))
    if not isinstance(found.id, cls):  # a redirect to another kind
        raise RodokmenError("wrong_kind", f"{text} je dnes {found.id}, to sem nepatří.", hint=id_hint(cls))
    return found.id, None if found.redirected_from is None else str(found.redirected_from)
