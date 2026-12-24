"""What is missing on the line of an invented family."""

from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import PlaceParent
from rodokmen.model.conclusions import CoupleEvent, EventValue
from rodokmen.model.dates import Period, YearRange
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    Hierarchy,
    RecordKind,
    SearchResult,
    Sex,
    Thoroughness,
)
from rodokmen.model.ids import PersonId, PlaceId, RecordId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Coverage, SearchTarget
from rodokmen.model.sources import Source
from rodokmen.model.values import PlaceRef, Transcript
from rodokmen.project import load_project
from rodokmen.queries.gaps import Gap, GapsOutput, Missing, gaps
from rodokmen.queries.next_step import Step
from rodokmen.storage.store import Store
from tests.factories import (
    couple,
    evidence_chain,
    evidence_ref,
    fact,
    name_fact,
    parent_child,
    person,
    place,
    record,
    search,
    source,
)
from tests.project import make_project

ROOT, FATHER, MOTHER, GRANDFATHER = "os-0001", "os-0002", "os-0003", "os-0004"
DOCUMENTED = Certainty.DOCUMENTED


def event(kind: FactKind, n: int, who: str, when: str, certainty: Certainty = DOCUMENTED) -> Entity:
    return fact(kind, f"tv-{n:06d}", who, value=EventValue(date=parse_cs(when)), certainty=certainty)


def found(root: Path, *more: Entity) -> GapsOutput:
    family = [person(ROOT), person(FATHER), person(MOTHER, Sex.F), person(GRANDFATHER)]
    links = [
        parent_child("vz-000001", FATHER, ROOT, preferred=True, certainty=DOCUMENTED),
        parent_child("vz-000002", MOTHER, ROOT, preferred=True),
        parent_child("vz-000003", GRANDFATHER, FATHER, preferred=True),
    ]
    chains = [e for p in family for e in evidence_chain(p.id)]
    make_project(root, *family, *links, *chains, event(FactKind.BIRTH, 1, ROOT, "1. 5. 1800"), *more)
    project = load_project(root)
    with Store.open(project) as store, store.read():
        return gaps(store, project, PersonId(ROOT), None)


def of(output: GapsOutput, who: str, what: Missing) -> Gap | None:
    return next(
        (g for g in output.gaps.items if g.event is what and who in (g.person.id, g.partner and g.partner.id)), None
    )


def years(gap: Gap | None) -> tuple[int | None, int | None]:
    assert gap is not None
    return gap.first, gap.last


def test_weak_links_name_who_hangs_on_them(tmp_path: Path) -> None:
    more = parent_child("vz-000004", "os-0005", GRANDFATHER, preferred=True)
    output = found(tmp_path, person("os-0005"), *evidence_chain("os-0005"), more)
    assert [(x.parent.id, x.ancestors) for x in output.links.items] == [(GRANDFATHER, 2), (MOTHER, 1), ("os-0005", 1)]


def test_years_come_from_the_children(tmp_path: Path) -> None:
    output = found(tmp_path)
    assert years(of(output, FATHER, Missing.BIRTH)) == (1750, 1784)
    assert years(of(output, FATHER, Missing.DEATH)) == (1800, 1884)
    wedding = [g for g in output.gaps.items if g.event is Missing.MARRIAGE]
    assert [(g.first, g.last) for g in wedding] == [(1785, 1800)]  # once for both partners
    assert years(of(output, GRANDFATHER, Missing.BIRTH)) == (None, None)


def test_documented_events_are_not_missing(tmp_path: Path) -> None:
    wedding = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE,
        date=parse_cs("1795"),
        certainty=DOCUMENTED,
        evidence=(evidence_ref(FATHER),),
    )
    output = found(
        tmp_path,
        event(FactKind.BAPTISM, 2, FATHER, "1. 1. 1770"),
        event(FactKind.DEATH, 3, FATHER, "1. 1. 1830"),
        couple("vz-000009", FATHER, MOTHER, events=(wedding,)),
    )
    assert all(of(output, FATHER, what) is None for what in Missing)


def test_what_is_only_probable_is_still_missing(tmp_path: Path) -> None:
    output = found(tmp_path, event(FactKind.DEATH, 2, FATHER, "před 1820", Certainty.PROBABLE))
    death = of(output, FATHER, Missing.DEATH)
    assert death is not None and death.certainty is Certainty.PROBABLE
    assert years(death) == (1800, 1820)


def test_what_archives_have_comes_first(tmp_path: Path) -> None:
    output = found(tmp_path, event(FactKind.DEATH, 2, FATHER, "2020", Certainty.FAMILY))
    assert output.gaps.items[0].in_archives
    death = of(output, FATHER, Missing.DEATH)
    assert death is not None and not death.in_archives
    assert not any(g.in_archives for g in output.gaps.items[output.gaps.items.index(death) :])


