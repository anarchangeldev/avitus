import os
import tomllib
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.config import ContactConfig, DeployConfig, ProjectConfig, SiteConfig
from rodokmen.model.ids import PersonId
from rodokmen.project import DATA_FORMAT, config_toml, ensure_uid_namespace, init_project, load_project


def test_init_creates_layout(tmp_path: Path) -> None:
    init_project(tmp_path, "Test")
    assert (tmp_path / "rodokmen.toml").is_file()
    for d in ("data", "log", "soukrome", ".rodokmen"):
        assert (tmp_path / d).is_dir()
    assert (tmp_path / "rodokmen.toml").read_text().splitlines()[0] == "data_format = 1"
    assert ".rodokmen/" in (tmp_path / ".gitignore").read_text()
    assert load_project(tmp_path / "data").config.name == "Test"


def test_init_fixes_the_ends_of_lines_in_git(tmp_path: Path) -> None:
    init_project(tmp_path / "a", "Test")
    assert (tmp_path / "a" / ".gitattributes").read_bytes() == b"* text=auto eol=lf\n"
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / ".gitattributes").write_text("*.jpg binary\n")
    init_project(tmp_path / "b", "Test")
    assert (tmp_path / "b" / ".gitattributes").read_text() == "*.jpg binary\n"


