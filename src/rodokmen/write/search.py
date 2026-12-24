"""The life of a search: start, coverage, end (plan 4, decisions 3 and 4).

The data change inside a transaction. The log and the current search are outside of it, so they change only after
it has been written: `start_search` does both, `apply_search_step` is followed by `finish_search_step`."""

import contextlib
from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import AwareDatetime

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.base import evolve
from rodokmen.model.ids import Agent, LeadId, PersonId, SearchId, SourceId
from rodokmen.model.lists import IdRedirect
from rodokmen.model.log import CoverageLog, LogEntry, SearchEndLog, SearchStartLog
from rodokmen.model.research import Lead, Search
from rodokmen.model.values import Attribution
from rodokmen.research.current import (
    SEARCH_ENV,
    all_stored,
    current_path,
    current_search,
    env_search,
    in_session,
    set_current_search,
    set_stored,
    stored_search,
)
from rodokmen.storage.lock import write_lock
from rodokmen.storage.log import append_log
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.finding import SearchStep
from rodokmen.write.problems import note_failure, note_unfinished, valid_draft
from rodokmen.write.redirects import follow, get_exact, leads_to

SEARCH_DONE = "Hledání je zapsané, znovu to neposílej."
_START = 'začni nové: rodokmen search start "CÍL"'


def start_search(
    store: Store,
    goal: str,
    persons: Iterable[PersonId],
    sources: Iterable[SourceId],
    leads: Iterable[LeadId],
    by: Agent,
    now: AwareDatetime,
    replace: bool = False,
    beside: bool = False,
    notes: list[str] | None = None,
) -> SearchId:
    """A new running search, stored as the current one and linked from the leads.

    A current search that still runs stops it unless `replace`; then that one stays open, only no longer current.
    With `beside` that one stays current and the new one is only stored, its caller names it.
    What failed after the search was stored (an unfinished commit, the log, the current search) is no error: it is
    added to `notes`, for the caller to tell. Without a list it is dropped."""
    root = store.root
    notes = [] if notes is None else notes
    persons, sources = tuple(persons), tuple(sources)
    _check_text(goal, "missing_goal", "Hledání potřebuje cíl.", 'rodokmen search start "CÍL"')
    with note_unfinished(SEARCH_DONE, notes), store.transaction() as tx:
        if not (replace or beside):
            _check_none_running(tx, root)
        kept = beside and _is_running(tx, stored_search(root))
        for id in (*persons, *sources):
            tx.get(id)  # not_found
        with valid_draft({"goal": goal}):
            search = Search(
                id=tx.new_id(SearchId),
                goal=goal,
                started=now,
                persons=persons,
                sources=sources,
                attribution=Attribution(by=by, at=now),
            )
        tx.put(search)
        for id in dict.fromkeys(leads):
            lead = tx.get(id)
            assert isinstance(lead, Lead)
            attribution = evolve(lead.attribution, changed=now)
            tx.put(evolve(lead, searches=(*lead.searches, search.id), attribution=attribution))
    with note_failure(SEARCH_DONE, notes):
        append_log(root, SearchStartLog(event="search_start", at=now, search=search.id, goal=search.goal))
    if not kept:
        with note_failure(SEARCH_DONE, notes), write_lock(root):  # see `_forget`
            set_current_search(root, search.id)
    return search.id


def apply_search_step(tx: Transaction, step: SearchStep, root: Path, by: Agent, now: AwareDatetime) -> SearchId:
    """Add the coverages and the end of `step` (from `resolve_keys`, if it held local keys) to its search.

    `by` changes nothing: a search keeps its author, a change only leaves its time (`Attribution.changed`)."""
    search = _current(tx, root) if step.search == "current" else _get(tx, step.search)
    changes: dict[str, object] = {}
    if step.cover:
        for c in step.coverages:
            get_exact(tx, c.source)  # not_found, redirected_id
        changes["coverage"] = (*search.coverage, *step.coverages)
    if step.end is not None:
        _check_text(
            step.end.finding,
            "missing_finding",
            "Konec hledání potřebuje zjištění.",
            'napiš, co se zjistilo: --finding "…", v nálezu search.end.finding',
        )
        _check_text(
            step.end.next_step,
            "missing_next",
            "Další krok je prázdný.",
            'vyplň --next "…" (v nálezu search.end.next_step), nebo ho vynech',
        )
        if search.result is not None:
            raise RodokmenError(
                "search_ended",
                f"Hledání {search.id} už skončilo ({label(search.result)}).",
                hint=f"oprav ho přes rodokmen edit {search.id}",
            )
        changes |= {
            "result": step.end.result,
            "finding": step.end.finding,
            "next_step": step.end.next_step,
            "ended": now,
        }
    if changes:
        with valid_draft(search.model_dump() | changes, "search.end."):  # the coverages are validated already
            tx.put(evolve(search, **changes, attribution=evolve(search.attribution, changed=now)))
    return search.id


