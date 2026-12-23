"""rodokmen setup: the main person and the title of the website, without editing rodokmen.toml by hand."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.project import CONFIG_FILE, load_project
from tests.factories import person
from tests.project import make_project

type Cli = Callable[[list[str]], Result]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    make_project(tmp_path / "p", person("os-0001"), person("os-0002"))
    monkeypatch.chdir(tmp_path / "p")
    return tmp_path / "p"


def test_sets_both_and_keeps_the_rest(cli: Cli, root: Path) -> None:
    file = root / CONFIG_FILE
    file.write_text("# moje poznámka\n" + file.read_text(encoding="utf-8"), encoding="utf-8")
    before = load_project(root).config

    r = cli(["setup", "--root", "os-0001", "--title", 'Rodokmen "Vránů"'])

    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout)["root_person"] == "os-0001"
    config = load_project(root).config
    assert config.site is not None
    assert (config.root_person, config.site.title) == ("os-0001", 'Rodokmen "Vránů"')
    assert (config.name, config.uid_namespace) == (before.name, before.uid_namespace)
    assert file.read_text(encoding="utf-8").startswith("# moje poznámka\n")


def test_changes_what_is_there(cli: Cli, root: Path) -> None:
    file = root / CONFIG_FILE
    cli(["setup", "--root", "os-0001", "--title", "Starý"])
    file.write_text(file.read_text(encoding="utf-8") + '\n[site.contact]\nname = "Eva"\n', encoding="utf-8")

    assert cli(["setup", "--root", "os-0002"]).exit_code == 0
    assert cli(["setup", "--title", "Nový \\1"]).exit_code == 0

    config = load_project(root).config
    assert config.site is not None and config.site.contact is not None
    assert (config.root_person, config.site.title, config.site.contact.name) == ("os-0002", "Nový \\1", "Eva")


@pytest.mark.parametrize(
    ("args", "code"), [([], "usage"), (["--root", "os-0009"], "not_found"), (["--root", "zd-0001"], "bad_id")]
)
def test_wrong_use_changes_nothing(cli: Cli, root: Path, args: list[str], code: str) -> None:
    before = (root / CONFIG_FILE).read_bytes()
    r = cli(["setup", *args])
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, code)
    assert (root / CONFIG_FILE).read_bytes() == before
