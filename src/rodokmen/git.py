"""The few read-only git calls the app makes (`rev-parse`, `worktree list`, `log`; never a commit)."""

import subprocess
from pathlib import Path
from typing import Final

_LOG_TIMEOUT_S: Final = 5.0


def git_output(cwd: Path, *args: str, timeout_s: float | None = None) -> str | None:
    """Stdout of `git <args>` in `cwd`; None when git is missing, fails (e.g. `cwd` is not in a repository) or
    takes longer than `timeout_s`. Bytes that are not UTF-8 are replaced."""
    try:
        out = subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout


def recent_commits(cwd: Path, path: str, count: int) -> tuple[str, ...]:
    """„date subject“ of the last commits touching `path` (relative to `cwd`), the newest first; empty without
    git, a repository or commits."""
    options = (f"-{count}", "-z", "--no-show-signature", "--date=short", "--format=%ad %s")
    out = git_output(cwd, "log", *options, "--", path, timeout_s=_LOG_TIMEOUT_S)
    return tuple(" ".join(entry.splitlines()) for entry in (out or "").split("\0") if entry)
