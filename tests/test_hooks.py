import json
import os
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.commands.hooks import HOOK_NAMES, run_hooks_install
from rodokmen.errors import RodokmenError
from rodokmen.project import init_project
from tests.gitutil import commit_all, git, init_repo, isolate_git

MARKER = "# rodokmen-hook v1"


@pytest.fixture
def git_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    isolate_git(monkeypatch)
    root = tmp_path / "repo"
    init_project(root, "Test")
    init_repo(root)
    return root


def hooks_dir(root: Path) -> Path:
    return root / ".git" / "hooks"


def test_install_writes_executable_hooks(git_project: Path) -> None:
    out = run_hooks_install(git_project)
    assert out.installed == HOOK_NAMES == ("post-merge", "post-rewrite")
    for name in HOOK_NAMES:
        path = hooks_dir(git_project) / name
        text = path.read_text(encoding="utf-8")
        assert text.startswith("#!/bin/sh\n") and MARKER in text and "check --integrity" in text
        assert text.rstrip().endswith("exit 0")
        assert path.stat().st_mode & stat.S_IXUSR


def test_reinstall_overwrites_own_hook(git_project: Path) -> None:
    path = hooks_dir(git_project) / "post-merge"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{MARKER}: stará verze\n", encoding="utf-8")
    run_hooks_install(git_project)
    assert "check --integrity" in path.read_text(encoding="utf-8")


def test_foreign_hook_not_overwritten(git_project: Path) -> None:
    path = hooks_dir(git_project) / "post-rewrite"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho cizí\n", encoding="utf-8")
    with pytest.raises(RodokmenError) as e:
        run_hooks_install(git_project)
    assert e.value.code == "hook_exists" and "post-rewrite" in e.value.message
    assert path.read_text(encoding="utf-8") == "#!/bin/sh\necho cizí\n"
    assert not (hooks_dir(git_project) / "post-merge").exists()  # nothing installed


def test_hooks_path_respected(git_project: Path) -> None:
    git(git_project, "config", "core.hooksPath", "githooks")
    run_hooks_install(git_project)
    assert (git_project / "githooks" / "post-merge").is_file()


def test_install_outside_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    isolate_git(monkeypatch)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    init_project(tmp_path / "p", "Test")
    with pytest.raises(RodokmenError) as e:
        run_hooks_install(tmp_path / "p")
    assert e.value.code == "not_git"


def test_cli_hooks_install(
    cli: Callable[[list[str]], Result], git_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(git_project)
    r = cli(["hooks", "install"])
    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout) == {"installed": ["post-merge", "post-rewrite"]}
    assert os.access(hooks_dir(git_project) / "post-merge", os.X_OK)


@pytest.mark.parametrize(
    ("code", "expected"), [(0, ""), (3, "porušenou integritu"), (2, "kontrola integrity selhala (kód 2)")]
)
def test_hook_message_depends_on_exit_code(git_project: Path, code: int, expected: str) -> None:
    run_hooks_install(git_project)
    fake = git_project.parent / "bin"
    fake.mkdir()
    (fake / "rodokmen").write_text(f"#!/bin/sh\nexit {code}\n", encoding="utf-8")
    (fake / "rodokmen").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    hook = hooks_dir(git_project) / "post-merge"
    done = subprocess.run([str(hook)], cwd=git_project, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0
    assert (expected in done.stderr) if expected else done.stderr == ""
    assert code != 2 or "porušenou" not in done.stderr


def test_project_in_a_subfolder_is_checked_from_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """git runs the hook from the root of the work tree; a name with spaces and an apostrophe must survive."""
    isolate_git(monkeypatch)
    repo = tmp_path / "repo"
    root = repo / "rod O'Testů" / "data"
    init_project(root, "Test")
    init_repo(repo)
    run_hooks_install(root)
    done, seen = run_hook(repo, tmp_path)
    assert (done.returncode, done.stderr, seen) == (0, "", f"{root.resolve()}\n")


def test_real_merge_checks_the_project_in_a_subfolder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    isolate_git(monkeypatch)
    repo = tmp_path / "repo"
    init_project(repo / "sub dir", "Test")
    init_repo(repo)
    commit_all(repo, "start")
    git(repo, "worktree", "add", "-q", "-b", "side", str(tmp_path / "wt"))
    (repo / "note.txt").write_text("x", encoding="utf-8")
    commit_all(repo, "note")
    run_hooks_install(repo / "sub dir")
    done = git(tmp_path / "wt", "merge", "--no-ff", "-m", "merge", "main")  # the hook is shared with the worktree
    assert "není" not in done.stderr and "selhala" not in done.stderr, done.stderr
    assert (tmp_path / "wt" / "sub dir" / ".rodokmen" / "index.sqlite").is_file()  # the check ran there


def test_hook_without_the_project_folder_only_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    isolate_git(monkeypatch)
    repo = tmp_path / "repo"
    init_project(repo / "sub", "Test")
    init_repo(repo)
    run_hooks_install(repo / "sub")
    (repo / "sub" / "rodokmen.toml").unlink()
    done, seen = run_hook(repo, tmp_path)
    assert (done.returncode, seen) == (0, "")
    assert "sub" in done.stderr and "přeskakuju" in done.stderr


@pytest.mark.parametrize(("first", "second"), [("a", "b"), (".", "b"), ("a", ".")])
def test_second_project_does_not_take_the_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str, second: str
) -> None:
    isolate_git(monkeypatch)
    repo = tmp_path / "repo"
    for folder in sorted((first, second), key=lambda f: f == "."):  # init refuses a project inside another
        init_project(repo / folder, "Test")
    init_repo(repo)
    run_hooks_install(repo / first)
    before = (hooks_dir(repo) / "post-merge").read_text(encoding="utf-8")
    with pytest.raises(RodokmenError) as e:
        run_hooks_install(repo / second)
    assert e.value.code == "hook_exists" and "jin" in e.value.message
    assert (hooks_dir(repo) / "post-merge").read_text(encoding="utf-8") == before
    run_hooks_install(repo / first)  # its own hook it may rewrite


def test_hook_of_a_moved_project_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    isolate_git(monkeypatch)
    repo = tmp_path / "repo"
    init_project(repo / "old", "Test")
    init_repo(repo)
    run_hooks_install(repo / "old")
    (repo / "old").rename(repo / "new")
    run_hooks_install(repo / "new")
    _, seen = run_hook(repo, tmp_path)
    assert seen == f"{(repo / 'new').resolve()}\n"


def test_relative_hooks_path_counts_from_the_root_of_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch)
    repo = tmp_path / "repo"
    init_project(repo / "sub", "Test")
    init_repo(repo)
    git(repo, "config", "core.hooksPath", "githooks")
    run_hooks_install(repo / "sub")
    assert (repo / "githooks" / "post-merge").is_file()
    assert not (repo / "sub" / "githooks").exists()


def run_hook(repo: Path, tmp_path: Path) -> tuple[subprocess.CompletedProcess[str], str]:
    """The hook as git runs it (from the root), with a fake `rodokmen` that notes its folder."""
    fake, seen = tmp_path / "bin", tmp_path / "seen"
    fake.mkdir(exist_ok=True)
    (fake / "rodokmen").write_text(f'#!/bin/sh\npwd -P > "{seen}"\n', encoding="utf-8")
    (fake / "rodokmen").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    hook = hooks_dir(repo) / "post-merge"
    done = subprocess.run([str(hook)], cwd=repo, env=env, capture_output=True, text=True, check=False)
    return done, seen.read_text(encoding="utf-8") if seen.exists() else ""
