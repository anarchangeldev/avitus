import json
from pathlib import Path

import pytest

from rodokmen.cli import main
from rodokmen.model.base import evolve
from rodokmen.model.enums import PathMode, PathState
from rodokmen.model.ids import PersonId
from rodokmen.model.research import ResearchPath
from rodokmen.queries.next import NextOutput, next_paths
from rodokmen.storage.store import Store
from tests.factories import lead, person
from tests.project import make_project


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    with pytest.raises(SystemExit) as exc:
        main(list(args))
    return int(exc.value.code or 0), capsys.readouterr().out


@pytest.fixture
def project_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    paths = tuple(ResearchPath(text=f"cesta {i}", mode=PathMode.ONLINE, state=PathState.OPEN) for i in range(12))
    make_project(tmp_path, person("os-0001"), evolve(lead("st-0001"), family=PersonId("os-0001"), paths=paths))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_next_clips_to_ten_and_detail_keeps_all(project_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = _run(capsys, "next", "--family", "os-0001")
    ready = json.loads(out)["ready"]
    assert (code, len(ready["items"]), ready["more"]) == (0, 10, 2)
    code, out = _run(capsys, "next", "--detail")
    ready = json.loads(out)["ready"]
    assert (code, len(ready["items"]), ready["more"]) == (0, 12, 0)


@pytest.mark.parametrize(
    ("family", "error"), [("os-12", "bad_id"), ("os-0099", "not_found"), ("st-0001", "wrong_kind")]
)
def test_next_refuses_a_family_that_is_not_a_person(
    project_dir: Path, capsys: pytest.CaptureFixture[str], family: str, error: str
) -> None:
    code, out = _run(capsys, "next", "--family", family)
    assert (code, json.loads(out)["error"]) == (2, error)


def test_next_reads_one_state(
    project_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []

    def spy(store: Store, family: PersonId | None, limit: int | None) -> NextOutput:
        seen.append(store.conn.in_transaction)
        return next_paths(store, family, limit)

    monkeypatch.setattr("rodokmen.commands.next.next_paths", spy)
    assert _run(capsys, "next")[0] == 0
    assert seen == [True]
