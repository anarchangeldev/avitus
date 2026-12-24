from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import PersonaRole
from rodokmen.model.sources import Persona
from rodokmen.queries.godparents import godparents
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from tests.factories import persona, record, source, surname
from tests.project import make_project


def sponsor(id: str, record: str, name: str, surname_id: str) -> Persona:
    return evolve(persona(id, record, name, surname_id), role=PersonaRole.GODPARENT)


def test_who_returns_and_who_has_a_name_of_the_family(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        evolve(record("ci-000001", "zd-0001"), date=evolve(parse_cs("3. 5. 1767"), original="die 3 Maii")),
        record("ci-000002", "zd-0001"),
        *(surname(f"pj-000{n}", name, (surname_stem(name),)) for n, name in enumerate(("Novák", "Hrnčíř", "Pekař"), 1)),
        persona("vy-000001", "ci-000001", "Novák", "pj-0001"),
        sponsor("vy-000002", "ci-000002", "Novák", "pj-0001"),
        sponsor("vy-000003", "ci-000001", "Hrnčíř", "pj-0002"),
        sponsor("vy-000004", "ci-000002", "Hrnčíř", "pj-0002"),
        sponsor("vy-000005", "ci-000002", "Pekař", "pj-0003"),
    )
    with Store.open(project) as store, store.read():
        output = godparents(store, None)
    found = [(r.name, r.relatives, len(r.appearances)) for r in output.names.items]
    assert found == [("Hrnčíř", 0, 2), ("Novák", 1, 1)]
    assert "Hrnčíř (pj-0002): 2×" in output.as_text()
    assert "3. 5. 1767" in output.as_text() and "Maii" not in output.as_text()
