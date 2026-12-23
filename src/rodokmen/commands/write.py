"""rodokmen write: a whole finding at once."""

from pathlib import Path

from rodokmen import clock
from rodokmen.model.ids import Agent
from rodokmen.project import load_project
from rodokmen.storage.store import Store
from rodokmen.write.apply import FindingResult, apply_finding, parse_finding


def run_write(start: Path, data: bytes, by: str) -> FindingResult:
    finding = parse_finding(data)
    with Store.open(load_project(start)) as store:
        return apply_finding(store, finding, Agent(by), clock.now())
