import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.commands import skill
from rodokmen.commands.skill import HOOKS, MARKER_FILE, SETTINGS, TARGET, install_skill, packaged_files
from rodokmen.errors import RodokmenError
from rodokmen.project import init_project
from rodokmen.system import SYSTEM
from tests.programs import put_program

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
    assert {".claude/skills/rodokmen/", ".claude/settings.json"} <= set(out["created"]) and out["note"] is None
    assert tree(tmp_path / "new" / TARGET) == tree(packaged)


def test_init_leaves_a_foreign_skill(cli: Cli, packaged: Path, tmp_path: Path) -> None:
    put(tmp_path / "new" / TARGET, {"SKILL.md": "cizí"})
    r = cli(["init", str(tmp_path / "new"), "--name", "Nový"])
    assert r.exit_code == 0, r.stdout
    assert "--replace" in json.loads(r.stdout)["note"]
    assert tree(tmp_path / "new" / TARGET) == {"SKILL.md": "cizí"}


def _guard(command: str, *, cwd: Path) -> str:
    """What the hook written into a new project answers, started as Claude Code does it."""
    [first, *_] = json.loads((cwd / SETTINGS).read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    program = cwd / "bin"
    put_program(program, "rodokmen", f'"{Path(sys.executable).as_posix()}" -m rodokmen "$@"')
    env = {**os.environ, "PATH": f"{program}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(
        [SYSTEM.find_bash(), "-c", first["hooks"][0]["command"]],
        input=event, cwd=cwd, env=env, capture_output=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_new_project_is_guarded(packaged: Path, project: Path) -> None:
    out = install_skill(project)
    assert out.guard_added and out.note is None
    assert '"deny"' in _guard("curl http://archiv.invalid/kniha", cwd=project)
    assert _guard("git status", cwd=project) == ""
    again = install_skill(project)
    assert not again.guard_added and again.note is None


def test_guard_finds_the_application_out_of_path() -> None:
    """The Claude application does not start from a shell: its PATH may lack the folder of uv."""
    groups = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"].values()
    commands = [hook["command"] for steps in groups for group in steps for hook in group["hooks"]]
    assert len(commands) == 3 and all(
        c.startswith('PATH="$PATH:$HOME/.local/bin" rodokmen brake guard') for c in commands
    )


@pytest.mark.parametrize("mine", ['{"model": "opus"}', "rozbité", '{"hooks": "rodokmen brake guard"}'])
def test_settings_of_the_person_stay(packaged: Path, project: Path, mine: str) -> None:
    put(project, {".claude/settings.json": mine})
    out = install_skill(project)
    assert not out.guard_added and out.note is not None and str(HOOKS) in out.note
    assert (project / SETTINGS).read_text(encoding="utf-8") == mine
