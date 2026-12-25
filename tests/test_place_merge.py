"""rodokmen place merge: one place instead of two of the same village or house."""

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.common import Place, PlaceName, PlaceParent
from rodokmen.model.enums import CoordsSource, Hierarchy, PlaceKind
from rodokmen.model.ids import PlaceId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Source
from rodokmen.model.values import Coords
from rodokmen.project import load_project
from tests.factories import note, place, source
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]

HERE = Coords(lat=50.0, lon=15.0, source=CoordsSource.OSM)
FAR = Coords(lat=49.0, lon=15.0, source=CoordsSource.OSM)
KEPT = evolve(
    place("mi-0001", "Lhotka", kind=PlaceKind.UNKNOWN),
    names=(PlaceName(text="Lhotka", lang="cs"), PlaceName(text="Lhotka u Testova", lang="cs")),
)
DROPPED = evolve(
    place("mi-0002", "Lhotka u Testova", coords=HERE),
    names=(PlaceName(text="Lhotka u Testova"), PlaceName(text="Klein Lhota", lang="de")),
    note="mlýn u rybníka",
)


def _in(village: str) -> tuple[PlaceParent, ...]:
    return (PlaceParent(place=PlaceId(village), hierarchy=Hierarchy.CIVIL),)


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    def made(kept: Place = KEPT, dropped: Place = DROPPED, *more: Entity) -> Path:
        root = tmp_path / "p"
        make_project(root, kept, dropped, place("mi-0003", "Testov"), place("mi-0004", "Jinov"), *more)
        monkeypatch.chdir(root)
        return root

    return made


def test_one_place_with_the_names_and_references_of_both(cli: Cli, make: Callable[..., Path]) -> None:
    book = evolve(source("zd-0001"), places=["mi-0001", "mi-0002"])
    root = make(KEPT, DROPPED, book, note("po-0001", "Viz {mi-0002}."))
    r = cli(["place", "merge", "mi-0001", "mi-0002"])

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["kept"], out["removed"]) == ("mi-0001", "mi-0002")
    assert out["references"] == ["po-0001", "zd-0001"]
    assert out["lost"] == {}
    assert set(out["taken"]) == {"kind", "names", "coords", "note"}
    with open_store(load_project(root)) as store, store.read():
        kept, cited = store.get(PlaceId("mi-0001")), store.get(SourceId("zd-0001"))
    assert isinstance(kept, Place) and isinstance(cited, Source)
    assert [n.text for n in kept.names] == ["Lhotka", "Lhotka u Testova", "Klein Lhota"]
    assert (kept.kind, kept.coords, kept.note) == (PlaceKind.VILLAGE, HERE, "mlýn u rybníka")
    assert cited.places == ("mi-0001",)
    assert not (root / "data/place/mi-0002.json").exists()
    assert json.loads(cli(["show", "mi-0002"]).stdout)["redirected_from"] == "mi-0002"
    assert cli(["check", "--integrity"]).exit_code == 0


def test_a_note_that_only_points_to_the_kept_one_is_not_taken(cli: Cli, make: Callable[..., Path]) -> None:
    root = make(KEPT, evolve(DROPPED, note="totéž jako {mi-0001}"))
    r = cli(["place", "merge", "mi-0001", "mi-0002"])
    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout)["lost"] == {"note": "totéž jako {mi-0001}"}
    assert "note" not in json.loads((root / "data/place/mi-0001.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("kept", "dropped", "said"),
    [
        ({}, {"names": (PlaceName(text="Jinde"),)}, "jméno"),
        ({"kind": PlaceKind.MANOR}, {}, "druh"),
        ({"coords": FAR}, {}, "poloha"),
        ({"parents": _in("mi-0003")}, {"parents": _in("mi-0004")}, "nadřazené místo"),
        ({"parents": _in("mi-0002")}, {}, "jedno leží v druhém"),
        ({}, {"parents": _in("mi-0001")}, "jedno leží v druhém"),
    ],
)
def test_two_places_stay_two(
    cli: Cli, make: Callable[..., Path], kept: dict[str, object], dropped: dict[str, object], said: str
) -> None:
    root = make(evolve(KEPT, **kept), evolve(DROPPED, **dropped))
    r = cli(["place", "merge", "mi-0001", "mi-0002"])
    assert r.exit_code != 0 and "not_same" in r.stdout and said in r.stdout
    assert (root / "data/place/mi-0002.json").exists()


@pytest.mark.parametrize(("drop", "code"), [("mi-0001", "usage"), ("mi-0009", "not_found"), ("os-0001", "bad_id")])
def test_what_is_refused(cli: Cli, make: Callable[..., Path], drop: str, code: str) -> None:
    make()
    r = cli(["place", "merge", "mi-0001", drop])
    assert r.exit_code != 0 and code in r.stdout + r.stderr


def test_it_runs_as_a_command_of_its_own(make: Callable[..., Path]) -> None:
    argv = [sys.executable, "-m", "rodokmen", "place", "merge", "mi-0001", "mi-0002"]
    done = subprocess.run(argv, cwd=make(), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
