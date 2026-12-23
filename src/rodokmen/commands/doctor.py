"""rodokmen doctor: what is missing for the app to work here."""

import os
import shutil
import sys
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from rodokmen.commands.brake import open_brake
from rodokmen.errors import RodokmenError
from rodokmen.net.brake import INVALID_TIME, StoppedSite
from rodokmen.net.cache import ImageCache, cache_limit, cache_root
from rodokmen.net.state import StateStore, peek_state_dir, preferred_dir
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.site.astro import check_node


class CheckStatus(StrEnum):
    OK = "ok"
    WARN = "warn"
    ERROR = "error"


class Check(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    status: CheckStatus
    detail: str
    hint: str | None = None


class DoctorOutput(Output):
    checks: list[Check]

    def as_text(self) -> str:
        return "\n".join(
            f"{c.status.value:5} {c.name}: {c.detail}" + (f" → {c.hint}" if c.hint else "") for c in self.checks
        )


def _python() -> Check:
    version = ".".join(map(str, sys.version_info[:3]))
    ok = sys.version_info >= (3, 13)
    return Check(
        name="python",
        status=CheckStatus.OK if ok else CheckStatus.ERROR,
        detail=version,
        hint=None if ok else "nainstaluj Python 3.13 nebo novější (uv python install 3.13)",
    )


def _node() -> Check:
    try:
        return Check(name="node", status=CheckStatus.OK, detail=check_node())
    except RodokmenError as err:  # only the website needs it
        return Check(name="node", status=CheckStatus.WARN, detail=err.message, hint=err.hint)


def _pillow() -> Check:
    try:
        from PIL import Image
    except ImportError as err:
        return Check(name="pillow", status=CheckStatus.ERROR, detail=str(err), hint="spusť uv sync")
    return Check(name="pillow", status=CheckStatus.OK, detail=Image.__version__)


def _curl() -> Check:
    curl = shutil.which("curl")
    if curl:
        return Check(name="curl", status=CheckStatus.OK, detail=curl)
    return Check(
        name="curl",
        status=CheckStatus.WARN,
        detail="nenalezen (potřeba jen pro rodokmen brake curl)",
        hint="nainstaluj curl",
    )


def _brake(start: Path) -> Check:
    """State folder and stopped sites; only reads, nothing is created or sent."""
    preferred = folder = preferred_dir()
    try:
        folder = peek_state_dir()
        store = StateStore(folder, preferred)
        status = open_brake(start, packaged_fallback=True, store=store).brake.status()
        stopped = status.stopped
        damaged = store.damaged()
    except OSError as err:
        return Check(
            name="brake",
            status=CheckStatus.WARN,
            detail=f"stav brzdy v {folder} nejde přečíst ({err.strerror})",
            hint="zkontroluj práva složky",
        )
    except Exception as err:  # whatever is wrong with the brake, the other checks have to be shown
        hint = err.hint if isinstance(err, RodokmenError) else None
        return Check(name="brake", status=CheckStatus.WARN, detail=str(err), hint=hint)
    problems: list[str] = []
    hints: list[str] = []
    if folder != preferred:
        instead = f"stav jde do {folder}" if folder else "stav je jen v paměti procesu"
        problems.append(f"do {preferred} nejde zapisovat, {instead}")
        hints.append("zkontroluj práva složky nebo proměnnou RODOKMEN_BRAKE_STATE")
    if damaged:
        problems.append(f"poškozené soubory stavu (mohly držet stopku): {', '.join(damaged)}")
        hints.append(f"zkontroluj je ve složce {folder}")
    if status.unreadable:
        unreadable = ", ".join(f"{site.site} ({site.reason})" for site in status.unreadable)
        problems.append(f"nejde přečíst stav webů, můžou být zastavené: {unreadable}")
        hints.append(f"zkontroluj práva souborů ve složce {folder}")
    if nonsense := [s for s in stopped if s.until_text == INVALID_TIME]:
        problems.extend(f"{s.site} má v souboru stavu nesmyslný čas stopky ({s.reason})" for s in nonsense)
        hints.append(f"zkontroluj soubory {', '.join(f'{s.site}.json' for s in nonsense)} ve složce {folder}")
    if timed := [s for s in stopped if s.until_text != INVALID_TIME]:
        problems.append(f"zastaveno: {', '.join(map(_stop_text, timed))}")
        hints.append("do té doby se na zastavený web neptej, podrobnosti: rodokmen brake status")
    if problems:
        return Check(name="brake", status=CheckStatus.WARN, detail="; ".join(problems), hint="; ".join(hints))
    return Check(name="brake", status=CheckStatus.OK, detail=f"stav v {folder}, nic zastaveného")


def _stop_text(stop: StoppedSite) -> str:
    return f"{stop.site} do {stop.until_text} ({stop.reason})"


def _folder_problem(folder: Path) -> str | None:
    """Why the existing or future folder cannot be used; a missing one is fine."""
    try:
        if any(p.is_symlink() and not p.exists() for p in (folder, *folder.parents)):
            return "odkaz vede nikam"
        with os.scandir(folder):
            return None
    except FileNotFoundError:
        return None
    except OSError as err:
        return err.strerror


def _image_cache() -> Check:
    try:
        root = cache_root()
        if problem := _folder_problem(root):
            return Check(
                name="image_cache",
                status=CheckStatus.WARN,
                detail=f"složku {root} nejde použít ({problem})",
                hint="oprav ji nebo nastav jinou v proměnné RODOKMEN_SNIMKY",
            )
        usage = ImageCache(root, cache_limit()).usage()
    except RodokmenError as err:
        return Check(name="image_cache", status=CheckStatus.WARN, detail=err.message, hint=err.hint)
    detail = f"{root}: {usage.bytes / 1024**2:.0f} MB z {usage.limit / 1024**3:g} GB"
    return Check(name="image_cache", status=CheckStatus.OK, detail=detail)


def _project(start: Path) -> Check:
    try:
        project = load_project(start)
    except RodokmenError as err:
        status = CheckStatus.WARN if err.code == "project_not_found" else CheckStatus.ERROR
        return Check(name="project", status=status, detail=err.message, hint=err.hint)
    return Check(name="project", status=CheckStatus.OK, detail=f"{project.config.name} ({project.root})")


def run_doctor(start: Path) -> DoctorOutput:
    return DoctorOutput(checks=[_python(), _node(), _pillow(), _curl(), _brake(start), _image_cache(), _project(start)])