def finish_search_step(
    root: Path, step: SearchStep, id: SearchId, now: AwareDatetime, redirects: Sequence[IdRedirect] = ()
) -> None:
    """After the transaction with `apply_search_step` (`id` is its result): the current search that ended is
    forgotten and the log gets its lines. A current search other than `id` stays, so does an unreadable file.
    Every line is its own attempt: one that fails does not drop the following ones, nor does it keep the ended
    search current; the first error is raised after that. With the `redirects` of the database it forgets the search
    also when it is current under an older ID.

    Takes the write lock, so never call it inside a transaction."""
    entries: list[LogEntry] = [CoverageLog(event="coverage", at=now, search=id, coverage=c) for c in step.coverages]
    if step.end is not None:
        entries.append(SearchEndLog(event="search_end", at=now, search=id, result=step.end.result))
    failed: list[Exception] = []
    for entry in entries:
        try:
            append_log(root, entry)
        except Exception as exc:
            failed.append(exc)
    if step.end is not None:
        # with a failed log, its error is the one to tell
        with contextlib.suppress(*([Exception] if failed else [])):
            _forget(root, id, redirects)
    if failed:
        raise failed[0]


def _forget(root: Path, id: SearchId, redirects: Sequence[IdRedirect]) -> None:
    """Under the lock, so that a search started between the comparison and the deletion is not lost."""
    with write_lock(root):  # `write_locked`: it stays current; the caller, who has written the data, tells
        for path, stored in all_stored(root):  # another session may work on it too
            if leads_to(redirects, stored, id):
                set_stored(path, None)


def _check_none_running(tx: Transaction, root: Path) -> None:
    """Neither the search from the environment nor the one in the file, which the new one would push out."""
    from_env = env_search()
    for id, where in ((from_env, f"proměnná {SEARCH_ENV}"), (stored_search(root), current_path())):
        search = _find(tx, id) if id is not None else None
        if search is not None and search.result is None:
            # `search end` acts on the search from the environment, any other one has to be named
            prefix = f"{SEARCH_ENV}={id} " if from_env not in (None, id) else ""
            raise RodokmenError(
                "search_running",
                f"Běží hledání {id} ({where}): {search.goal[:120]}",
                hint=f'{prefix}rodokmen search end VÝSLEDEK --finding "…", nebo --replace'
                + ("" if in_session() else "; patří-li někomu jinému, začni vedle něj: --beside"),
            )


def _is_running(tx: Transaction, id: SearchId | None) -> bool:
    search = None if id is None else _find(tx, id)
    return search is not None and search.result is None


def _current(tx: Transaction, root: Path) -> Search:
    id = current_search(root)
    if id is None:
        raise RodokmenError("no_active_search", "Není aktuální hledání.", hint=_START)
    search = _find(tx, id)
    if search is None:
        raise RodokmenError("no_active_search", f"Aktuální hledání {id} v databázi není.", hint=_START)
    if search.result is not None:
        raise RodokmenError("no_active_search", f"Aktuální hledání {id} už skončilo.", hint=_START)
    return search


def running_search(tx: Transaction, root: Path) -> Search | None:
    """The current search, unless there is none, it ended or it is gone."""
    id = current_search(root)
    search = None if id is None else _find(tx, id)
    return search if search is not None and search.result is None else None


def named_search(tx: Transaction, id: SearchId) -> Search:
    """The search the user asked for, running or ended; not_found when there is none."""
    return _find(tx, id) or _get(tx, id)


def _find(tx: Transaction, id: SearchId) -> Search | None:
    """Also under the ID it had before a merge."""
    search = follow(tx, id)
    assert search is None or isinstance(search, Search)
    return search


def _get(tx: Transaction, id: SearchId) -> Search:
    search = get_exact(tx, id)
    assert isinstance(search, Search)
    return search


def _check_text(text: str | None, code: str, missing: str, hint: str) -> None:
    """A blank text is no text."""
    if text is not None and not text.strip():
        raise RodokmenError(code, missing, hint)
