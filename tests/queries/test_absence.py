from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, NameValue
from rodokmen.model.dates import Period, YearRange
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import CoordsSource, FactKind, RecordKind, Thoroughness
from rodokmen.model.ids import PersonId, PlaceId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Coverage, Search, SearchTarget
from rodokmen.model.sources import Source
from rodokmen.model.values import Coords, PersonName, PlaceRef
from rodokmen.queries.absence import AbsenceOutput, Absent, Look, Verdict, absence
from rodokmen.queries.gaps import Missing
from rodokmen.storage.store import Store
from tests.factories import evidence_chain, fact, person, place, search, source
from tests.project import make_project

READ, INDEX, GLANCE = Thoroughness.WITH_EVIDENCE, Thoroughness.INDEX_ONLY, Thoroughness.ORIENTATION


def book(id: str, at: str, first: int, last: int, *kinds: RecordKind) -> Source:
    covers = Period(start=parse_cs(str(first)), end=parse_cs(str(last)))
    return evolve(source(id), places=(PlaceId(at),), covers=covers, contains=kinds or (RecordKind.BIRTH,))


def looked(
    id: str, first: int, last: int, how: Thoroughness, *surnames: str, said: str | None = None, book: str = "zd-0002"
) -> Search:
    target = SearchTarget(surnames=surnames) if surnames else None
    coverage = Coverage(
        source=SourceId(book),
        years=YearRange(start=first, end=last),
        target=target,
        searched_for=said,
        thoroughness=how,
    )
    return evolve(search(id), goal="Najít křest", coverage=(coverage,))


def born(when: str = "1798–1801") -> list[Entity]:
    """Jan Novák, born somewhere about 1800 in Testov, which nobody read yet."""
    name = NameValue(name=PersonName(given="Jan", surname="Novák"))
    birth = EventValue(date=parse_cs(when), place=PlaceRef(place=PlaceId("mi-0001")))
    return [
        place("mi-0001", "Testov", coords=Coords(lat=50.0, lon=15.0, source=CoordsSource.MANUAL)),
        person("os-0001"),
        *evidence_chain("os-0001"),
        fact(FactKind.NAME, "tv-000001", "os-0001", value=name),
        fact(FactKind.BIRTH, "tv-000002", "os-0001", value=birth),
    ]


def ask(tmp_path: Path, *entities: Entity) -> tuple[AbsenceOutput, Absent]:
    project = make_project(tmp_path, *born(), *entities)
    with Store.open(project) as store, store.read():
        output = absence(store, project, PersonId("os-0001"))
    return output, next(e for e in output.events if e.event is Missing.BIRTH)


def looks(event: Absent) -> dict[Look, list[tuple[int, int]]]:
    return {x.look: [(r.start, r.end) for r in x.years] for x in event.villages[0].looked}


def test_each_year_counts_by_the_best_search_of_it(tmp_path: Path) -> None:
    output, event = ask(
        tmp_path,
        book("zd-0002", "mi-0001", 1790, 1800),
        looked("hl-0001", 1798, 1798, READ, "Novák"),
        looked("hl-0002", 1798, 1799, INDEX, "Novák"),
        looked("hl-0003", 1790, 1800, GLANCE, "Novák"),
    )
    assert looks(event) == {
        Look.READ: [(1798, 1798)],
        Look.INDEX: [(1799, 1799)],
        Look.GLANCED: [(1800, 1800)],
        Look.NO_BOOK: [(1801, 1801)],
    }
    assert event.villages[0].verdict is Verdict.PARTLY
    assert "1798: přečteno s doklady, není tam (hl-0001)" in output.as_text()


@pytest.mark.parametrize(
    ("how", "verdict"), [(READ, Verdict.PROVEN), (INDEX, Verdict.BY_INDEX), (GLANCE, Verdict.NOTHING)]
)
def test_only_reading_entry_by_entry_proves_it(tmp_path: Path, how: Thoroughness, verdict: Verdict) -> None:
    _, event = ask(tmp_path, book("zd-0002", "mi-0001", 1790, 1810), looked("hl-0001", 1790, 1810, how, "Novák"))
    assert event.villages[0].verdict is verdict


@pytest.mark.parametrize(
    ("search", "kinds", "look"),
    [
        (looked("hl-0001", 1790, 1810, READ, "Hrnčíř"), (), Look.UNREAD),
        (looked("hl-0001", 1790, 1810, READ, said="Hrnčíř, písmeno H"), (), Look.UNREAD),
        (looked("hl-0001", 1790, 1810, READ, said="Nováková i Novák"), (), Look.READ),
        (looked("hl-0001", 1790, 1810, READ), (), Look.UNSAID),
        (looked("hl-0001", 1790, 1810, READ, said="Novák"), (RecordKind.BIRTH, RecordKind.DEATH), Look.UNSAID),
    ],
)
def test_a_search_counts_only_for_the_family_and_the_events_it_names(
    tmp_path: Path, search: Search, kinds: tuple[RecordKind, ...], look: Look
) -> None:
    _, event = ask(tmp_path, book("zd-0002", "mi-0001", 1790, 1810, *kinds), search)
    assert list(looks(event)) == [look]


def test_years_read_for_somebody_unnamed_are_told_and_stay_unread(tmp_path: Path) -> None:
    output, event = ask(
        tmp_path,
        book("zd-0002", "mi-0001", 1790, 1810),
        looked("hl-0001", 1798, 1799, READ, said="křest Jana Nowatschka"),
        looked("hl-0002", 1800, 1800, READ, said="křest Jana Nowatschka"),
        looked("hl-0003", 1801, 1801, GLANCE, said="Hrnčíř"),
    )
    assert looks(event) == {Look.UNREAD: [(1798, 1801)]}
    assert [(r.search, r.years) for r in event.villages[0].read_for] == [
        ("hl-0001", (YearRange(start=1798, end=1799),)),
        ("hl-0002", (YearRange(start=1800, end=1800),)),
    ]
    assert "1798–1799 už někdo četl, hledal: křest Jana Nowatschka (hl-0001)" in output.as_text()


def test_a_coverage_naming_the_family_in_words_needs_no_such_line(tmp_path: Path) -> None:
    _, event = ask(
        tmp_path,
        book("zd-0002", "mi-0001", 1790, 1810),
        looked("hl-0001", 1798, 1801, READ, said="Novák"),
        looked("hl-0002", 1798, 1801, READ, said="Hrnčíř"),
        looked("hl-0003", 1798, 1801, READ, "Hrnčíř"),
    )
    assert event.villages[0].read_for == ()


def test_villages_around_that_nobody_read(tmp_path: Path) -> None:
    def near(id: str, name: str, lat: float) -> Entity:
        return place(id, name, coords=Coords(lat=lat, lon=15.0, source=CoordsSource.MANUAL))

    output, event = ask(
        tmp_path,
        near("mi-0002", "Lhotka", 50.05),
        near("mi-0003", "Podlesí", 50.03),
        near("mi-0004", "Daleko", 51.0),
        near("mi-0005", "Přečtená", 50.01),
        book("zd-0002", "mi-0002", 1790, 1810),
        book("zd-0003", "mi-0005", 1790, 1810),
        looked("hl-0001", 1790, 1810, READ, "Novák", book="zd-0003"),
    )
    assert [(n.name, n.km, n.books) for n in event.neighbours] == [("Lhotka", 6, ("zd-0002",)), ("Podlesí", 3, ())]
    assert "v okolí zbývá přečíst: Lhotka 6 km (zd-0002)" in output.as_text()
    assert "kniha z těch let v databázi není: Testov" in output.as_text()
