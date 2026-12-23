"""Git helpers for tests that need a real repository (hooks, worktrees, merges)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

GIT_USER = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")


def isolate_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """No global or system git config (a global core.hooksPath must not receive test hooks)."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git with the venv's bin dir first on PATH, so hooks find `rodokmen`."""
    env = os.environ | {"PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    return subprocess.run(["git", *GIT_USER, *args], cwd=cwd, check=True, capture_output=True, text=True, env=env)


def init_repo(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")


def commit_all(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