def test_init_keeps_existing_gitignore(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("node_modules/\n")
    init_project(tmp_path, "Test")
    assert (tmp_path / ".gitignore").read_text() == (
        "node_modules/\n.rodokmen/\npracovni/\nsoukrome/\ndata/contribution/\ndokumenty/duverne/\n"
    )


def test_init_ignores_private_folder(tmp_path: Path) -> None:
    init_project(tmp_path, "T")
    lines = (tmp_path / ".gitignore").read_text().splitlines()
    assert "soukrome/" in lines and "data/contribution/" in lines


def test_init_refuses_existing(tmp_path: Path) -> None:
    init_project(tmp_path, "A")
    before = (tmp_path / "rodokmen.toml").read_text()
    with pytest.raises(RodokmenError) as e:
        init_project(tmp_path, "B")
    assert e.value.code == "project_exists"
    assert (tmp_path / "rodokmen.toml").read_text() == before


def test_outside_project(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "project_not_found"
    assert e.value.hint == "rodokmen init"


def test_invalid_config_is_error(tmp_path: Path) -> None:
    (tmp_path / "rodokmen.toml").write_text('name = "X"\nunknown = 1\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "config_invalid"


def test_config_values_round_trip(tmp_path: Path) -> None:
    init_project(tmp_path, 'Rodokmen "Nováků"')
    cfg = load_project(tmp_path).config
    assert cfg.name == 'Rodokmen "Nováků"'
    assert cfg.root_person is None
    assert cfg.privacy_born_from == 1915
    assert cfg.media_limit_gb == 10
    assert cfg.data_format == DATA_FORMAT


def test_init_over_a_file_is_expected_error(tmp_path: Path) -> None:
    target = tmp_path / "soubor"
    target.write_text("x")
    with pytest.raises(RodokmenError) as e:
        init_project(target, "A")
    assert e.value.code == "not_a_directory"


def test_init_inside_a_project_refuses_nested(tmp_path: Path) -> None:
    init_project(tmp_path, "A")
    with pytest.raises(RodokmenError) as e:
        init_project(tmp_path / "data" / "vnoreny", "B")
    assert e.value.code == "project_exists"
    assert not (tmp_path / "data" / "vnoreny").exists()


def test_init_below_a_file_is_expected_error(tmp_path: Path) -> None:
    (tmp_path / "soubor").write_text("x")
    with pytest.raises(RodokmenError) as e:
        init_project(tmp_path / "soubor" / "pod", "A")
    assert e.value.code == "not_a_directory"


def test_config_toml_round_trip_with_site() -> None:
    config = ProjectConfig(
        data_format=1,
        name='Rod "Ukázkový" – čeština\nřádek',
        root_person=PersonId("os-0001"),
        privacy_born_from=1920,
        media_limit_gb=3,
        uid_namespace=UUID(int=7),
        site=SiteConfig(
            title="Web \\ rodu",
            description="Popis",
            contact=ContactConfig(name="Kontakt", email="a@example.org"),
            deploy=DeployConfig(host="web.example.org", path="/srv/web rodu", url="https://rod.example.org"),
        ),
    )
    assert ProjectConfig.model_validate(tomllib.loads(config_toml(config))) == config


def test_config_toml_round_trip_with_optional_parts_missing() -> None:
    config = ProjectConfig(
        data_format=1,
        name="X",
        site=SiteConfig(title="T", contact=ContactConfig(name="N")),
    )
    assert ProjectConfig.model_validate(tomllib.loads(config_toml(config))) == config


def test_deploy_config_round_trips_through_toml() -> None:
    deploy = DeployConfig(host="web", url="https://rod.example.org")
    config = ProjectConfig(data_format=1, name="X", site=SiteConfig(title="T", deploy=deploy))
    text = config_toml(config)
    assert deploy.path == "/var/lib/rodokmen-web" and 'path = "/var/lib/rodokmen-web"' in text
    assert ProjectConfig.model_validate(tomllib.loads(text)) == config


@pytest.mark.parametrize("path", ["relativni", "/var/../etc", "/", "//", "/.", "", "/var/web\nrm"])
def test_deploy_path_is_absolute_and_not_root(path: str) -> None:
    with pytest.raises(ValidationError):
        DeployConfig(host="web", path=path, url="https://rod.example.org")


@pytest.mark.parametrize("host", ["", " ", "-oProxyCommand=x", "a b"])
def test_deploy_host_is_not_an_option_of_ssh(host: str) -> None:
    with pytest.raises(ValidationError):
        DeployConfig(host=host, url="https://rod.example.org")


def test_retired_login_table_is_ignored(tmp_path: Path) -> None:
    """A project converted before the login moved to the service still has it."""
    init_project(tmp_path, "T")
    path = tmp_path / "rodokmen.toml"
    path.write_text(path.read_text() + '[site]\ntitle = "W"\n[site.login]\nquestion = "Q?"\n', encoding="utf-8")
    site = load_project(tmp_path).config.site
    assert site == SiteConfig(title="W")


def test_init_writes_uid_namespace(tmp_path: Path) -> None:
    init_project(tmp_path / "a", "A")
    init_project(tmp_path / "b", "B")
    a, b = (load_project(tmp_path / name).config.uid_namespace for name in ("a", "b"))
    assert a is not None and a.version == 4
    assert a != b


def test_ensure_namespace_keeps_existing(tmp_path: Path) -> None:
    init_project(tmp_path, "T")
    path = tmp_path / "rodokmen.toml"
    before, stamp = path.read_bytes(), path.stat().st_mtime_ns
    project = load_project(tmp_path)
    same, created = ensure_uid_namespace(project)
    assert not created
    assert same.config == project.config
    assert (path.read_bytes(), path.stat().st_mtime_ns) == (before, stamp)


_OLD_CONFIG = "\r\n".join(
    [
        "# můj rodokmen",
        "",
        "data_format=1",
        "name   =   'Starý'  # poznámka",
        "",
        "[site]",
        'title = """',
        "Web",
        '[ne tabulka]"""',
        "",
    ]
)


@pytest.mark.parametrize("text", [_OLD_CONFIG, _OLD_CONFIG.replace("\r\n", "\n"), 'data_format = 1\nname = "X"'])
def test_ensure_namespace_adds_one_line_and_keeps_the_rest(tmp_path: Path, text: str) -> None:
    path = tmp_path / "rodokmen.toml"
    path.write_bytes(text.encode())
    path.chmod(0o640)
    mode = path.stat().st_mode  # Windows has fewer of them
    stale = load_project(tmp_path)

    project, created = ensure_uid_namespace(stale)

    namespace = project.config.uid_namespace
    assert created and namespace is not None
    newline = "\r\n" if "\r\n" in text else "\n"
    line = f'uid_namespace = "{namespace}"{newline}'.encode()
    written = path.read_bytes()
    assert written.count(line) == 1
    assert written.replace(line, b"") == text.encode()
    assert load_project(tmp_path) == project
    assert project.config == evolve(stale.config, uid_namespace=namespace)
    assert path.stat().st_mode == mode
    assert [p.name for p in tmp_path.iterdir()] == ["rodokmen.toml"]
    assert ensure_uid_namespace(stale) == (project, False)


def test_ensure_namespace_keeps_the_header_comment_on_top(tmp_path: Path) -> None:
    (tmp_path / "rodokmen.toml").write_text('# hlavička\n\ndata_format = 1\nname = "X"\n', encoding="utf-8")
    ensure_uid_namespace(load_project(tmp_path))
    lines = (tmp_path / "rodokmen.toml").read_text(encoding="utf-8").splitlines()
    assert lines[:2] == ["# hlavička", ""]
    assert lines[2].startswith("uid_namespace = ")


def test_ensure_namespace_failed_write_leaves_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "rodokmen.toml").write_text('data_format = 1\nname = "X"\n', encoding="utf-8")

    def fail(src: str, dst: str) -> None:
        raise OSError("disk plný")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        ensure_uid_namespace(load_project(tmp_path))
    assert (tmp_path / "rodokmen.toml").read_text(encoding="utf-8") == 'data_format = 1\nname = "X"\n'
    assert [p.name for p in tmp_path.iterdir()] == ["rodokmen.toml"]
