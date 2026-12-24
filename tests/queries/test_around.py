from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import DetailKind, PersonaRole
from rodokmen.model.ids import PersonId, PlaceId
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import PlaceDetail, PlaceRef
from rodokmen.queries.around import AroundOutput, Way, around
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from tests.factories import identification, person, persona, place, record, source, surname
from tests.project import make_project

NAMES = {"Novák": "pj-0001", "Hrnčíř": "pj-0002", "Pekař": "pj-0003", "Mlynář": "pj-0004"}


def written(id: str, year: int) -> Record:
    return evolve(record(id, "zd-0001"), date=parse_cs(str(year)))


def who(id: str, record: str, name: str, role: PersonaRole, house: str | None = None, given: str = "Jan") -> Persona:
    found = evolve(persona(id, record, name, NAMES[name]), role=role)
    names = (evolve(found.names[0], given=given, original=f"{given} {name}"),)
    home = PlaceDetail(kind=DetailKind.RESIDENCE, value=PlaceRef(place=PlaceId("mi-0001"), house_number=house))
    return evolve(found, names=names, details=(home,) if house else ())


def test_godparents_and_neighbours_of_one_person(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        place("mi-0001", "Testov"),
        *(surname(id, name, (surname_stem(name),)) for name, id in NAMES.items()),
        person("os-0001"),
        *(written(f"ci-00000{n}", 1800 + n) for n in (1, 2, 3)),
        who("vy-000001", "ci-000001", "Novák", PersonaRole.FATHER, "4"),
        who("vy-000002", "ci-000002", "Novák", PersonaRole.FATHER),
        identification("zt-0001", "vy-000001", "os-0001"),
        identification("zt-0002", "vy-000002", "os-0001"),
        who("vy-000003", "ci-000001", "Hrnčíř", PersonaRole.GODPARENT, given="Josef"),
        who("vy-000004", "ci-000003", "Hrnčíř", PersonaRole.GROOM, "4", given="Joseph"),
        who("vy-000005", "ci-000001", "Pekař", PersonaRole.WITNESS),
        who("vy-000006", "ci-000002", "Pekař", PersonaRole.WITNESS, given="Johann"),
        who("vy-000007", "ci-000002", "Mlynář", PersonaRole.WITNESS),
        who("vy-000008", "ci-000002", "Mlynář", PersonaRole.PRIEST, given="Karel"),
        who("vy-000009", "ci-000002", "Novák", PersonaRole.CHILD, given="Karel"),
    )

    def ask(limit: int | None) -> AroundOutput:
        with Store.open(project) as store, store.read():
            return around(store, PersonId("os-0001"), limit)

    output = ask(10)
    assert [(c.name, c.ways, len(c.records)) for c in output.company.items] == [
        ("Josef Hrnčíř", (Way.RECORD, Way.HOUSE), 2),
        ("Jan Pekař", (Way.RECORD,), 2),
    ]
    assert output.once == 1  # neither the priest nor the child of the family
    text = output.as_text()
    assert "** Josef Hrnčíř: 2× zápis 1801–1803, za kmotra, ženich, dům Testov č. 4 (ci-000001, ci-000003)" in text
    assert [c.name for c in ask(None).company.items][-1] == "Jan Mlynář"
