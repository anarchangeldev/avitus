"""The output and time budgets of plan 4 on the real converted data. `write` and `search start`: `test_scenarios`.

The time is that of the command inside this process, without the start of Python and the imports; once, for `status`,
of the whole process."""

import math
import os
import subprocess
import sys
import time
from collections.abc import Callable

import pytest

from rodokmen.commands.check import CheckOutput
from rodokmen.commands.search import CoveredOutput, SearchView
from rodokmen.model.ids import PersonId
from rodokmen.project import Project
from rodokmen.queries.person import PersonCard
from rodokmen.queries.status import StatusOutput
from tests.project import open_store
from tests.real.conftest import Command

RESERVE = 3  # times the budget: other work on the computer must not fail the test
ATTEMPTS = 3  # one in time is enough


def _root(project: Project) -> PersonId:
    root = project.config.root_person
    assert root is not None
    return root


def _most_personas(project: Project) -> PersonId:
    return PersonId(
        _one(
            project,
            """select person from identification where state = 'accepted'
               group by person order by count(*) desc, person limit 1""",
        )
    )


def _one(project: Project, sql: str) -> str:
    with open_store(project) as store:
        return str(store.conn.execute(sql).fetchone()[0])


def _within(run: Callable[[], str], chars: int, seconds: float, clock: Callable[[], float] = time.perf_counter) -> str:
    """The output, when it is short enough and one of the attempts fast enough."""
    fastest = math.inf
    for _ in range(ATTEMPTS):
        start = clock()
        output = run()
        fastest = min(fastest, clock() - start)
        assert len(output) <= chars
        if fastest <= seconds * RESERVE:
            return output
    raise AssertionError(f"{fastest:.1f} s, rozpočet {seconds} s")


def _children_cpu() -> float:
    spent = os.times()
    return spent.children_user + spent.children_system


def test_status(real_project: Project, command: Command) -> None:
    output = _within(lambda: command(real_project, "status"), 12_000, 1)
    assert StatusOutput.model_validate_json(output).leads.items


def test_status_as_a_process(real_project: Project) -> None:
    """With the start of Python and the imports. Processor time: a heavy import shows in it, and waiting for a
    processor (the whole suite runs in parallel) does not."""

    def run() -> str:
        args = [sys.executable, "-m", "rodokmen", "status"]
        return subprocess.run(args, cwd=real_project.root, capture_output=True, encoding="utf-8", check=True).stdout

    assert StatusOutput.model_validate_json(_within(run, 12_000, 1, _children_cpu)).leads.items


@pytest.mark.parametrize("pick", [_root, _most_personas])
def test_person_card(real_project: Project, command: Command, pick: Callable[[Project], PersonId]) -> None:
    person = pick(real_project)
    card = PersonCard.model_validate_json(_within(lambda: command(real_project, "person", "show", person), 6_000, 1))
    assert card.person.id == person and card.facts.items and card.personas.items.items


def test_check(real_project: Project, command: Command) -> None:
    output = CheckOutput.model_validate_json(_within(lambda: command(real_project, "check"), 4_000, 5))
    assert output.warnings and output.items.items


def test_searches(real_project: Project, command: Command) -> None:
    """The search with the most to show and the source searched most often."""
    search = _one(
        real_project,
        """select r.src from ref r join entity e on e.id = r.src where e.kind = 'search'
           group by r.src order by count(*) desc, r.src limit 1""",
    )
    source = _one(
        real_project,
        """select r.dst from ref r join entity e on e.id = r.src
           where e.kind = 'search' and r.field like 'coverage.%.source'
           group by r.dst order by count(*) desc, r.dst limit 1""",
    )
    shown = command(real_project, "search", "show", search)
    covered = command(real_project, "search", "covered", "--source", source)
    assert len(shown) <= 1_000 and len(covered) <= 1_000
    view = SearchView.model_validate_json(shown)
    assert view.id == search and view.goal and (view.persons or view.sources or view.coverage)
    assert CoveredOutput.model_validate_json(covered).hits
