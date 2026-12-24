"""rodokmen person split: two people instead of one entry that joined them by mistake; everybody is invented."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Couple, CoupleEvent, EventFact, ParentChild, Person
from rodokmen.model.enums import Certainty, CoupleEventKind, FactKind, PrivacyOverride, Sex
from rodokmen.model.ids import FactId, PersonId, RelationshipId
from rodokmen.model.kinds import Entity
from rodokmen.project import load_project
from tests.factories import (
    birth,
    couple,
    evidence_chain,
    evidence_ref,
    fact,
    name_fact,
    note,
    parent_child,
    person,
)
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]

BOTH, WIFE, SON, DAUGHTER, FATHER = (f"os-000{n}" for n in range(1, 6))
NEW = "os-0006"
A, B = evidence_ref(BOTH, 1), evidence_ref(BOTH, 2)  # B is of the other man


def wedding(*refs: object) -> CoupleEvent:
    return CoupleEvent.model_validate(
        {"kind": CoupleEventKind.MARRIAGE, "certainty": Certainty.PROBABLE, "evidence": refs}
    )


def entities() -> list[Entity]:
    order = (PersonId(SON), PersonId(DAUGHTER))
    return [
        evolve(person(BOTH), privacy=PrivacyOverride.HIDE, couple_order=(RelationshipId("vz-000002"),)),
        person(WIFE, Sex.F),
        *(person(p) for p in (SON, DAUGHTER, FATHER)),
        *evidence_chain(BOTH, 1),
        *evidence_chain(BOTH, 2),
        *(e for p in (WIFE, SON, DAUGHTER, FATHER) for e in evidence_chain(p)),
        birth("tv-000001", BOTH, preferred=True, evidence=(A,)),
        fact(FactKind.DEATH, "tv-000002", BOTH, preferred=True, evidence=(B,)),
        name_fact("tv-000003", BOTH, preferred=True, evidence=(A, B)),
        evolve(couple("vz-000001", BOTH, WIFE, events=(wedding(A), wedding(B)), evidence=(A, B)), child_order=order),
        couple("vz-000002", BOTH, evidence=(B,)),
        parent_child("vz-000003", BOTH, SON, preferred=True, evidence=(A,)),
        parent_child("vz-000004", BOTH, DAUGHTER, preferred=True, evidence=(evolve(B, persona=None),)),
        parent_child("vz-000005", FATHER, BOTH, preferred=True, evidence=(B,)),
        evolve(couple("vz-000006", FATHER), child_order=(PersonId(BOTH),)),
        note("po-0001", f"Viz {{{BOTH}}}."),
    ]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    make_project(tmp_path / "p", *entities())
    monkeypatch.chdir(tmp_path / "p")
    return tmp_path / "p"


def split(cli: Cli, *entries: str) -> Result:
    return cli(["person", "split", BOTH, *entries, "--reason", "jiný dům i věk"])


def test_what_stands_on_the_entry_goes_with_it(cli: Cli, root: Path) -> None:
    assert cli(["check", "--integrity"]).exit_code == 0

    r = split(cli, str(B.record))

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["created"], out["personas"], out["unclear"]) == (NEW, [str(B.persona)], [])
    assert out["moved"] == ["tv-000002", "vz-000002", "vz-000004", "vz-000005"]
    assert out["mentions"] == ["po-0001"]
    assert cli(["check", "--integrity"]).exit_code == 0
    with open_store(load_project(root)) as store, store.read():
        old, new = store.get_as(Person, PersonId(BOTH)), store.get_as(Person, PersonId(NEW))
        assert old.couple_order == () and new.privacy is PrivacyOverride.HIDE
        assert store.get_as(EventFact, FactId("tv-000002")).person == NEW
        first = store.get_as(Couple, RelationshipId("vz-000001"))
        second = store.get_as(Couple, RelationshipId(out["both"]["vz-000001"]))
        assert (first.evidence, first.child_order, len(first.events)) == ((A,), (SON,), 1)
        assert (second.evidence, second.child_order, len(second.events)) == ((B,), (DAUGHTER,), 1)
        assert second.partners == (WIFE, NEW)
        assert store.get_as(ParentChild, RelationshipId("vz-000005")).child == NEW
        assert store.get_as(Couple, RelationshipId("vz-000006")).child_order == (NEW,)
    states = {
        i["person"]: i["state"]
        for p in (root / "data/identification").glob("*.json")
        if (i := json.loads(p.read_text(encoding="utf-8")))["persona"] == B.persona
    }
    assert states == {BOTH: "rejected", NEW: "accepted"}


def test_merging_them_again_is_refused(cli: Cli, root: Path) -> None:
    assert split(cli, str(B.persona)).exit_code == 0
    r = cli(["person", "merge", BOTH, NEW])
    assert json.loads(r.stdout)["error"] == "identifications_differ"  # it was decided that they are two


@pytest.mark.parametrize(
    ("entries", "code"),
    [
        (["ci-000001", "ci-000002"], "nothing_left"),
        (["ci-000101"], "not_identified"),
        (["tv-000001"], "bad_id"),
        (["nic"], "bad_id"),
    ],
)
def test_refused_and_nothing_changes(cli: Cli, root: Path, entries: list[str], code: str) -> None:
    before = {p: p.read_bytes() for p in (root / "data").rglob("*.json")}
    r = split(cli, *entries)
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, code), r.stdout
    assert {p: p.read_bytes() for p in (root / "data").rglob("*.json")} == before


def test_a_reason_is_needed(cli: Cli, root: Path) -> None:
    r = cli(["person", "split", BOTH, str(B.record), "--reason", " "])
    assert json.loads(r.stdout)["error"] == "usage"
