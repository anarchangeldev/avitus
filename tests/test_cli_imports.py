"""Every command pays for what it imports, so a module is loaded only by the commands that need it.

The lists of loaded modules are checked, not the time, which depends on how busy the computer is."""

import subprocess
import sys
from pathlib import Path

import pytest

from rodokmen.project import init_project

HEAVY = (  # no listed command needs any of these
    "PIL",
    "rodokmen.archives.base",
    "rodokmen.exchange",
    "rodokmen.gedcom",
    "rodokmen.images",
    "rodokmen.net.client",
    "rodokmen.site",
)
NOT_FOR_HELP = (*HEAVY, "rodokmen.net", "rodokmen.queries", "rodokmen.storage.store", "rodokmen.model.kinds")
REGISTRATION = {
    "rodokmen.commands",
    "rodokmen.commands.archive_cli",
    "rodokmen.commands.brake_cli",
    "rodokmen.commands.image_cli",
    "rodokmen.commands.letters_cli",
    "rodokmen.commands.place_cli",
    "rodokmen.commands.record_cli",
    "rodokmen.commands.report_cli",
    "rodokmen.commands.search_cli",
    "rodokmen.commands.source_cli",
    "rodokmen.commands.surname_cli",
    "rodokmen.commands.tree_cli",
    "rodokmen.commands.web",
}


def loaded(cwd: Path, *argv: str) -> set[str]:
    """Modules loaded after `rodokmen <argv>` ran in a fresh interpreter."""
    code = (
        "import sys\n"
        "from rodokmen.cli import main\n"
        "try:\n"
        f"    main({list(argv)!r})\n"
        "except SystemExit as stop:\n"
        "    assert not stop.code, stop.code\n"
        "print(*sys.modules, file=sys.stderr)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, check=True)
    return set(done.stderr.split())


@pytest.mark.parametrize("argv", [("--help",), ("archive", "--help"), ("image", "--help"), ("place", "--help")])
def test_help_loads_no_command(tmp_path: Path, argv: tuple[str, ...]) -> None:
    modules = loaded(tmp_path, *argv)
    assert "rodokmen.cli" in modules
    assert modules.intersection(NOT_FOR_HELP) == set()
    assert {m for m in modules if m.startswith("rodokmen.commands")} == REGISTRATION


def test_status_loads_no_archive_and_no_picture_library(tmp_path: Path) -> None:
    init_project(tmp_path, "zkouška")
    modules = loaded(tmp_path, "status")
    assert "rodokmen.queries.status" in modules
    assert modules.intersection(HEAVY) == set()