VILLAGE, HAMLET = PlaceId("mi-0001"), PlaceId("mi-0002")


def book(id: str, first: int, last: int, *kinds: RecordKind) -> Source:
    covers = Period(start=parse_cs(str(first)), end=parse_cs(str(last)))
    return evolve(source(id), places=(VILLAGE,), contains=kinds, covers=covers)


def born_in(place: PlaceId | None) -> Entity:
    """The father, whose birth the years 1750–1784 of his child leave open, with a surname and a place."""
    value = EventValue(place=None if place is None else PlaceRef(place=place))
    return fact(FactKind.BIRTH, "tv-000002", FATHER, value=value, certainty=Certainty.FAMILY)


def step_of(root: Path, *more: Entity, place_of_birth: PlaceId | None = VILLAGE) -> tuple[Step, tuple[str, ...]]:
    hamlet = place(HAMLET, "Samota", parents=(PlaceParent(place=VILLAGE, hierarchy=Hierarchy.CIVIL),))
    gap = of(found(root, place(VILLAGE), hamlet, born_in(place_of_birth), *more), FATHER, Missing.BIRTH)
    assert gap is not None
    return gap.step, gap.books


def reading(id: str, book: str, first: int, last: int) -> Entity:
    seen = Coverage(
        source=SourceId(book),
        years=YearRange(start=first, end=last),
        thoroughness=Thoroughness.WITH_EVIDENCE,
        target=SearchTarget(surnames=("Testovský",)),
    )
    return evolve(search(id, SearchResult.NOT_FOUND), coverage=(seen,))


@pytest.mark.parametrize("where", [VILLAGE, HAMLET])  # a hamlet is written in the books of its village
def test_a_book_to_open(tmp_path: Path, where: PlaceId) -> None:
    books = (book("zd-0002", 1740, 1760, RecordKind.BIRTH), book("zd-0003", 1761, 1790, RecordKind.BIRTH))
    out = step_of(tmp_path, name_fact("tv-000003", FATHER), *books, place_of_birth=where)
    assert out == (Step.OPEN_BOOK, ("zd-0003", "zd-0002"))  # more of the years first


def test_what_the_family_was_already_looked_for_in(tmp_path: Path) -> None:
    known = (name_fact("tv-000003", FATHER), book("zd-0002", 1740, 1790, RecordKind.BIRTH))
    assert step_of(tmp_path / "part", *known, reading("hl-0001", "zd-0002", 1740, 1770))[0] is Step.OPEN_BOOK
    assert step_of(tmp_path / "all", *known, reading("hl-0001", "zd-0002", 1740, 1790)) == (Step.BEEN_THERE, ())


def test_a_book_to_find_first(tmp_path: Path) -> None:
    deaths = book("zd-0002", 1740, 1790, RecordKind.DEATH)
    late = book("zd-0003", 1800, 1850, RecordKind.BIRTH)
    assert step_of(tmp_path, name_fact("tv-000003", FATHER), deaths, late) == (Step.FIND_BOOK, ())


def test_nothing_to_look_by(tmp_path: Path) -> None:
    births = book("zd-0002", 1740, 1790, RecordKind.BIRTH)
    assert step_of(tmp_path / "surname", births)[0] is Step.NO_CLUE
    assert step_of(tmp_path / "place", name_fact("tv-000003", FATHER), births, place_of_birth=None)[0] is Step.NO_CLUE


def test_easiest_first_and_as_text(tmp_path: Path) -> None:
    births = book("zd-0002", 1740, 1790, RecordKind.BIRTH)
    output = found(tmp_path, place(VILLAGE), born_in(VILLAGE), name_fact("tv-000003", FATHER), births)
    steps = [g.step for g in output.gaps.items]
    assert steps == sorted(steps, key=list(Step).index) and steps[0] is Step.OPEN_BOOK
    assert "hledat od: Testov (zd-0002)" in output.as_text()


def test_entries_nobody_read(tmp_path: Path) -> None:
    link = evolve(record("ci-000900", "zd-0001"), url="https://example.org/1", title="Křest")
    read = evolve(link, id=RecordId("ci-000901"), transcript=Transcript(original="Joannes"))
    story = evolve(link, id=RecordId("ci-000902"), kind=RecordKind.FAMILY_STORY)
    output = found(tmp_path, link, read, story)  # the records of the evidence chains are nowhere to be seen
    assert [u.record for u in output.unread.items] == ["ci-000900"]
    assert "- ci-000900 Křest: https://example.org/1" in output.as_text()
