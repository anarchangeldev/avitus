import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.commands import skill
from rodokmen.commands.skill import MARKER_FILE, TARGET, install_skill, packaged_files
from rodokmen.errors import RodokmenError
from rodokmen.project import init_project

type Cli = Callable[[list[str]], Result]


def put(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def tree(folder: Path) -> dict[str, str]:
    files = (p for p in folder.rglob("*") if p.is_file() and p.name != MARKER_FILE)
    return {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8") for p in files}


@pytest.fixture
def packaged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "package"
    put(folder, {"SKILL.md": "nový", "reference/matriky.md": "matriky", "reference/archivy/soa.md": "soa"})
    monkeypatch.setattr(skill, "PACKAGED", folder)
    return folder


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "project"
    init_project(root, "Test")
    monkeypatch.chdir(root)
    return root


def test_the_package_has_the_skill() -> None:
    assert "SKILL.md" in packaged_files()
    assert "\nname: rodokmen\n" in (skill.PACKAGED / "SKILL.md").read_text(encoding="utf-8")


def test_install_copies_the_skill(cli: Cli, packaged: Path, project: Path) -> None:
    (packaged / ".DS_Store").write_text("x")
    r = cli(["skill", "install"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["installed"], out["removed"]) == (3, [])
    assert tree(project / TARGET) == {k: v for k, v in tree(packaged).items() if k != ".DS_Store"}


def test_again_updates_and_removes_only_what_it_installed(packaged: Path, project: Path) -> None:
    install_skill(project)
    put(project / TARGET, {"SKILL.md": "ručně změněný", "moje.md": "moje", "reference/moje.md": "taky"})
    (packaged / "reference/archivy/soa.md").unlink()
    (packaged / "SKILL.md").write_text("novější")
    assert install_skill(project).removed == ("reference/archivy/soa.md",)
    assert tree(project / TARGET) == {
        "SKILL.md": "novější", "reference/matriky.md": "matriky", "moje.md": "moje", "reference/moje.md": "taky",
    }  # fmt: skip
    assert not (project / TARGET / "reference/archivy").exists()


def test_foreign_folder_is_refused_unless_asked(cli: Cli, packaged: Path, project: Path) -> None:
    put(project / TARGET, {"SKILL.md": "cizí", "tools/aron.py": "x"})
    r = cli(["skill", "install"])
    assert r.exit_code == 2
    out = json.loads(r.stdout)
    assert out["error"] == "skill_exists" and "--replace" in out["hint"]
    assert tree(project / TARGET) == {"SKILL.md": "cizí", "tools/aron.py": "x"}
    assert cli(["skill", "install", "--replace"]).exit_code == 0
    assert tree(project / TARGET) == tree(packaged)


def test_symlinks_are_replaced_not_followed(packaged: Path, project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    put(outside, {"SKILL.md": "cizí", "matriky.md": "cizí"})
    (project / TARGET).parent.mkdir(parents=True)
    (project / TARGET).symlink_to(outside)
    with pytest.raises(RodokmenError) as caught:
        install_skill(project)
    assert str(outside) in caught.value.message  # where the link leads, or nobody finds out whose files these are
    install_skill(project, replace=True)
    (project / TARGET / "SKILL.md").unlink()
    (project / TARGET / "SKILL.md").symlink_to(outside / "SKILL.md")
    install_skill(project)
    assert tree(project / TARGET) == tree(packaged)
    assert tree(outside) == {"SKILL.md": "cizí", "matriky.md": "cizí"}


def test_marker_does_not_lead_out(packaged: Path, project: Path) -> None:
    install_skill(project)
    keep = project / ".claude/skills/jiny.md"
    keep.write_text("jiný skill")
    with (project / TARGET / MARKER_FILE).open("a") as marker:
        marker.write(f"../jiny.md\n{keep}\n")
    assert install_skill(project).removed == ()
    assert keep.exists()


def test_init_installs_the_skill(cli: Cli, packaged: Path, tmp_path: Path) -> None:
    r = cli(["init", str(tmp_path / "new"), "--name", "Nový"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert ".claude/skills/rodokmen/" in out["created"] and out["note"] is None
    assert tree(tmp_path / "new" / TARGET) == tree(packaged)


def test_init_leaves_a_foreign_skill(cli: Cli, packaged: Path, tmp_path: Path) -> None:
    put(tmp_path / "new" / TARGET, {"SKILL.md": "cizí"})
    r = cli(["init", str(tmp_path / "new"), "--name", "Nový"])
    assert r.exit_code == 0, r.stdout
    assert "--replace" in json.loads(r.stdout)["note"]
    assert tree(tmp_path / "new" / TARGET) == {"SKILL.md": "cizí"}
