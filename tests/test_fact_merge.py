"""rodokmen fact merge: one fact with all the evidence instead of two that say the same (rule K17)."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventFact, EventValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, ReasoningKind, ReasoningState
from rodokmen.model.ids import FactId, PlaceId, ReasoningId
from rodokmen.model.research import Reasoning
from rodokmen.model.values import PlaceRef
from rodokmen.project import load_project
from tests.factories import attr, birth, evidence_chain, evidence_ref, name_fact, note, person, place
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    second = birth(
        "tv-000002", "os-0001", preferred=True, evidence=(evidence_ref("os-0001"), evidence_ref("os-0001", 2))
    )
    make_project(
        tmp_path / "p",
        person("os-0001"),
        person("os-0002"),
        *evidence_chain("os-0001"),
        *evidence_chain("os-0001", 2),
        *evidence_chain("os-0002"),
        birth("tv-000001", "os-0001"),
        evolve(second, description="v noci"),
        birth("tv-000003", "os-0002"),
        name_fact("tv-000004", "os-0001"),
        evolve(birth("tv-000005", "os-0001"), certainty=Certainty.DOCUMENTED),
        note("po-0001", "Viz {tv-000002}."),
        Reasoning(
            id=ReasoningId("uv-0001"),
            kind=ReasoningKind.DECISION,
            state=ReasoningState.VALID,
            text="Obě narození jsou z jedné matriky.",
            supports=(FactId("tv-000002"), FactId("tv-000001")),
            about=(FactId("tv-000001"), FactId("tv-000002")),
            attribution=attr(),
        ),
    )
    monkeypatch.chdir(tmp_path / "p")
    return tmp_path / "p"


def test_the_kept_fact_gets_everything(cli: Cli, root: Path) -> None:
    r = cli(["fact", "merge", "tv-000001", "tv-000002"])

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["kept"], out["removed"], out["references"]) == ("tv-000001", "tv-000002", ["po-0001", "uv-0001"])
    assert out["lost"] == {"description": "v noci"}  # not carried over by itself, so it is shown
    with open_store(load_project(root)) as store, store.read():
        kept = store.get(FactId("tv-000001"))
        assert isinstance(kept, EventFact)
        assert kept.evidence == (evidence_ref("os-0001"), evidence_ref("os-0001", 2))
        assert kept.preferred
        reasoning = store.get(ReasoningId("uv-0001"))
        assert isinstance(reasoning, Reasoning)
        assert (reasoning.supports, reasoning.about) == (("tv-000001",), ("tv-000001",))
    assert not (root / "data/fact/tv-000002.json").exists()
    assert "{tv-000001}" in (root / "data/note/po-0001.json").read_text(encoding="utf-8")
    assert json.loads(cli(["show", "tv-000002"]).stdout)["redirected_from"] == "tv-000002"
    assert cli(["check", "--integrity"]).exit_code == 0


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (["tv-000001", "tv-000003"], "not_same"),  # another person
        (["tv-000001", "tv-000004"], "not_same"),  # another kind
        (["tv-000001", "tv-000001"], "usage"),
        (["tv-000001", "tv-000005"], "weaker"),  # the certainty would get lost
        (["tv-000001", "tv-000009"], "not_found"),
        (["tv-000001", "os-0001"], "bad_id"),
    ],
)
def test_refused_and_nothing_changes(cli: Cli, root: Path, args: list[str], code: str) -> None:
    before = {p: p.read_bytes() for p in (root / "data").rglob("*.json")}
    r = cli(["fact", "merge", *args])
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, code)
    assert {p: p.read_bytes() for p in (root / "data").rglob("*.json")} == before


def test_a_text_that_names_both_is_left_to_a_person(cli: Cli, root: Path) -> None:
    with open_store(load_project(root)) as store, store.transaction() as tx:
        tx.put(note("po-0002", "{tv-000001} i {tv-000002}"))
    r = cli(["fact", "merge", "tv-000001", "tv-000002"])
    out = json.loads(r.stdout)
    assert (r.exit_code, out["error"]) == (2, "names_both")
    assert "po-0002" in out["message"]


def _told(value: EventValue, n: int, certainty: Certainty = Certainty.PROBABLE) -> EventFact:
    return evolve(birth(f"tv-00000{n}", "os-0001"), value=value, certainty=certainty)


def test_the_fuller_of_two_that_agree_is_kept(cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day, other_day = parse_cs("30. 9. 1836"), parse_cs("1. 10. 1836")
    known = PlaceRef(place=PlaceId("mi-0001"), original="Dolany")
    make_project(
        tmp_path / "q",
        person("os-0001"),
        place("mi-0001", "Dolany"),
        *evidence_chain("os-0001"),
        _told(EventValue(date=day, place=known), 1),
        _told(EventValue(date=day), 2),
        _told(EventValue(place=PlaceRef(original="Dolany")), 3),
        _told(EventValue(date=other_day), 4),
        _told(EventValue(place=PlaceRef(original="Lhota")), 5),
        _told(EventValue(date=day), 6, Certainty.DOCUMENTED),
    )
    monkeypatch.chdir(tmp_path / "q")

    def merge(keep: int, drop: int) -> dict[str, object]:
        return json.loads(cli(["fact", "merge", f"tv-00000{keep}", f"tv-00000{drop}"]).stdout)

    assert merge(2, 1)["error"] == "says_more"  # the place would get lost
    assert merge(1, 4)["error"] == merge(1, 5)["error"] == merge(2, 3)["error"] == "not_same"
    assert merge(1, 6)["error"] == "weaker"
    assert merge(1, 2)["removed"] == "tv-000002"
    assert merge(1, 3)["removed"] == "tv-000003"  # the same words, only without the link to the register
