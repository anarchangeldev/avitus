"""rodokmen web on the command line, over the sample family."""

import json
import re
import subprocess
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.site.release import WEB_FOLDER
from tests.site.project import note, site_project
from tests.site.sample import sample_config
from tests.site.tiny_release import tiny_release
from tests.site.web_tools import installed

type Cli = Callable[[list[str]], Result]


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    site_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def releases(folder: Path) -> list[Path]:
    return list((folder / WEB_FOLDER / "releases").glob("*"))


def test_data_without_a_finding(folder: Path, cli: Cli) -> None:
    r = cli(["web", "data"])
    out = json.loads(r.stdout)
    assert (r.exit_code, out["problems"], out["release"]) == (0, {}, None)
    assert out["pages"]["vse"] > out["pages"]["prehled"] > 0
    assert "Žádný nález" in cli(["--text", "web", "data"]).stdout
    assert releases(folder) == []


@pytest.mark.parametrize("command", ["data", "build"])
def test_finding_is_code_3_and_no_release(command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          cli: Cli) -> None:  # fmt: skip
    """Without Node too: what the data say stops the build before it starts."""
    site_project(tmp_path, note("Eva Nováková, 1983"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "")
    r = cli(["web", command])
    assert r.exit_code == 3
    assert json.loads(r.stdout)["problems"]["detail"] == 1
    assert "[[exception]]" in json.loads(r.stdout)["items"]["items"][-1]["hint"]
    assert releases(tmp_path) == []


def test_output_is_short_and_detail_is_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Cli) -> None:
    text = " ".join(f"Značka {{os-{n:04d}}}." for n in range(5000, 5060))
    site_project(tmp_path, note("x"))
    monkeypatch.chdir(tmp_path)
    [stored] = [p for p in tmp_path.rglob("*po-0001*") if ".rodokmen" not in p.parts]
    stored.write_text(stored.read_text(encoding="utf-8").replace('"x"', json.dumps(text)), encoding="utf-8")
    for more in ([], ["--text"]):
        r = cli([*more, "web", "data"])
        assert r.exit_code == 3 and len(r.stdout) <= 4000
    short = json.loads(cli(["web", "data"]).stdout)
    whole = json.loads(cli(["web", "data", "--detail"]).stdout)
    assert short["items"]["more"] > 0 and short["problems"] == {"dead_mark": 60} == whole["problems"]
    assert len(whole["items"]["items"]) == 60 and whole["items"]["more"] == 0


def test_preview_without_a_release(folder: Path, cli: Cli) -> None:
    r = cli(["web", "preview", "--level", "vse"])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == "no_release"


@pytest.mark.web
def test_build_then_preview(folder: Path, cli: Cli) -> None:
    """The whole way: the sample from the database, both editions, their check, and a page of it."""
    installed(folder)
    r = cli(["web", "build"])
    out = json.loads(r.stdout)
    assert r.exit_code == 0, out
    assert releases(folder) == [Path(out["path"])]
    assert (Path(out["path"]) / "osobni" / "osoby.json").is_file()
    said, page = _preview([], folder)
    assert said["release"] == out["release"] and "<html" in page


def test_preview_of_a_given_release(tmp_path: Path) -> None:
    """Also outside a project."""
    release = tiny_release(tmp_path / "web")
    aside = release.path.parent / "releases" / release.id
    aside.parent.mkdir()
    release.path.rename(aside)
    said, page = _preview([str(aside)], tmp_path)
    assert said["web"] == str((tmp_path / "web").resolve()) and "Předek" in page


def _preview(more: list[str], folder: Path) -> tuple[dict[str, str], str]:
    command = [sys.executable, "-m", "rodokmen", "web", "preview", "--level", "vse", "--port", "0", *more]
    with subprocess.Popen(command, cwd=folder, stdout=subprocess.PIPE, text=True) as process:
        try:
            assert process.stdout is not None
            said = json.loads(process.stdout.readline())
            assert re.fullmatch(r"http://localhost:\d+/", said["url"])
            with urllib.request.urlopen(said["url"], timeout=10) as answer:
                return said, answer.read().decode()
        finally:
            process.terminate()


def test_contributions(folder: Path, cli: Cli) -> None:
    nothing = cli(["web", "contributions"])
    assert nothing.exit_code == 0 and json.loads(nothing.stdout)["created"] == []
    row = {
        "id": "a1", "at": "2026-12-20T10:00:00Z", "kind": "message", "account": 7, "author": "Teta", "person": None,
        "question": None, "text": "Ahoj", "caption": "", "name": "", "not_relevant": False, "file": None,
    }  # fmt: skip
    (folder / "stazene").mkdir()
    (folder / "stazene" / "prispevky.jsonl").write_text(json.dumps(row) + "\n{}\n", encoding="utf-8")
    r = cli(["web", "contributions", "--folder", "stazene"])
    out = json.loads(r.stdout)
    assert (r.exit_code, len(out["created"]), [p["line"] for p in out["problems"]]) == (3, 1, [2])
    missing = cli(["web", "contributions", "--folder", "jinde"])
    assert missing.exit_code == 2 and json.loads(missing.stdout)["error"] == "no_contributions"


def test_deploy_needs_to_know_where(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Cli) -> None:
    site_project(tmp_path, config=evolve(sample_config(), site=None))
    monkeypatch.chdir(tmp_path)
    r = cli(["web", "deploy", "--dry-run"])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == "missing_deploy"
