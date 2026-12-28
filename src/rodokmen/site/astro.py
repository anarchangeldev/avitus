"""Runs the web app's build: the template from the package, copied into the project, with Node (plan 6, task 18)."""

import hashlib
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import rodokmen
from rodokmen.errors import RodokmenError
from rodokmen.site.model import Edition
from rodokmen.system import SYSTEM

TEMPLATE: Final = Path(rodokmen.__file__).parent / "webapp"
_NODE: Final = (22, 18)
_NOT_COPIED: Final = ("node_modules", "dist", ".astro")
LANDSCAPE: Final = "krajina"
"""The folder of the project with the detailed landscape of its places, made by `webapp/scripts/relief.py`; optional."""
_RELIEF: Final = Path("src", "relief")  # where the template keeps the base of the landscape and looks for the rest
_LANDSCAPE_FILE: Final = re.compile(r"(?:mid|near)--?\d+\.\d+--?\d+\.\d+\.json|towns\.json")
INSTALLED: Final = ".rodokmen-installed"  # in node_modules: what they were installed from
_TIMEOUT_S: Final = 900
_TAIL: Final = 1500


def check_node() -> str:
    """The version of Node; too old or none raises."""
    found = shutil.which("node") if shutil.which("npm") else None
    version = ""
    if found is not None:
        version = subprocess.run([found, "--version"], capture_output=True, text=True, check=False).stdout.strip()
    m = re.match(r"v(\d+)\.(\d+)", version)
    if m is None or (int(m[1]), int(m[2])) < _NODE:
        state = f"tady je {version}" if version else "tady není"
        raise RodokmenError(
            "node_missing", f"Web potřebuje Node 22.18 nebo novější, {state}.", "nainstaluj ho z nodejs.org (LTS)"
        )
    return version


def _npm() -> str:
    """By its full path: on Windows it is `npm.cmd`, which is not found by the bare name."""
    return shutil.which("npm") or "npm"


def build_editions(web: Path, data: Mapping[Edition, Path], landscape: Path | None = None) -> dict[Edition, Path]:
    """The folder with the website for each file of data, made at once; they stay until the next build. Without the
    folder `landscape` the map draws the surroundings of places only from what the browser asks for."""
    check_node()
    site = web / "site"
    copy_template(site)
    if landscape is not None:
        add_landscape(site, landscape)
    install(site)
    npm = _npm()
    running: dict[Edition, subprocess.Popen[bytes]] = {}
    out = {edition: web / "dist" / edition.value for edition in data}
    logs = {edition: web / f"{edition.value}.log" for edition in data}
    try:
        for edition, source in data.items():
            shutil.rmtree(out[edition], ignore_errors=True)
            env = os.environ | {
                "ASTRO_TELEMETRY_DISABLED": "1",
                "RODOKMEN_SITE_DATA": str(source.resolve()),
                "RODOKMEN_SITE_DIST": str(out[edition].resolve()),
            }
            with logs[edition].open("wb") as log:
                running[edition] = subprocess.Popen(
                    [npm, "run", "build"], cwd=site, env=env, stdout=log, stderr=subprocess.STDOUT,
                    start_new_session=True, creationflags=SYSTEM.new_group,
                )  # fmt: skip
        for edition, process in running.items():
            if process.wait(timeout=_TIMEOUT_S) != 0:
                raise _failed("build_failed", f"Sestavení vydání {edition.value} selhalo", logs[edition], None)
    except subprocess.TimeoutExpired as exc:
        raise RodokmenError("build_failed", f"Sestavení webu neskončilo ani za {_TIMEOUT_S} s.") from exc
    finally:
        for process in running.values():
            if process.poll() is None:
                SYSTEM.end_group(process)  # npm and the node it started
    return out


def copy_template(site: Path) -> None:
    """The template as it is now; installed packages stay."""
    site.mkdir(parents=True, exist_ok=True)
    for old in site.iterdir():
        if old.name != "node_modules":
            shutil.rmtree(old) if old.is_dir() and not old.is_symlink() else old.unlink()
    shutil.copytree(TEMPLATE, site, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*_NOT_COPIED))


def add_landscape(site: Path, folder: Path) -> None:
    """The landscape of the project next to the base of the template; a missing folder is fine."""
    if not folder.is_dir():
        return
    files = sorted(p for p in folder.iterdir() if not p.name.startswith("."))
    if strange := [p.name for p in files if not _LANDSCAPE_FILE.fullmatch(p.name) or not p.is_file()]:
        raise RodokmenError(
            "landscape_invalid",
            f"Do složky {folder} nepatří: {', '.join(strange)}.",
            "nech v ní jen soubory, které vyrobil webapp/scripts/relief.py (mid-*.json, near-*.json, towns.json)",
        )
    for file in files:
        shutil.copyfile(file, site / _RELIEF / file.name)


def install(site: Path) -> None:
    """`npm ci`, only when the locked versions or our patches are not those installed; it needs the network."""
    stamp = site / "node_modules" / INSTALLED
    wanted = locked(site)
    if stamp.is_file() and stamp.read_text(encoding="utf-8") == wanted:
        return
    log = site.parent / "npm.log"
    with log.open("wb") as out:
        done = subprocess.run(
            [_npm(), "ci", "--include=dev", "--no-audit", "--no-fund"],
            cwd=site, stdout=out, stderr=subprocess.STDOUT, check=False,
        )  # fmt: skip
    if done.returncode != 0:
        raise _failed(
            "npm_failed", "Součásti webu se nepodařilo nainstalovat", log,
            "zkontroluj připojení k internetu a pusť rodokmen web build znovu",
        )  # fmt: skip
    stamp.write_text(wanted, encoding="utf-8")


def locked(site: Path) -> str:
    files = [site / "package-lock.json", *sorted((site / "patches").glob("*"))]
    return hashlib.sha256(b"\0".join(f.read_bytes() for f in files)).hexdigest()


def _failed(code: str, message: str, log: Path, hint: str | None) -> RodokmenError:
    said = re.sub(r"\x1b\[[0-9;]*m", "", log.read_text(encoding="utf-8", errors="replace")).strip()
    return RodokmenError(code, f"{message}:\n{said[-_TAIL:]}", hint or f"celý výpis: {log}")
