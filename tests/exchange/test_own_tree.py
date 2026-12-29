"""`rodokmen import gedcom --own`: the user's own tree founds the people of an empty project."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.conclusions import Couple, EventFact, ParentChild, Person
from rodokmen.model.enums import Certainty, FactKind, LifeStatus, RepositoryKind
from rodokmen.model.ids import PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Repository, Source
from rodokmen.project import Project, load_project
from rodokmen.queries.facts import AnyFact, candidate_facts, display_name
from rodokmen.rules.privacy import is_private_in, limits_of
from rodokmen.storage.store import Store
from tests.exchange.test_tree_end_to_end import family, ged, individual, lived
from tests.exchange.tree_import import FIRST
from tests.factories import person
from tests.project import make_project, open_store

Cli = Callable[[list[str]], Result]

TREE = ged(
    individual(1, "Petr /Vrána/", "M", "1 BIRT", "2 DATE 1980", "1 FAMC @F1@"),
    individual(2, "Karel /Vrána/", "M", *lived(1921, 1990), "1 OCCU truhlář", "1 FAMC @F2@"),
    individual(3, "Marie /Králová/", "F", *lived(1925, 2011)),
    individual(4, "Petr /Vrána/", "M", *lived(1890, 1950)),
    individual(5, "Anna /Malá/", "F"),
    individual(6, "Josefa /Dušková/", "F", *lived(1892, 1920)),
    family(1, 2, 3, 1948, 1),
    family(2, 4, 5, 1919, 2),
    family(3, 4, 6, 1912),
)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    project = make_project(tmp_path / "p")
    write_tree(project, TREE)
    monkeypatch.chdir(project.root)
    return project


def write_tree(project: Project, text: str) -> None:
    file = project.root / "dokumenty" / "strom.ged"
    file.parent.mkdir(exist_ok=True)
    file.write_text(text, encoding="utf-8")


def own(cli: Cli, name: str, *options: str) -> Result:
    return cli(["import", "gedcom", "dokumenty/strom.ged", "--own", name, *options])


def people(store: Store) -> dict[str, Person]:
    """By the name and the year of birth, when it is known."""
    found = [p for p in store.iter(EntityKind.PERSON) if isinstance(p, Person)]
    return {f"{display_name(store, p.id)} {_born(store, p.id) or '?'}": p for p in found}


def _born(store: Store, id: PersonId) -> int | None:
    births = [f for f in candidate_facts(store, id, FactKind.BIRTH) if isinstance(f, EventFact)]
    return births[0].value.date.start.year if births and births[0].value.date and births[0].value.date.start else None


def facts(store: Store) -> list[AnyFact]:
    return [f for p in people(store).values() for kind in FactKind for f in candidate_facts(store, p.id, kind)]


def test_one_command_founds_everybody(cli: Cli, project: Project) -> None:
    r = own(cli, "Petr Vrána 1980")
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)["own"]
    with open_store(project) as store:
        assert store.integrity() == ()
        found = people(store)
        assert found.keys() == {
            "Petr Vrána 1980",  # may live: only the name is taken over
            "Karel Vrána 1921",
            "Marie Králová 1925",
            "Petr Vrána 1890",
            "Anna Malá ?",
            "Josefa Dušková 1892",
        }
        me = found["Petr Vrána 1980"].id
        parents = [p for p in store.iter(EntityKind.PARENT_CHILD) if isinstance(p, ParentChild)]
        assert {(p.parent, p.child) for p in parents} == {
            (found["Karel Vrána 1921"].id, me),
            (found["Marie Králová 1925"].id, me),
            (found["Petr Vrána 1890"].id, found["Karel Vrána 1921"].id),
            (found["Anna Malá ?"].id, found["Karel Vrána 1921"].id),
        }
        couples = [c for c in store.iter(EntityKind.COUPLE) if isinstance(c, Couple)]
        assert len(couples) == 3
        # the wedding of 1919 is left out: Anna has no date at all, so she is treated as living
        assert sorted(e.date.original for c in couples for e in c.events if e.date) == ["1912", "1948"]
        assert {f.certainty for f in facts(store)} == {Certainty.FAMILY}  # the family's own tree, not a foreign one
    assert (out["root"], out["persons"], out["relations"]) == (me, 6, 7)
    assert out["facts"] > 6
    assert load_project(project.root).config.root_person == me


def test_the_tree_is_kept_by_the_family(cli: Cli, project: Project) -> None:
    own(cli, "Petr Vrána 1980")
    with open_store(project) as store:
        source = store.get_as(Source, FIRST)
        assert source.repository is not None
        archive = store.get_as(Repository, source.repository)
        assert archive.kind is RepositoryKind.PRIVATE
        assert archive.person == load_project(project.root).config.root_person


def test_who_may_live_stays_private(cli: Cli, project: Project) -> None:
    """Also somebody of whom the tree has no date at all: nothing says that they died."""
    own(cli, "Petr Vrána 1980")
    with open_store(project) as store:
        found = people(store)
        limits = limits_of(project.config)
        private = {name for name, p in found.items() if is_private_in(store, p, limits)}
        assert private == {"Petr Vrána 1980", "Anna Malá ?"}
        assert found["Anna Malá ?"].life is LifeStatus.UNKNOWN
        assert found["Karel Vrána 1921"].life is LifeStatus.DECEASED


@pytest.mark.parametrize(
    "name", ["Petr Vrána 1980", "petr vrana 1980", "Vrána Petr 1980", "@I1@", "I1"], ids=lambda n: str(n)
)
def test_ways_to_say_who_i_am(cli: Cli, project: Project, name: str) -> None:
    r = own(cli, name)
    assert r.exit_code == 0, r.stdout
    with open_store(project) as store:
        root = load_project(project.root).config.root_person
        assert root is not None and is_private_in(store, store.get_as(Person, root), limits_of(project.config))


@pytest.mark.parametrize(
    ("name", "error", "said"),
    [
        ("Petr Vrána", "own_ambiguous", ("Petr Vrána, * 1980 (@I1@)", "Petr Vrána, * 1890 (@I4@)")),
        ("Jan Vrána", "own_unknown", ("Jan Vrána",)),
        ("1980", "own_unknown", ("1980",)),
        (" ", "own_unknown", ()),
    ],
)
def test_nothing_is_written_until_it_is_clear_who_i_am(
    cli: Cli, project: Project, name: str, error: str, said: tuple[str, ...]
) -> None:
    r = own(cli, name)
    assert r.exit_code == 2
    data = json.loads(r.stdout)
    assert data["error"] == error
    assert all(text in data["message"] for text in said)
    assert not list((project.root / "data").rglob("*.json"))


def test_a_project_with_people_is_refused(cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path / "p", person("os-0001"))
    write_tree(project, TREE)
    monkeypatch.chdir(project.root)
    r = own(cli, "Petr Vrána 1980")
    data = json.loads(r.stdout)
    assert (r.exit_code, data["error"]) == (2, "own_not_empty")
    assert "compare" in data["hint"]
    assert not (project.root / "data" / "source").exists()


def test_a_tree_imported_before_can_found_them_later(cli: Cli, project: Project) -> None:
    first = json.loads(cli(["import", "gedcom", "dokumenty/strom.ged"]).stdout)
    assert first["own"] is None
    assert any("--own" in w and f"--source {FIRST}" in w for w in first["warnings"])  # nobody is there: say how
    r = own(cli, "Petr Vrána 1980", "--source", str(FIRST))
    assert r.exit_code == 0, r.stdout
    with open_store(project) as store:
        assert len(people(store)) == 6
        assert [s.id for s in store.iter(EntityKind.SOURCE) if isinstance(s, Source)] == [FIRST]


def test_own_and_held_by_exclude_each_other(cli: Cli, project: Project) -> None:
    r = own(cli, "Petr Vrána 1980", "--held-by", "os-0001")
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, "usage")


def test_text_output_says_who_and_how_many(cli: Cli, project: Project) -> None:
    r = cli(["--text", "import", "gedcom", "dokumenty/strom.ged", "--own", "Petr Vrána 1980"])
    assert "Založeno osob: 6" in r.stdout and "Hlavní osoba: Petr Vrána (os-" in r.stdout
