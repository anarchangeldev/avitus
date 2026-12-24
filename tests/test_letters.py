"""rodokmen letter: who was written to; only ever in `soukrome/`."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from tests.factories import person
from tests.gitutil import commit_all, git, init_repo
from tests.project import make_project

type Cli = Callable[[list[str]], Result]

FILE = "soukrome/korespondence.json"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    make_project(tmp_path / "p", person("os-0001"))
    root = tmp_path / "p"
    init_repo(root)
    (root / ".gitignore").write_text(".rodokmen/\nsoukrome/\n", encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def test_what_is_waited_for_until_it_comes(cli: Cli, root: Path) -> None:
    first = cli(["letter", "add", "teta", "fotky", "--waiting", "album", "--day", "2026-02-01", "--for", "os-0001"])
    assert first.exit_code == 0, first.stdout
    assert json.loads(first.stdout)["letter"]["related"] == ["os-0001"]
    cli(["letter", "add", "badatel", "děkuje", "--received"])
    cli(["letter", "add", "strýc", "dotaz", "--waiting", "rok", "--day", "2026-01-01"])

    listed = json.loads(cli(["letter", "list"]).stdout)
    assert [x["number"] for x in listed["letters"]] == [3, 1] and listed["waiting"] == 2
    assert cli(["letter", "done", "1", "přišlo"]).exit_code == 0
    assert [x["number"] for x in json.loads(cli(["letter", "list"]).stdout)["letters"]] == [3]
    assert len(json.loads(cli(["letter", "list", "--all"]).stdout)["letters"]) == 3
    assert "not_waiting" in cli(["letter", "done", "2", "x"]).output


def test_it_stays_out_of_git_the_log_and_the_data(cli: Cli, root: Path) -> None:
    assert cli(["letter", "add", "Tajná Osoba", "tajná věc"]).exit_code == 0
    commit_all(root, "all")
    assert FILE not in git(root, "ls-files").stdout
    elsewhere = [p for p in root.rglob("*") if p.is_file() and p != root / FILE and ".git" not in p.parts]
    assert elsewhere and not [p for p in elsewhere if b"Tajn" in p.read_bytes()]


@pytest.mark.parametrize("tracked", [True, False])
def test_a_project_that_would_leak_it_is_refused(cli: Cli, root: Path, tracked: bool) -> None:
    if tracked:
        (root / FILE).parent.mkdir(exist_ok=True)
        (root / FILE).write_text("[]", encoding="utf-8")
        git(root, "add", "-f", FILE)
    else:
        (root / ".gitignore").write_text("", encoding="utf-8")
    r = cli(["letter", "add", "teta", "fotky"])
    assert r.exit_code != 0 and "not_private" in r.output
    assert not (root / FILE).exists() or (root / FILE).read_text(encoding="utf-8") == "[]"


def test_a_broken_file_is_not_quoted(cli: Cli, root: Path) -> None:
    (root / FILE).parent.mkdir(exist_ok=True)
    (root / FILE).write_text('[{"who": "Tajná Osoba"}]', encoding="utf-8")
    r = cli(["letter", "list"])
    assert "letters_invalid" in r.output and "Tajná" not in r.output
