"""rodokmen hooks install: git hooks that run `check --integrity` after a merge or rebase (typy.md 9.1).

The hook only warns (exit 0): a broken database is then held by the write gate of `Store` (plan 2 decision 5)."""

import os
import shlex
from pathlib import Path
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.git import git_output
from rodokmen.output import Output
from rodokmen.project import CONFIG_FILE, load_project

HOOK_NAMES: Final = ("post-merge", "post-rewrite")
MARKER = "# rodokmen-hook v1"
_PROJECT_MARKER: Final = "# složka projektu: "  # only in a hook of a project below the root of the repository


def hook_script(folder: str) -> str:
    """The hook of the project in `folder`, relative to the root of the work tree ("" = the root itself). Git runs
    these hooks in that root, so the path holds in every worktree."""
    enter = ""
    if folder:
        here, config = shlex.quote(f"./{folder}"), shlex.quote(f"./{folder}/{CONFIG_FILE}")
        missing = shlex.quote(
            f"rodokmen: ve složce {folder} není projekt, kontrolu integrity přeskakuju"
            " (po přesunu projektu spusť `rodokmen hooks install` znovu)"
        )
        enter = f"""{_PROJECT_MARKER}{folder}
if [ ! -f {config} ]; then
  printf '%s\\n' {missing} >&2
  exit 0
fi
cd {here} || exit 0
"""
    return f"""#!/bin/sh
{MARKER}: kontrola integrity po sloučení větví (typy.md 9.1)
{enter}rodokmen --text check --integrity
code=$?
if [ "$code" -eq 3 ]; then
  echo "rodokmen: databáze má porušenou integritu – oprav ji před dalším zápisem" >&2
elif [ "$code" -ne 0 ]; then
  echo "rodokmen: kontrola integrity selhala (kód $code) – viz chybu výš" >&2
fi
exit 0
"""


class HooksOutput(Output):
    installed: tuple[str, ...]

    def as_text(self) -> str:
        return "Nainstalované hooky: " + ", ".join(self.installed)


def _rev_parse(cwd: Path, *args: str) -> str:
    """One line of `git rev-parse`; only its newline is cut, a folder name may end with a space."""
    out = git_output(cwd, "rev-parse", *args)
    if out is None:
        raise RodokmenError("not_git", f"{cwd} není v repozitáři gitu, hooky nemám kam dát.", "git init")
    return out.removesuffix("\n")


def hooks_dir(top: Path) -> Path:
    """`git rev-parse --git-path hooks` (respects `core.hooksPath` and worktrees). Asked in the root of the work
    tree: a relative `core.hooksPath` counts from there."""
    path = Path(_rev_parse(top, "--git-path", "hooks"))
    return path if path.is_absolute() else top / path


def _our_folder(path: Path) -> str | None:
    """The project folder of our hook ("" = the root); None for a foreign or unreadable one."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if not any(line.startswith(MARKER) for line in lines):
        return None
    return next((line.removeprefix(_PROJECT_MARKER) for line in lines if line.startswith(_PROJECT_MARKER)), "")


def _check_hooks(hooks: Path, top: Path, folder: str) -> None:
    """Refuse to overwrite a foreign hook, or ours of another project that is still there."""
    there = [hooks / name for name in HOOK_NAMES if (hooks / name).exists()]
    if foreign := [path for path in there if _our_folder(path) is None]:
        raise RodokmenError(
            "hook_exists",
            f"Hook {', '.join(map(str, foreign))} už existuje a není náš; nic jsem nezměnil.",
            "přidej do něj řádek `rodokmen --text check --integrity` sám, nebo ho přesuň a spusť příkaz znovu",
        )
    for path in there:
        other = _our_folder(path)
        if other is not None and other != folder and (top / other / CONFIG_FILE).is_file():
            raise RodokmenError(
                "hook_exists",
                f"Hook {path} už kontroluje jiný projekt v tomhle repozitáři ({top / other}); nic jsem nezměnil.",
                "repozitář má jeden hook: dej projekt do vlastního repozitáře, nebo ho po sloučení kontroluj ručně "
                "(`rodokmen check --integrity` v jeho složce)",
            )


def run_hooks_install(start: Path) -> HooksOutput:
    """Install both hooks, or none: a foreign hook (without our marker line) is never overwritten."""
    root = load_project(start, check_format=False).root
    top = Path(_rev_parse(root, "--show-toplevel"))
    folder = _rev_parse(root, "--show-prefix").removesuffix("/")
    if "\n" in folder or "\r" in folder:
        raise RodokmenError("bad_path", f"Cesta k projektu má v názvu konec řádku: {folder!r}.", "přejmenuj složku")
    hooks = hooks_dir(top)
    _check_hooks(hooks, top, folder)
    hooks.mkdir(parents=True, exist_ok=True)
    for name in HOOK_NAMES:
        path = hooks / name
        path.write_text(hook_script(folder), encoding="utf-8", newline="\n")
        os.chmod(path, 0o755)
    return HooksOutput(installed=HOOK_NAMES)
