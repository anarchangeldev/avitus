"""rodokmen next: which research paths to take now, and a new lead from a tip."""

from pathlib import Path
from typing import Final

from pydantic import JsonValue

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.enums import LeadKind, LeadState, PathMode, PathState
from rodokmen.model.ids import Agent, PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.project import load_project
from rodokmen.queries.next import NextOutput, next_paths, next_tips
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.tips import TipSite, people_of_book, tips_of
from rodokmen.queries.views import DEFAULT_LIMIT, person_ref
from rodokmen.storage.store import Store
from rodokmen.write.apply import FindingResult, apply_finding
from rodokmen.write.finding import Draft, Finding

_MODES: Final = {"příkaz": PathMode.ONLINE, "prohlížeč": PathMode.BROWSER, "badatelna": PathMode.WRITTEN}


def run_next(start: Path, family: str | None, detail: bool) -> NextOutput:
    project = load_project(start)
    with Store.open(project) as store, store.read():
        person = _person(store, family) if family is not None else None
        found = next_paths(store, person, None if detail else DEFAULT_LIMIT)
        return evolve(found, tips=next_tips(store, project, person, detail=detail))


def run_take(start: Path, text: str) -> FindingResult:
    """A lead with a path to every site of the tip; written once, the tip is not offered again. A book of a town makes
    one lead for all the ancestors it may tell of."""
    who, _, wanted = text.partition(":")
    project = load_project(start)
    with Store.open(project) as store:
        with store.read():
            person = _person(store, who)
            tips = {t.id: t for t in tips_of(store, project, person)}
            ref = person_ref(store, person)
        if (tip := tips.get(wanted)) is None:
            raise RodokmenError(
                "not_found",
                f"{person} tip „{wanted}“ nemá.",
                hint=f"má: {', '.join(tips)}" if tips else "žádný tip teď není",
            )
        with store.read():
            root = project.config.root_person if tip.town else None
            people = people_of_book(store, project, _person(store, root), tip) if root else []
        others = [p for p in people if p != person]
        also = f" Může v ní být i {', '.join(f'{{{p}}}' for p in others)}." if others else ""
        data: dict[str, JsonValue] = {
            "kind": LeadKind.CLUE,
            "state": LeadState.NEW,
            "title": f"{tip.town.name if tip.town else ref.name}: {tip.find}",
            "description": f"{{{person}}}: {tip.who} ({{{tip.because}}}). Jen možnost, zatím nic nedokládá.{also}",
            "about": [str(person), *map(str, others), *([str(tip.town.id)] if tip.town else [])],
            "paths": [_path(tip.find, site) for site in tip.sites],
        }
        finding = Finding(drafts=(Draft(kind=EntityKind.LEAD, key="@stopa", data=data),))
        return apply_finding(store, finding, Agent("claude"), clock.now())


def _path(find: str, site: TipSite) -> JsonValue:
    where = f"{site.name}, {site.url}" if site.url else site.name
    return {"text": f"{find} ({where})", "mode": _MODES[site.access], "state": PathState.OPEN}


def _person(store: Store, text: str) -> PersonId:
    found = resolve_id(store, text).id
    if not isinstance(found, PersonId):
        raise RodokmenError("wrong_kind", f"{found} není osoba.", hint='rodokmen person find "jméno"')
    return found
