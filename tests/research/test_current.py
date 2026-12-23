from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SearchId
from rodokmen.research.current import CURRENT_PATH, SEARCH_ENV, current_search, set_current_search, stored_search

ONE, TWO = SearchId("hl-0001"), SearchId("hl-0002")


@pytest.fixture(autouse=True)
def no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SEARCH_ENV, raising=False)


def test_set_and_clear(tmp_path: Path) -> None:
    assert current_search(tmp_path) is None
    set_current_search(tmp_path, ONE)
    set_current_search(tmp_path, TWO)
    assert current_search(tmp_path) == TWO
    assert [p.name for p in (tmp_path / ".rodokmen").iterdir()] == ["current_search"]  # no temporary file left
    set_current_search(tmp_path, None)
    set_current_search(tmp_path, None)
    assert current_search(tmp_path) is None


def test_environment_overrides_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_current_search(tmp_path, ONE)
    monkeypatch.setenv(SEARCH_ENV, "hl-0002")
    assert current_search(tmp_path) == TWO and stored_search(tmp_path) == ONE
    set_current_search(tmp_path, None)
    assert current_search(tmp_path) == TWO
    monkeypatch.setenv(SEARCH_ENV, "")  # empty = not set
    assert current_search(tmp_path) is None


def test_invalid_id_names_the_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".rodokmen").mkdir()
    (tmp_path / CURRENT_PATH).write_text("os-0001\n", encoding="utf-8")
    with pytest.raises(RodokmenError) as e:
        current_search(tmp_path)
    assert e.value.code == "bad_current_search" and CURRENT_PATH in e.value.message
    monkeypatch.setenv(SEARCH_ENV, "nic")
    with pytest.raises(RodokmenError) as e:
        current_search(tmp_path)
    assert SEARCH_ENV in e.value.message
