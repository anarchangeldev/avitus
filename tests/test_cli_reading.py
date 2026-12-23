"""rodokmen reading: a picture is read once. The archive is the one from test_cli_archive."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import Result

from rodokmen.commands.reading import run_reading_add
from tests.test_cli_archive import SampleAdapter, error, folder, sample, transport

__all__ = ["folder", "sample", "transport"]  # fixtures

type Cli = Callable[[list[str]], Result]
TEXT = json.dumps({"original": "Johann Nowak", "czech": "Jan Novák"})
IMAGE = ["archive", "image", "sample", "v1", "3"]


def add(folder: Path, frame: int = 3, *, year: int = 1799, part: str | None = None) -> None:
    run_reading_add(folder, "sample", "v1", frame, TEXT, year=year, part=part)


def output(result: Result) -> dict[str, Any]:
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_add_from_a_file_and_show(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    (folder / "text.json").write_text(TEXT, encoding="utf-8")
    command = ["reading", "add", "sample", "v1", "3", "text.json", "--year", "1799", "--part", "s. 12"]
    assert output(cli(command))["path"] == "prepisy/sample/v1/3.json"
    for where in (["3"], []):
        shown = output(cli(["reading", "show", "sample", "v1", *where]))
        assert [(r["original"], r["part"]) for r in shown["readings"]] == [("Johann Nowak", "s. 12")]


def test_a_read_picture_is_not_downloaded(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    add(folder)
    assert output(cli(IMAGE))["readings"][0]["czech"] == "Jan Novák"
    assert sample.requests == []
    assert "path" in output(cli([*IMAGE, "--fresh"]))
    assert len(sample.requests) == 1


def test_a_partly_read_picture_is_given_with_a_note(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    add(folder, part="levá strana")
    assert any("levá strana" in note for note in output(cli(IMAGE))["notes"])


def test_a_reading_is_replaced_only_on_purpose(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    add(folder)
    (folder / "text.json").write_text('{"czech": "Jan Nováček"}', encoding="utf-8")
    command = ["reading", "add", "sample", "v1", "3", "text.json", "--year", "1799"]
    assert error(cli(command))["error"] == "already_read"
    assert output(cli([*command, "--replace"]))["replaced"]
    readings = output(cli(["reading", "show", "sample", "v1", "3"]))["readings"]
    assert [r["czech"] for r in readings] == ["Jan Nováček"]


@pytest.mark.parametrize("text", ["{}", "x", '{"original": ""}', '{"text": "x"}'])
def test_wrong_input(cli: Cli, folder: Path, sample: SampleAdapter, text: str) -> None:
    (folder / "text.json").write_text(text, encoding="utf-8")
    result = cli(["reading", "add", "sample", "v1", "3", "text.json", "--year", "1799"])
    assert error(result)["error"] == "invalid_input"
    assert not (folder / "prepisy").exists()


def test_export_leaves_out_what_may_be_about_the_living(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    add(folder)
    add(folder, 4, year=1950)
    done = output(cli(["reading", "export", "--out", "vse.json"]))
    assert (done["readings"], done["withheld"]) == (1, 1)
    data = json.loads((folder / "vse.json").read_text(encoding="utf-8"))
    assert [r["frame"] for r in data["readings"]] == [3]
