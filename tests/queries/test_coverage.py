from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import RecordKind, SearchResult, Thoroughness
from rodokmen.model.ids import SearchId, SourceId
from rodokmen.model.research import Coverage, SearchTarget
from rodokmen.queries.coverage import CoverageHit, covered
from tests.factories import search, source, surname
from tests.project import make_project, open_store

BOOK, OTHER = SourceId("zd-0001"), SourceId("zd-0002")
NOVAK = SearchTarget(surnames=("novak",))


def cover(
    years: tuple[int, int] | None = (1850, 1860),
    target: SearchTarget | None = None,
    thoroughness: Thoroughness = Thoroughness.WITH_EVIDENCE,
    book: SourceId = BOOK,
) -> Coverage:
    span = YearRange(start=years[0], end=years[1]) if years else None
    return Coverage(source=book, years=span, target=target, thoroughness=thoroughness, frames="15-19")


def hits(
    tmp_path: Path,
    *coverage: Coverage,
    years: tuple[int, int] | None = None,
    surname: str | None = None,
    kind: RecordKind | None = None,
) -> tuple[CoverageHit, ...]:
    done = evolve(search("hl-0001", SearchResult.NOT_FOUND), coverage=coverage)
    span = YearRange(start=years[0], end=years[1]) if years else None
    with open_store(make_project(tmp_path, source("zd-0001"), source("zd-0002"), done)) as store:
        return covered(store, BOOK, span, surname, kind)


@pytest.mark.parametrize(
    ("years", "found"),
    [((1855, 1855), 1), ((1860, 1870), 1), ((1840, 1850), 1), ((1800, 1900), 1), ((1870, 1870), 0), (None, 1)],
)
def test_overlap_of_years(tmp_path: Path, years: tuple[int, int] | None, found: int) -> None:
    assert len(hits(tmp_path, cover(), years=years)) == found


def test_hit_says_what_was_searched(tmp_path: Path) -> None:
    assert hits(tmp_path, cover(target=NOVAK)) == (
        CoverageHit(
            search=SearchId("hl-0001"),
            years=YearRange(start=1850, end=1860),
            frames="15-19",
            thoroughness=Thoroughness.WITH_EVIDENCE,
            result=SearchResult.NOT_FOUND,
            target=NOVAK,
        ),
    )


@pytest.mark.parametrize(("surname", "found"), [("Nováková", 1), ("Novák", 1), ("Dvořák", 0), (None, 1)])
def test_surname_by_stem(tmp_path: Path, surname: str | None, found: int) -> None:
    assert len(hits(tmp_path, cover(target=NOVAK), surname=surname)) == found


def test_surname_as_written_in_the_target(tmp_path: Path) -> None:
    assert len(hits(tmp_path, cover(target=SearchTarget(surnames=("Nováková",))), surname="Novák")) == 1


def test_unknown_target_and_years_count_as_anything(tmp_path: Path) -> None:
    only_kind = SearchTarget(record_kinds=(RecordKind.BIRTH,))
    coverage = (cover(years=None), cover(target=only_kind))
    assert len(hits(tmp_path, *coverage, years=(1855, 1855), surname="Dvořák", kind=RecordKind.BIRTH)) == 2


def test_record_kind(tmp_path: Path) -> None:
    births = SearchTarget(record_kinds=(RecordKind.BIRTH, RecordKind.INDEX))
    assert hits(tmp_path, cover(target=births), kind=RecordKind.DEATH) == ()


def test_other_source_is_left_out_and_thorough_comes_first(tmp_path: Path) -> None:
    found = hits(
        tmp_path,
        cover(thoroughness=Thoroughness.ORIENTATION),
        cover(thoroughness=Thoroughness.INDEX_ONLY),
        cover(),
        cover(book=OTHER),
    )
    assert [h.thoroughness.value for h in found] == ["with_evidence", "index_only", "orientation"]


def test_unknown_source_is_an_error(tmp_path: Path) -> None:
    with open_store(make_project(tmp_path)) as store, pytest.raises(RodokmenError) as e:
        covered(store, BOOK, None, None, None)
    assert e.value.code == "not_found"


@pytest.mark.parametrize(("surname", "found"), [("???", 1), ("ЖУК", 1), ("!!!", 0), ("Novák", 0)])
def test_surname_without_a_stem_is_compared_as_written(tmp_path: Path, surname: str, found: int) -> None:
    target = SearchTarget(surnames=("???", "Жук"))
    assert len(hits(tmp_path, cover(target=target), surname=surname)) == found


@pytest.mark.parametrize(("asked", "written"), [("Wondráček", "Vondráček"), ("Vondráček", "Wondráčková")])
def test_surname_of_the_same_registry_entry(tmp_path: Path, asked: str, written: str) -> None:
    done = evolve(
        search("hl-0001", SearchResult.NOT_FOUND), coverage=(cover(target=SearchTarget(surnames=(written,))),)
    )
    register = surname("pj-0001", "Vondráček", ("vondrack", "wondrack"))
    with open_store(make_project(tmp_path, source("zd-0001"), register, done)) as store:
        assert len(covered(store, BOOK, None, asked, None)) == 1
        assert covered(store, BOOK, None, "Novák", None) == ()


@pytest.mark.parametrize(("asked", "written"), [("Kočová", "Kočí"), ("kocova", "Kočí"), ("Kočí", "Kočová")])
def test_registry_feminine_counts_as_in_find(tmp_path: Path, asked: str, written: str) -> None:
    done = evolve(
        search("hl-0001", SearchResult.NOT_FOUND), coverage=(cover(target=SearchTarget(surnames=(written,))),)
    )
    register = evolve(surname("pj-0001", "Kočí", ("koci",)), feminine="Kočová")
    with open_store(make_project(tmp_path, source("zd-0001"), register, done)) as store:
        assert len(covered(store, BOOK, None, asked, None)) == 1
        assert covered(store, BOOK, None, "Novák", None) == ()


@pytest.mark.parametrize(("asked", "written"), [("Wondráček", "Vondraczkowa"), ("Vondraczkowa", "Wondráček")])
def test_a_common_ending_is_the_same_surname(tmp_path: Path, asked: str, written: str) -> None:
    done = evolve(
        search("hl-0001", SearchResult.NOT_FOUND), coverage=(cover(target=SearchTarget(surnames=(written,))),)
    )
    register = surname("pj-0001", "Vondráček", ("vondrack", "wondrack"))
    with open_store(make_project(tmp_path, source("zd-0001"), register, done)) as store:
        assert len(covered(store, BOOK, None, asked, None)) == 1


@pytest.mark.parametrize(("asked", "written"), [("Novák", "Novakow"), ("Novakow", "Novák")])
def test_a_registered_surname_with_such_an_ending_is_another_one(tmp_path: Path, asked: str, written: str) -> None:
    done = evolve(
        search("hl-0001", SearchResult.NOT_FOUND), coverage=(cover(target=SearchTarget(surnames=(written,))),)
    )
    both = (surname("pj-0001", "Novák", ("novak",)), surname("pj-0002", "Novakow", ("novakow",)))
    with open_store(make_project(tmp_path, source("zd-0001"), *both, done)) as store:
        assert covered(store, BOOK, None, asked, None) == ()
