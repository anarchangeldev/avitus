from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.site.exceptions import EXCEPTIONS_FILE, load_exceptions, text_sha256

TEXT = "Mlýn koupil Jan Novák."


def write(root: Path, rule: str = "namesake", sha256: str = text_sha256(TEXT), reason: str = "děd") -> None:
    fields = {"entity": "za-0001", "field": "text", "rule": rule, "sha256": sha256, "reason": reason}
    lines = ["[[exception]]", *(f'{key} = "{value}"' for key, value in fields.items())]
    (root / EXCEPTIONS_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_exception_ends_when_the_text_changes(tmp_path: Path) -> None:
    write(tmp_path)
    exceptions = load_exceptions(tmp_path)
    assert exceptions.allows("za-0001", "text", "namesake", TEXT)
    assert not exceptions.allows("za-0001", "text", "namesake", TEXT + " ")


def test_exception_is_for_one_place_and_rule(tmp_path: Path) -> None:
    write(tmp_path)
    exceptions = load_exceptions(tmp_path)
    assert not exceptions.allows("za-0002", "text", "namesake", TEXT)
    assert not exceptions.allows("za-0001", "teaser", "namesake", TEXT)
    assert not exceptions.allows("za-0001", "text", "detail", TEXT)
    assert not exceptions.allows("za-0001", "text", "living_name", TEXT)


def test_no_file_allows_nothing(tmp_path: Path) -> None:
    assert not load_exceptions(tmp_path).allows("za-0001", "text", "namesake", TEXT)


@pytest.mark.parametrize("bad", [{"rule": "living_name"}, {"sha256": "abc"}, {"reason": ""}, {"reason": "  "}])
def test_invalid_exception_is_refused(tmp_path: Path, bad: dict[str, str]) -> None:
    write(tmp_path, **bad)
    with pytest.raises(RodokmenError, match=EXCEPTIONS_FILE) as error:
        load_exceptions(tmp_path)
    assert error.value.code == "exceptions_invalid"


def test_broken_toml_is_refused(tmp_path: Path) -> None:
    (tmp_path / EXCEPTIONS_FILE).write_text("[[exception", encoding="utf-8")
    with pytest.raises(RodokmenError):
        load_exceptions(tmp_path)
