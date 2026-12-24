"""rodokmen source merge: one book entered twice becomes one source, and what was read in it comes together."""

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.dates import Period
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.ids import RecordId, SearchId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Search
from rodokmen.model.sources import Record, Source
from rodokmen.project import load_project
from tests.factories import note, place, record, search, source
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]

URL = "https://example.org/kniha/7"
YEARS = Period(start=parse_cs("1800"), end=parse_cs("1820"))
KEPT = evolve(source("zd-0002"), url=URL, covers=YEARS, places=["mi-0001"], contains=["birth"])
DROPPED = evolve(
    source("zd-0001"),
    title="Testov 7",
    covers=YEARS,
    url=URL,
    shelfmark="Testov 7",
    note="písmeno T je na snímku 12",
    places=["mi-0001", "mi-0002"],
    contains=["birth", "death"],
    place_periods=[{"place": "mi-0002", "period": YEARS, "kinds": ["death"]}],
)


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    def made(kept: Source = KEPT, dropped: Source = DROPPED, *more: Entity) -> Path:
        root = tmp_path / "p"
        entities = (place("mi-0001"), place("mi-0002"), record("ci-000001", "zd-0001"), search("hl-0001", None, True))
        make_project(root, kept, dropped, *entities, *more)
        monkeypatch.chdir(root)
        return root

    return made


def _get[E: Entity](root: Path, cls: type[E], id: RecordId | SearchId | SourceId) -> E:
    with open_store(load_project(root)) as store, store.read():
        found = store.get(id)
    assert isinstance(found, cls)
    return found


def test_what_was_read_comes_together(cli: Cli, make: Callable[..., Path]) -> None:
    root = make(KEPT, DROPPED, note("po-0001", "Viz {zd-0001}."))
    r = cli(["source", "merge", "zd-0002", "zd-0001"])

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["kept"], out["removed"]) == ("zd-0002", "zd-0001")
    assert out["references"] == ["ci-000001", "hl-0001", "po-0001"]
    assert out["lost"] == {"title": "Testov 7"}
    assert _get(root, Record, RecordId("ci-000001")).source == "zd-0002"
    assert _get(root, Search, SearchId("hl-0001")).coverage[0].source == "zd-0002"
    assert not (root / "data/source/zd-0001.json").exists()
    assert json.loads(cli(["show", "zd-0001"]).stdout)["redirected_from"] == "zd-0001"
    assert cli(["check", "--integrity"]).exit_code == 0


def test_the_kept_one_gets_what_it_did_not_say(cli: Cli, make: Callable[..., Path]) -> None:
    root = make()
    assert cli(["source", "merge", "zd-0002", "zd-0001"]).exit_code == 0
    kept = _get(root, Source, SourceId("zd-0002"))
    assert (kept.title, kept.shelfmark, kept.note) == (KEPT.title, "Testov 7", DROPPED.note)
    assert kept.places == ("mi-0001", "mi-0002")
    assert [k.value for k in kept.contains] == ["birth", "death"]
    assert [p.place for p in kept.place_periods] == ["mi-0002"]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"shelfmark": "Testov 8"}, "signatura"),
        ({"url": f"{URL}8"}, "adresa"),
        ({"kind": "web"}, "druh"),
    ],
)
def test_two_books_stay_two(cli: Cli, make: Callable[..., Path], change: dict[str, object], said: str) -> None:
    root = make(evolve(KEPT, shelfmark="Testov 7"), evolve(DROPPED, **change))
    r = cli(["source", "merge", "zd-0002", "zd-0001"])
    assert r.exit_code != 0 and "not_same" in r.stdout and said in r.stdout
    assert (root / "data/source/zd-0001.json").exists()


@pytest.mark.parametrize(("drop", "code"), [("zd-0002", "usage"), ("zd-0009", "not_found"), ("os-0001", "bad_id")])
def test_what_is_refused(cli: Cli, make: Callable[..., Path], drop: str, code: str) -> None:
    make()
    r = cli(["source", "merge", "zd-0002", drop])
    assert r.exit_code != 0 and code in r.stdout + r.stderr


def test_it_runs_as_a_command_of_its_own(make: Callable[..., Path]) -> None:
    """In this process other tests have already loaded the modules, so an import in a circle would not show."""
    argv = [sys.executable, "-m", "rodokmen", "source", "merge", "zd-0002", "zd-0001"]
    done = subprocess.run(argv, cwd=make(), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_writing_a_known_book_again_says_so(cli: Cli, make: Callable[..., Path], tmp_path: Path) -> None:
    make()
    data = {"kind": "parish_register", "title": "Zase Testov", "quality": "original", "url": URL}
    finding = tmp_path / "f.json"
    finding.write_text(json.dumps({"drafts": [{"kind": "source", "key": "@z", "data": data}]}), encoding="utf-8")
    r = cli(["write", str(finding)])
    assert r.exit_code == 0, r.stdout
    said = [line for line in json.loads(r.stdout)["reminders"] if "source merge" in line]
    assert len(said) == 2 and all("zd-0003" in line for line in said)  # one for each of the two known ones
