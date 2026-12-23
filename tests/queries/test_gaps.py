"""What is missing on the line of an invented family."""

from pathlib import Path

from rodokmen.model.conclusions import CoupleEvent, EventValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, CoupleEventKind, FactKind, Sex
from rodokmen.model.ids import PersonId
from rodokmen.model.kinds import Entity
from rodokmen.project import load_project
from rodokmen.queries.gaps import Gap, GapsOutput, Missing, gaps
from rodokmen.storage.store import Store
from tests.factories import couple, evidence_chain, evidence_ref, fact, parent_child, person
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
