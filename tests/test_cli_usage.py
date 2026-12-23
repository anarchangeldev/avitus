import json

import pytest

from rodokmen.cli import main


def test_missing_option_is_json_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        main(["init"])
    assert e.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["error"] == "usage"
    assert out["hint"]


def test_unknown_option_is_json_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        main(["version", "--text"])
    assert e.value.code == 2
    assert json.loads(capsys.readouterr().out)["error"] == "usage"


def test_success_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        main(["version"])
    assert e.value.code == 0
    assert json.loads(capsys.readouterr().out)["name"] == "rodokmen"


def test_expected_error_keeps_exit_2(capsys: pytest.CaptureFixture[str], tmp_path: object) -> None:
    with pytest.raises(SystemExit) as e:
        main(["costs", "--project-dir", "/nonexistent-rodokmen-dir"])
    assert e.value.code == 2
    assert json.loads(capsys.readouterr().out)["error"] == "no_transcripts"
