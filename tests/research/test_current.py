from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SearchId
from rodokmen.research.current import (
    CURRENT_PATH,
    SEARCH_ENV,
    SESSION_ENV,
    all_stored,
    current_path,
    current_search,
    set_current_search,
    stored_search,
)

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


def test_each_session_has_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_current_search(tmp_path, ONE)  # from a terminal, outside of any session
    monkeypatch.setenv(SESSION_ENV, "aaaa-1")
    assert current_search(tmp_path) is None
    set_current_search(tmp_path, TWO)
    monkeypatch.setenv(SESSION_ENV, "bbbb-2")
    assert current_search(tmp_path) is None
    monkeypatch.setenv(SESSION_ENV, "aaaa-1")
    assert current_search(tmp_path) == TWO
    monkeypatch.delenv(SESSION_ENV)
    assert current_search(tmp_path) == ONE
    assert sorted(id for _, id in all_stored(tmp_path)) == [ONE, TWO]


@pytest.mark.parametrize("session", ["", "../../x", "a/b", "a" * 200])
def test_a_session_that_is_no_file_name_counts_as_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: str
) -> None:
    monkeypatch.setenv(SESSION_ENV, session)
    assert current_path() == CURRENT_PATH
