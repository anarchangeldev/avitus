"""rodokmen status: what a work session starts with."""

from pathlib import Path

from rodokmen.project import load_project
from rodokmen.queries.status import StatusOutput, status
from rodokmen.queries.views import DEFAULT_LIMIT
from rodokmen.storage.store import Store


def run_status(start: Path, detail: bool) -> StatusOutput:
    project = load_project(start)
    with Store.open(project) as store:
        return status(store, project, None if detail else DEFAULT_LIMIT)
