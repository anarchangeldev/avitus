"""`rodokmen import` from the command line."""

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.dates import PartialDate
from rodokmen.model.enums import DetailKind, PersonaRole
from rodokmen.model.ids import SourceId
from rodokmen.model.sources import Source
from rodokmen.model.values import AgeDetail, DateDetail
from rodokmen.project import Project
from tests.data.ftb.build_fixture import build
from tests.exchange.tree_import import all_personas, all_records, snapshot
from tests.factories import person
from tests.project import make_project, open_store

GEDCOM = Path(__file__).parent / "data" / "gedcom"
Cli = Callable[[list[str]], Result]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    project = make_project(tmp_path / "p", person("os-0001"))
    folder = project.root / "dokumenty"
    (folder / "fotky").mkdir(parents=True)
    shutil.copy(GEDCOM / "family_551.ged", folder / "strom.ged")
    shutil.copy(GEDCOM / "family_7.ged", folder / "strom7.ged")
    (folder / "fotky" / "josef.jpg").write_bytes(b"josef")
    monkeypatch.chdir(folder)  # paths are relative to the current folder
    return project


def test_cli_import_json(cli: Cli, project: Project) -> None:
    options = ["--title", "Strom tety", "--author", "Teta", "--held-by", "os-0001", "--media", "fotky"]
    r = cli(["import", "gedcom", "strom.ged", *options])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert out.keys() == {"source", "counts", "dropped", "living_reduced", "warnings", "own"}
    assert (out["source"], out["living_reduced"], out["counts"]["records_new"]) == ("zd-0001", 2, 21)
    (run,) = json.loads((project.root / "data" / "source" / "zd-0001.json").read_text())["imports"]
    assert (run["file"], run["format"]) == ("dokumenty/strom.ged", "gedcom-5.5.1")
    assert len(list((project.root / "data" / "media").iterdir())) == 1


def test_gedcom_7_and_text_output(cli: Cli, project: Project) -> None:
    r = cli(["--text", "import", "gedcom", "strom7.ged"])
    assert r.exit_code == 0, r.stdout
    assert "zd-0001" in r.stdout and "21" in r.stdout and not r.stdout.startswith("{")
    assert '"gedcom-7"' in (project.root / "data" / "source" / "zd-0001.json").read_text()


def test_warnings_of_the_reader_are_shown(cli: Cli, project: Project) -> None:
    file = project.root / "dokumenty" / "strom.ged"
    file.write_text(file.read_text().replace("0 TRLR", "\n0 TRLR"))
    r = cli(["import", "gedcom", "strom.ged"])
    assert r.exit_code == 0 and "Prázdné řádky" in json.loads(r.stdout)["warnings"][0]


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["neni.ged"], "input_unreadable"),
        (["../../venku.ged"], "bad_path"),
        (["strom.ged", "--source", "os-0001"], "bad_id"),
        (["strom.ged", "--held-by", "teta"], "bad_id"),
        (["strom.ged", "--media", "neni"], "media_dir_missing"),
        (["strom.ged", "--media", "../.."], "bad_path"),
    ],
)
def test_errors(cli: Cli, project: Project, args: list[str], error: str) -> None:
    shutil.copy(GEDCOM / "family_551.ged", project.root.parent / "venku.ged")
    r = cli(["import", "gedcom", *args])
    assert r.exit_code == 2, r.stdout
    assert json.loads(r.stdout)["error"] == error
    assert not (project.root / "data" / "source").exists()


# ---------------------------------------------------------------- Family Tree Builder


@pytest.fixture
def backup(project: Project) -> Path:
    """`dokumenty/zaloha.ftb` and `dokumenty/Photos/`."""
    path = project.root / "dokumenty" / "zaloha.ftb"
    build(path, path.parent / "Photos")
    return path


def data_text(project: Project) -> str:
    return "".join(f.read_text(encoding="utf-8") for f in sorted((project.root / "data").rglob("*.json")))


def test_import_ftb(cli: Cli, project: Project, backup: Path) -> None:
    before = {f.name: f.read_bytes() for f in backup.parent.iterdir() if f.is_file()}
    r = cli(["import", "ftb", "zaloha.ftb", "--photos", "Photos", "--held-by", "os-0001"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["counts"]["records_new"], out["counts"]["personas_new"]) == (4 + 1, 4 + 2)
    assert {f.name: f.read_bytes() for f in backup.parent.iterdir() if f.is_file()} == before  # no -wal, no -shm
    with open_store(project) as store:
        (run,) = store.get_as(Source, SourceId(out["source"])).imports
        personas, records = all_personas(store), all_records(store)
    assert (run.format, run.sha256) == ("ftb", hashlib.sha256(before["zaloha.ftb"]).hexdigest())
    jan = personas["@I1@", PersonaRole.PRINCIPAL]
    dates = {d.kind: d.value.start for d in jan.details if isinstance(d, DateDetail)}
    assert dates[DetailKind.BIRTH_DATE] == PartialDate(year=1873, month=3, day=4)  # the real parsers, not the defaults
    assert [d.value.years for d in jan.details if isinstance(d, AgeDetail)] == [70]
    assert jan.note and "Smyšlený strom (Petr Pokusný)" in jan.note
    assert len(records["@I1@"].media) == 1
    data = data_text(project)
    assert "example.org" not in data and "Smazaný" not in data


def test_ftb_with_an_unreadable_text_warns(cli: Cli, project: Project, backup: Path) -> None:
    assert not json.loads(cli(["import", "ftb", "zaloha.ftb"]).stdout)["warnings"]
    with sqlite3.connect(backup) as c:
        c.execute("update individual_fact_lang_data set header = cast(? as text)", (b"kov\x81\xff",))
    c.close()
    (warning,) = json.loads(cli(["import", "ftb", "zaloha.ftb"]).stdout)["warnings"]
    assert "nejde přečíst" in warning and "kov" not in warning


def test_ftb_again_into_the_same_source(cli: Cli, project: Project, backup: Path) -> None:
    args = ["import", "ftb", "zaloha.ftb", "--photos", "Photos"]
    assert cli(args).exit_code == 0
    before = snapshot(project)
    r = cli([*args, "--source", "zd-0001"])
    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout)["counts"]["records_unchanged"] == 5 and snapshot(project) == before


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["strom.ged"], "ftb_invalid"),
        (["neni.ftb"], "input_unreadable"),
        (["zaloha.ftb", "--photos", "neni"], "media_dir_missing"),
    ],
)
def test_ftb_errors(cli: Cli, project: Project, backup: Path, args: list[str], error: str) -> None:
    r = cli(["import", "ftb", *args])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == error
    assert not (project.root / "data" / "source").exists()


def test_cut_files_need_force(cli: Cli, project: Project, backup: Path) -> None:
    file = project.root / "dokumenty" / "strom.ged"
    file.write_text(file.read_text().replace("0 TRLR", ""))
    r = cli(["import", "gedcom", "strom.ged"])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == "file_incomplete"
    assert not (project.root / "data" / "source").exists()
    assert cli(["import", "gedcom", "strom.ged", "--force"]).exit_code == 0
    backup.write_bytes(backup.read_bytes()[:-4096])
    r = cli(["import", "ftb", "zaloha.ftb"])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] in ("file_incomplete", "ftb_invalid")
