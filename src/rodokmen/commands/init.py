"""rodokmen init: create a new project folder, with the skill for Claude in it."""

from pathlib import Path

from rodokmen.commands.skill import MARKER_FILE, SETTINGS, TARGET, install_skill
from rodokmen.errors import RodokmenError
from rodokmen.output import with_note
from rodokmen.project import InitOutput, init_project


class InitCommandOutput(InitOutput):
    note: str | None = None  # what of the things for Claude is not there

    def as_text(self) -> str:
        return with_note(f"Projekt je v {self.root}, založeno: {', '.join(self.created)}", self.note)


def run_init(path: Path, name: str) -> InitCommandOutput:
    """A folder with a foreign skill still becomes a project; the skill stays as it was."""
    made = init_project(path, name)
    had_marker = (made.root / TARGET / MARKER_FILE).exists()
    try:
        installed = install_skill(made.root)
    except RodokmenError as err:
        if err.code != "skill_exists":
            raise
        return InitCommandOutput(**made.model_dump(), note=f"Skill jsem nenainstaloval: {err.message} {err.hint}")
    created = made.created if had_marker else [*made.created, f"{TARGET.as_posix()}/"]
    if installed.guard_added:
        created = [*created, SETTINGS.as_posix()]
    return InitCommandOutput(root=made.root, created=created, note=installed.note)
