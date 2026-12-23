"""Helpers that more commands share."""

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from rodokmen.model.enums import Thoroughness
from rodokmen.model.ids import SearchId, SourceId
from rodokmen.model.research import Coverage, Search
from rodokmen.project import init_project, load_project
from rodokmen.queries.coverage import coverages_of
from rodokmen.storage.store import Store
from tests.factories import attr


def test_store_closes_itself_at_the_end_of_a_with_block(tmp_path: Path) -> None:
    init_project(tmp_path, "zkouška")
    with pytest.raises(KeyError), Store.open(load_project(tmp_path)) as store:
        store.conn.execute("select 1")
        raise KeyError
    with pytest.raises(sqlite3.ProgrammingError):
        store.conn.execute("select 1")


def test_coverages_of_a_source_keep_the_order_of_the_searches_and_of_their_coverages() -> None:
    wanted, other = SourceId("zd-0001"), SourceId("zd-0002")
    searches = [_search("hl-0002", wanted, other, wanted), _search("hl-0001", other), _search("hl-0003", wanted)]
    found = [(search.id, coverage.frames) for search, coverage in coverages_of(searches, wanted)]
    assert found == [("hl-0002", "1"), ("hl-0002", "3"), ("hl-0003", "1")]


def _search(id: str, *sources: SourceId) -> Search:
    coverage = tuple(
        Coverage(source=source, frames=str(n), thoroughness=Thoroughness.ORIENTATION)
        for n, source in enumerate(sources, 1)
    )
    return Search(id=SearchId(id), goal="zkouška", started=date(2026, 1, 2), coverage=coverage, attribution=attr())
