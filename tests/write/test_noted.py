"""Commands that decide something say which texts of the website to read over, on invented data."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Identification
from rodokmen.model.enums import IdentificationState
from rodokmen.model.family import Article
from rodokmen.model.ids import ArticleId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Persona
from rodokmen.rules.warnings.stale_texts import texts_to_recheck
from tests.factories import attr, birth, evidence_chain, identification, person
from tests.project import make_project, open_store

type Run = Callable[..., dict[str, object]]


def story(n: int, text: str) -> Article:
    return Article(id=ArticleId(f"za-{n:04}"), title="Příběh", text=text, order=n, public=True, attribution=attr())


def base() -> list[Entity]:
    """Two people, each with a record; the persona of the second is not identified with anybody."""
    second = [e for e in evidence_chain("os-0002") if not isinstance(e, Identification)]
    people = person("os-0001"), person("os-0002")
    return [*people, *evidence_chain("os-0001"), *second, story(1, "Mlynář {os-0002}."), story(2, "Mlynář {os-0001}.")]


def _persona(who: str) -> str:
    return next(str(e.id) for e in evidence_chain(who) if isinstance(e, Persona))


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Callable[[list[str]], Result]) -> Run:
    def go(entities: list[Entity], *args: str) -> dict[str, object]:
        if not (tmp_path / "p").exists():
            monkeypatch.chdir(make_project(tmp_path / "p", *entities).root)
        done = cli([*args])
        assert done.exit_code == 0, done.stdout
        return json.loads(done.stdout)

    return go


def test_person_merge_names_also_the_story_whose_mark_it_rewrote(run: Run) -> None:
    note = str(run(base(), "person", "merge", "os-0001", "os-0002")["note"])
    assert "za-0001" in note and "za-0002" in note


def test_fact_merge(run: Run) -> None:
    facts = birth("tv-000101", "os-0001"), birth("tv-000102", "os-0001")
    note = str(run([*base(), *facts], "fact", "merge", "tv-000101", "tv-000102")["note"])
    assert "za-0002" in note and "za-0001" not in note


def test_identify_only_when_the_decision_changes_what_is_told(run: Run) -> None:
    persona = _persona("os-0002")
    pair = "identify", persona, "os-0002"
    assert run(base(), *pair, "--propose", "--reason", "shoda jména")["note"] is None
    assert "za-0001" in str(run([], *pair, "--accept", "--reason", "shoda domu")["note"])
    assert run([], *pair, "--accept")["note"] is None  # says what it said before, so nothing is written
    assert "za-0001" in str(run([], *pair, "--reject", "--reason", "jiný dům")["note"])


def test_new_rejection_is_quiet(run: Run) -> None:
    persona = _persona("os-0002")
    assert run(base(), "identify", persona, "os-0001", "--reject", "--reason", "jiný věk")["note"] is None


def test_a_decision_of_a_finding_counts_too(tmp_path: Path) -> None:
    decided = identification("zt-000900", "vy-000001", "os-0001")
    proposed = evolve(decided, state=IdentificationState.PROPOSED)
    with open_store(make_project(tmp_path, person("os-0001"), story(1, "{os-0001}"))) as store:
        assert texts_to_recheck(store, [decided]) and not texts_to_recheck(store, [proposed])
