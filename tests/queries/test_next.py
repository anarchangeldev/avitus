from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.enums import Effort, LeadState, PathMode, PathOwner, PathState, SearchResult
from rodokmen.model.ids import PersonId, SearchId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Lead, ResearchPath
from rodokmen.queries.next import NextOutput, NextPath, next_paths
from tests.factories import evidence_chain, lead, name_fact, person, search, source
from tests.project import make_project, open_store


def _path(
    text: str,
    effort: Effort | None = None,
    state: PathState = PathState.OPEN,
    mode: PathMode = PathMode.ONLINE,
    owner: PathOwner | None = None,
) -> ResearchPath:
    return ResearchPath(text=text, mode=mode, effort=effort, state=state, owner=owner)


def _lead(
    id: str,
    *paths: ResearchPath,
    state: LeadState = LeadState.NEW,
    priority: int | None = None,
    family: str | None = None,
) -> Lead:
    return evolve(lead(id, state=state), paths=paths, priority=priority, family=PersonId(family) if family else None)


def _next(tmp_path: Path, *entities: Entity, family: str | None = None, limit: int | None = None) -> NextOutput:
    project = make_project(tmp_path, *entities)
    with open_store(project) as store:
        return next_paths(store, PersonId(family) if family else None, limit)


def _texts(lines: tuple[NextPath, ...]) -> list[str]:
    return [line.text for line in lines]


def test_order_state_then_priority_then_effort_then_lead_and_path(tmp_path: Path) -> None:
    out = _next(
        tmp_path,
        _lead("st-0001", _path("new, no priority")),
        _lead("st-0002", _path("new, priority 2"), priority=2),
        _lead(
            "st-0003",
            _path("new 1, no effort"),
            _path("new 1, large", Effort.LARGE),
            _path("new 1, medium", Effort.MEDIUM),
            _path("new 1, small b", Effort.SMALL),
            priority=1,
        ),
        _lead("st-0004", _path("new 1, small c", Effort.SMALL), priority=1),
        _lead("st-0005", _path("running, priority 3"), state=LeadState.IN_PROGRESS, priority=3),
    )
    assert _texts(out.ready.items) == [
        "running, priority 3",
        "new 1, small b",
        "new 1, small c",
        "new 1, medium",
        "new 1, large",
        "new 1, no effort",
        "new, priority 2",
        "new, no priority",
    ]
    assert out.waiting.items == ()


def test_only_open_paths_of_new_and_running_leads(tmp_path: Path) -> None:
    out = _next(
        tmp_path,
        _lead(
            "st-0001",
            _path("open"),
            _path("done", state=PathState.DONE),
            _path("parked", state=PathState.PARKED),
            _path("rejected", state=PathState.REJECTED),
        ),
        _lead("st-0002", _path("confirmed lead"), state=LeadState.CONFIRMED),
        _lead("st-0003", _path("parked lead"), state=LeadState.PARKED),
        _lead("st-0004", _path("rejected lead"), state=LeadState.REJECTED),
    )
    assert _texts(out.ready.items) == ["open"]


def test_waiting_for_others(tmp_path: Path) -> None:
    out = _next(
        tmp_path,
        _lead(
            "st-0001",
            _path("mine", owner=PathOwner.CLAUDE),
            _path("for the user", owner=PathOwner.USER),
            _path("for family", owner=PathOwner.FAMILY),
            _path("letter", mode=PathMode.WRITTEN),
            _path("ask", mode=PathMode.FAMILY),
            _path("browse", mode=PathMode.BROWSER),
        ),
    )
    assert _texts(out.ready.items) == ["mine", "browse"]
    assert _texts(out.waiting.items) == ["for the user", "for family", "letter", "ask"]


def test_line_names_lead_path_target_and_searches(tmp_path: Path) -> None:
    second = evolve(_path("second", Effort.SMALL), target="zd-0001")
    out = _next(tmp_path, source("zd-0001"), _lead("st-0001", _path("first", state=PathState.DONE), second))
    (line,) = out.ready.items
    assert (line.lead.id, line.lead.title, line.lead.state) == ("st-0001", "Stopa", LeadState.NEW)
    assert (line.path_index, line.target, line.searches) == (1, "zd-0001", 0)
    assert (line.mode, line.effort) == (PathMode.ONLINE, Effort.SMALL)


def test_family_filter(tmp_path: Path) -> None:
    out = _next(
        tmp_path,
        person("os-0001"),
        person("os-0002"),
        _lead("st-0001", _path("one"), family="os-0001"),
        _lead("st-0002", _path("two"), family="os-0002"),
        _lead("st-0003", _path("none")),
        family="os-0001",
    )
    assert _texts(out.ready.items) == ["one"]


def test_clipped_and_czech_text(tmp_path: Path) -> None:
    out = _next(
        tmp_path,
        _lead("st-0001", *(_path(f"cesta {i}") for i in range(3)), _path("zeptat se", mode=PathMode.FAMILY)),
        limit=2,
    )
    assert (len(out.ready.items), out.ready.more, len(out.waiting.items), out.waiting.more) == (2, 1, 1, 0)
    text = out.as_text()
    assert "Na řadě:" in text and "Čeká na jiné:" in text
    assert "st-0001" in text and "cesta 0" in text and "1 další" in text


def test_text_says_mode_and_effort_in_czech(tmp_path: Path) -> None:
    out = _next(tmp_path, _lead("st-0001", _path("first", Effort.SMALL, mode=PathMode.BROWSER)))
    assert "first (v prohlížeči, malá pracnost)" in out.as_text()


def test_text_names_the_marked_persons(tmp_path: Path) -> None:
    marked = evolve(_lead("st-0001", _path("Kdy zemřel {os-0001}")), title="Smrt {os-0001|otce}")
    out = _next(tmp_path, *evidence_chain("os-0001"), person("os-0001"), name_fact("tv-000001", "os-0001"), marked)
    assert "- st-0001 Smrt otce: Kdy zemřel Jan Testovský (" in out.as_text()
    assert _texts(out.ready.items) == ["Kdy zemřel {os-0001}"]  # the data keep the mark


def test_empty_text(tmp_path: Path) -> None:
    assert _next(tmp_path).as_text() == "Žádné otevřené cesty."


def test_dangling_path_target_is_a_missing_ref(tmp_path: Path) -> None:
    broken = _lead("st-0001", evolve(_path("open"), target="zd-0009"))
    with pytest.raises(RodokmenError, match=r"st-0001 odkazuje na neexistující zd-0009.*paths\.0\.target"):
        make_project(tmp_path, broken)


def test_line_tells_finished_searches_of_the_lead_from_its_own(tmp_path: Path) -> None:
    ids = tuple(SearchId(f"hl-000{n}") for n in (1, 2, 3, 4))
    own = evolve(_path("own"), searches=(ids[0],))
    stopa = evolve(_lead("st-0001", own, _path("other")), searches=ids)
    done = (search(id, SearchResult.NOT_FOUND) for id in ids[:3])
    out = _next(tmp_path, stopa, *done, search("hl-0004"))  # the last one still runs
    assert [(line.searches, line.lead_searches) for line in out.ready.items] == [(1, 2), (0, 3)]
    first, second = out.as_text().splitlines()[1:]
    assert "hledání: 1, ukončená u stopy: 2" in first
    assert "ukončená u stopy: 3" in second and "hledání: " not in second
