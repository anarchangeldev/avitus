"""Stems related through the surname register."""

from pathlib import Path

from rodokmen.queries.names import related_stems
from tests.factories import surname
from tests.project import make_project, open_store


def test_stem_itself_and_the_others_of_its_surname(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        surname("pj-0001", "Vondráček", ("vondrack", "wondrack")),
        surname("pj-0002", "Lhoták", ("lhotak",)),
    )
    with open_store(project) as store:
        assert related_stems(store, "vondrack") == {"vondrack", "wondrack"}
        assert related_stems(store, "neznam") == {"neznam"}
        assert related_stems(store, "") == frozenset()
