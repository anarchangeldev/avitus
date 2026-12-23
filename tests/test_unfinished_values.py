"""A stored write whose commit did not finish: the command reports what was written, not what the disk still says."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from rodokmen.cli import main
from rodokmen.model.ids import SearchId
from rodokmen.research.current import SEARCH_ENV, set_current_search
from rodokmen.storage.journal import JOURNAL
from tests.factories import search
from tests.project import make_project
from tests.test_write_path_leftovers import P, loose_data

# the journal stays with the files already replaced, or with none of them replaced yet
FAILING = ["rodokmen.storage.store.clear_journal", "rodokmen.storage.journal._run"]

type Cli = Callable[..., tuple[int, dict[str, object]]]


@pytest.fixture(autouse=True)
def no_search_from_outside(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SEARCH_ENV, raising=False)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    make_project(tmp_path, *loose_data(), search("hl-0001"))
    (tmp_path / "change.json").write_text('{"set": {"certainty": "disputed"}}', encoding="utf-8")
    (tmp_path / "scan.jpg").write_bytes(b"scan")
    finding = {"drafts": [{"kind": "note", "data": {"kind": "context", "text": "nová", "about": [P]}}]}
    (tmp_path / "finding.json").write_text(json.dumps(finding), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def cli(capsys: pytest.CaptureFixture[str]) -> Cli:
    def run(*argv: str) -> tuple[int, dict[str, object]]:
        with pytest.raises(SystemExit) as done:
            main(list(argv))
        return int(done.value.code or 0), json.loads(capsys.readouterr().out)

    return run


def _fail(*args: object, **kwargs: object) -> None:
    raise OSError(28, "No space left on device")


def stored(root: Path, kind: str, id: object) -> dict[str, object]:
    return json.loads((root / f"data/{kind}/{id}.json").read_text(encoding="utf-8"))


# command, the reported values, then where the written entity is and what it holds once the write is finished
CASES: dict[str, tuple[tuple[str, ...], dict[str, object], str, str, dict[str, object]]] = {
    "identify new": (
        ("identify", "vy-009001", "os-0001", "--reason", "shoda"),
        {"state": "accepted", "person": P},
        "identification",
        "id",
        {"state": "accepted", "person": P},
    ),
    "identify existing": (
        ("identify", "zt-9001", "--reject", "--reason", "omyl"),
        {"id": "zt-9001", "state": "rejected"},
        "identification",
        "id",
        {"state": "rejected", "reason": "omyl"},
    ),
    "identify propose": (
        ("identify", "vy-009001", "os-0001", "--propose", "--reason", "shoda"),
        {"state": "proposed", "person": P},
        "identification",
        "id",
        {"state": "proposed"},
    ),
    "prefer": (("prefer", "tv-000001"), {"changed": ["tv-000001"]}, "fact", "id", {"preferred": True}),
    "edit": (
        ("edit", "tv-000001", "change.json"),
        {"written": ["data/fact/tv-000001.json"]},
        "fact",
        "id",
        {"certainty": "disputed"},
    ),
    "candidates": (
        ("persona", "candidates", "vy-009001", "--propose"),
        {},
        "identification",
        "proposed",
        {"state": "proposed", "person": P},
    ),
    "write": (("write", "finding.json"), {"written": 1}, "note", "created", {"text": "nová"}),
    "search start": (
        ("search", "start", "Najít oddavky", "--replace"),
        {},
        "search",
        "search",
        {"goal": "Najít oddavky"},
    ),
    "search cover": (
        ("search", "cover", "--source", "zd-0001", "--thoroughness", "with_evidence"),
        {"search": "hl-0001", "coverage": 1},
        "search",
        "search",
        {"coverage": [{"source": "zd-0001", "thoroughness": "with_evidence"}]},
    ),
    "search end": (
        ("search", "end", "found", "--finding", "Je tu"),
        {"search": "hl-0001", "result": "found"},
        "search",
        "search",
        {"result": "found", "finding": "Je tu"},
    ),
    "media add": (("media", "add", "scan.jpg", "--kind", "scan"), {}, "media", "media", {"path": "scan.jpg"}),
}


@pytest.mark.parametrize("failing", FAILING, ids=["journal stays", "files not replaced"])
@pytest.mark.parametrize("name", CASES)
def test_reports_the_new_values(root: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch, name: str, failing: str) -> None:
    argv, reported, kind, key, held = CASES[name]
    set_current_search(root, SearchId("hl-0001"))
    with monkeypatch.context() as m:
        m.setattr(failing, _fail)
        code, out = cli(*argv)
    assert code == 0, out
    assert "Data jsou bezpečně uložená" in str(out["note"])
    assert {field: out[field] for field in reported} == reported
    assert (root / JOURNAL).exists()
    code, _ = cli("check", "--integrity")  # the next command completes the write
    assert code == 0 and not (root / JOURNAL).exists()
    value = out[key]  # the ID, or a list or map that holds just it
    if isinstance(value, dict):
        value = list(cast(dict[str, str], value).values())
    if isinstance(value, list):
        (value,) = cast(list[str], value)
    entity = stored(root, kind, value)
    assert {field: entity.get(field) for field in held} == held
