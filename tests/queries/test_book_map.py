from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate, PartialDate, Period, YearRange
from rodokmen.model.enums import RecordKind, SourceKind, Thoroughness
from rodokmen.model.ids import PlaceId, SourceId
from rodokmen.model.research import Coverage, SearchTarget
from rodokmen.model.sources import Source, SourcePlace
from rodokmen.queries.book_map import book_map
from rodokmen.storage.store import Store
from tests.factories import place, search, source
from tests.project import make_project

BIRTH, MARRIAGE = RecordKind.BIRTH, RecordKind.MARRIAGE


def year(n: int) -> GenDate:
    return GenDate(original=str(n), start=PartialDate(year=n))


def book(id: str, first: int | None, last: int, *contains: RecordKind, kind: SourceKind | None = None) -> Source:
    return evolve(
        source(id),
        kind=kind or SourceKind.PARISH_REGISTER,
        places=(PlaceId("mi-0001"),),
        contains=contains,
        covers=None if first is None else Period(start=year(first), end=year(last)),
    )


def read(source: str, first: int, last: int, how: Thoroughness, *surnames: str) -> Coverage:
    return Coverage(
        source=SourceId(source),
        years=YearRange(start=first, end=last),
        thoroughness=how,
        target=SearchTarget(surnames=surnames) if surnames else None,
    )


def spans(ranges: tuple[YearRange, ...]) -> list[tuple[int, int]]:
    return [(r.start, r.end) for r in ranges]


@pytest.fixture
def store(tmp_path: Path):
    project = make_project(
        tmp_path,
        place("mi-0001", "Dolany"),
        place("mi-0002", "Lhota"),
        book("zd-0001", 1700, 1749, BIRTH, MARRIAGE),
        book("zd-0002", 1760, 1800, BIRTH),
        book("zd-0003", 1740, 1770, BIRTH, kind=SourceKind.INDEX),
        book("zd-0004", None, 0, BIRTH),
        book("zd-0005", 1900, 1910),  # nobody said what it contains
        evolve(
            search("hl-0001"),
            coverage=(
                read("zd-0001", 1700, 1710, Thoroughness.WITH_EVIDENCE, "Vrána"),
                read("zd-0001", 1705, 1720, Thoroughness.ORIENTATION, "Vrána"),
                read("zd-0002", 1790, 1850, Thoroughness.INDEX_ONLY),
            ),
        ),
    )
    with Store.open(project) as opened, opened.read():
        yield opened


def test_years_without_a_book_and_years_nobody_read(store: Store) -> None:
    output = book_map(store, "dolany", None)
    births, marriages = output.maps.items
    assert (births.kind, marriages.kind) == (BIRTH, MARRIAGE)
    assert [b.source for b in births.books] == ["zd-0001", "zd-0003", "zd-0002"]
    assert spans(births.no_book) == [(1750, 1759)]  # an index is not a book
    assert spans(births.read) == [(1700, 1710), (1790, 1800)]  # never past the end of the book
    assert spans(births.glanced) == [(1711, 1720)]
    assert spans(births.unread) == [(1721, 1749), (1760, 1789)]
    assert marriages.no_book == ()
    assert output.unclear == ("zd-0004", "zd-0005")
    text = output.as_text()
    assert "Dolany, narození 1700–1800" in text
    assert "bez knihy v databázi: 1750–1759" in text


def test_a_search_for_another_family_does_not_count(store: Store) -> None:
    births = book_map(store, "mi-0001", None, surname="Hrnčíř").maps.items[0]
    assert births.read == ()
    assert spans(births.glanced) == [(1790, 1800)]  # it does not say whom it looked for
    vrana = book_map(store, "mi-0001", None, surname="Vrána").maps.items[0]
    assert spans(vrana.read) == [(1700, 1710)]


def test_unknown_place(store: Store) -> None:
    with pytest.raises(RodokmenError):
        book_map(store, "Horany", None)
    with pytest.raises(RodokmenError) as err:
        book_map(store, "dola", None)
    assert err.value.hint == "Podobné: Dolany."
    assert book_map(store, "Lhota", None).maps.items == ()


def test_duplicate_shelfmark_and_villages_of_the_parish(tmp_path: Path) -> None:
    original = evolve(book("zd-0001", 1700, 1720, BIRTH), shelfmark="12-3", url="https://example.org/12-3")
    copy = book("zd-0002", 1715, 1730, BIRTH, kind=SourceKind.PARISH_REGISTER_DUPLICATE)
    shared = evolve(original, places=(PlaceId("mi-0001"), PlaceId("mi-0002")))
    project = make_project(tmp_path, place("mi-0001", "Dolany"), place("mi-0002", "Lhota"), shared, copy)
    with Store.open(project) as store, store.read():
        out = book_map(store, "Dolany", None)
    (births,) = out.maps.items
    assert spans(births.duplicate_only) == [(1721, 1730)]
    assert [b.duplicate for b in births.books] == [False, True]
    assert births.books[0].url == "https://example.org/12-3"
    text = out.as_text()
    assert "zd-0001 1700–1720: sign. 12-3; také Lhota" in text
    assert "zd-0002 1715–1730 (druhopis)" in text and "jen druhopis: 1721–1730" in text
    assert "archive search" not in text  # no year between the books is missing


def test_missing_volumes_say_how_to_find_them(store: Store) -> None:
    assert "archive search PORTÁL OBEC (Dolany)" in book_map(store, "Dolany", None).as_text()


def test_a_village_only_in_some_records_of_the_book(tmp_path: Path) -> None:
    def when(place: str, first: int, last: int, *kinds: RecordKind) -> SourcePlace:
        return SourcePlace(place=PlaceId(place), period=Period(start=year(first), end=year(last)), kinds=kinds)

    whole = evolve(
        book("zd-0001", 1700, 1720, BIRTH, MARRIAGE),
        places=(PlaceId("mi-0001"), PlaceId("mi-0002"), PlaceId("mi-0003")),
        place_periods=(
            when("mi-0002", 1705, 1707, BIRTH),
            when("mi-0003", 1710, 1720),
            when("mi-0003", 1702, 1703, MARRIAGE),
            when("mi-0003", 1715, 1716, MARRIAGE),
        ),
    )
    towns = [place(f"mi-000{n}", name) for n, name in enumerate(("Dolany", "Lhota", "Ves"), start=1)]
    with Store.open(make_project(tmp_path, *towns, whole)) as store, store.read():
        out = book_map(store, None, None)
    assert {(m.name, m.kind): spans(tuple(b.years for b in m.books)) for m in out.maps.items} == {
        ("Dolany", BIRTH): [(1700, 1720)],
        ("Dolany", MARRIAGE): [(1700, 1720)],
        ("Lhota", BIRTH): [(1705, 1707)],  # and no wedding from there
        ("Ves", BIRTH): [(1710, 1720)],
        ("Ves", MARRIAGE): [(1702, 1703), (1715, 1716)],
    }
    assert out.unclear == ()


def test_only_a_kind_the_book_holds(store: Store) -> None:
    period = SourcePlace(place=PlaceId("mi-0001"), period=Period(end=year(1720)), kinds=(MARRIAGE,))
    with pytest.raises(ValueError, match="contains"):
        evolve(book("zd-0009", 1700, 1720, BIRTH), place_periods=(period,))
