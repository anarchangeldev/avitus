"""rodokmen surname merge: one surname of the register instead of two, or instead of a misread one."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.common import Surname
from rodokmen.model.ids import PersonaId, PersonId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Persona
from rodokmen.project import load_project
from tests.factories import note, person, persona, record, source, surname
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    def made(*more: Entity) -> Path:
        make_project(
            tmp_path / "p",
            source("zd-0001"),
            record("ci-000001", "zd-0001"),
            persona("vy-000001", "ci-000001", "Vrána", "pj-0001"),
            persona("vy-000002", "ci-000001", "Wrana", "pj-0002"),
            surname("pj-0001", "Vrána", ("vran",)),
            surname("pj-0002", "Wrana", ("wran", "wranik")),
            evolve(surname("pj-0003", "Wrona", ("wron",)), note="špatně přečtené"),
            *more,
        )
        monkeypatch.chdir(tmp_path / "p")
        return tmp_path / "p"

    return made


def _surname(root: Path, id: str) -> Surname:
    with open_store(load_project(root)) as store, store.read():
        found = store.get(SurnameId(id))
    assert isinstance(found, Surname)
    return found


def test_a_misread_surname_leaves_nothing_behind(cli: Cli, make: Callable[..., Path]) -> None:
    root = make(note("po-0001", "Viz {pj-0003}."))
    r = cli(["surname", "merge", "pj-0001", "pj-0003"])

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["taken"], out["references"]) == ({}, ["po-0001"])
    assert out["lost"] == {"name": "Wrona", "note": "špatně přečtené"}
    assert _surname(root, "pj-0001").stems == ("vran",)
    assert not (root / "data/surname/pj-0003.json").exists()
    assert json.loads(cli(["show", "pj-0003"]).stdout)["redirected_from"] == "pj-0003"
    assert cli(["check", "--integrity"]).exit_code == 0


def test_records_keep_their_spelling_and_the_family_gets_it(cli: Cli, make: Callable[..., Path]) -> None:
    root = make()
    r = cli(["surname", "merge", "pj-0001", "pj-0002"])

    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout)["taken"] == {"stems": ["wran"]}  # „wranik“ stands in no record
    assert _surname(root, "pj-0001").stems == ("vran", "wran")
    with open_store(load_project(root)) as store, store.read():
        moved = store.get(PersonaId("vy-000002"))
    assert isinstance(moved, Persona)
    assert (moved.names[0].surname, moved.names[0].surname_id) == ("Wrana", "pj-0001")
    assert cli(["check", "--integrity"]).exit_code == 0


def test_two_families_stay_two(cli: Cli, make: Callable[..., Path]) -> None:
    root = make(
        person("os-0001"),
        person("os-0002"),
        evolve(surname("pj-0004", "Sýkora", ("sykor",)), family=PersonId("os-0001")),
        evolve(surname("pj-0005", "Sikora", ("sikor",)), family=PersonId("os-0002")),
    )
    r = cli(["surname", "merge", "pj-0004", "pj-0005"])
    assert r.exit_code != 0 and "not_same" in r.stdout + r.stderr
    assert (root / "data/surname/pj-0005.json").exists()


@pytest.mark.parametrize(("drop", "code"), [("pj-0001", "usage"), ("pj-0009", "not_found"), ("os-0001", "bad_id")])
def test_what_is_refused(cli: Cli, make: Callable[..., Path], drop: str, code: str) -> None:
    make()
    r = cli(["surname", "merge", "pj-0001", drop])
    assert r.exit_code != 0 and code in r.stdout + r.stderr
