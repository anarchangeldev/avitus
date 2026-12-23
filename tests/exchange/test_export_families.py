"""Families of the GEDCOM export: partners, children, pedigree and orders, on invented people."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from rodokmen.exchange.export.families import ExportFamily, FamilyExport, FamilyLink, families
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Couple, CoupleEvent, EventFact, EventValue, ParentChild, Person
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Certainty, CoupleEventKind, DateModifier, ParentKind, Sex
from rodokmen.model.ids import PersonId, RelationshipId
from rodokmen.model.kinds import Entity
from rodokmen.model.values import PersonName
from rodokmen.project import init_project, load_project
from rodokmen.storage.store import Store
from tests.factories import attr, birth, evidence_chain, parent_child, person, write_entity

type Run = Callable[..., FamilyExport]

FATHER, MOTHER, CHILD = "os-0001", "os-0002", "os-0003"
BASE = (person(FATHER), person(MOTHER, Sex.F), person(CHILD))


@pytest.fixture
def run(tmp_path: Path) -> Iterator[Run]:
    """`run(*entities, without=(...))`: `families` over a project of these entities, all persons but `without`."""
    opened: list[Store] = []

    def _run(*entities: Entity, without: tuple[str, ...] = (), private: tuple[str, ...] = ()) -> FamilyExport:
        root = tmp_path / f"p{len(opened)}"
        root.mkdir()
        init_project(root, "Test")
        for e in entities:
            write_entity(root, e)
        store = Store.open(load_project(root))
        opened.append(store)
        persons = {e.id for e in entities if isinstance(e, Person) and e.id not in without}
        return families(store, persons, private={PersonId(p) for p in private})

    yield _run
    for s in opened:
        s.close()


def rel(
    n: int,
    parent: str,
    child: str,
    kind: ParentKind = ParentKind.BIOLOGICAL,
    *,
    preferred: bool | None = None,
    certainty: Certainty = Certainty.PROBABLE,
) -> ParentChild:
    """A parent link; a biological one is preferred unless said otherwise."""
    chosen = kind is ParentKind.BIOLOGICAL if preferred is None else preferred
    return evolve(parent_child(f"vz-{n:06d}", parent, child, preferred=chosen, certainty=certainty), kind=kind)


def gdate(year: int, modifier: DateModifier = DateModifier.EXACT) -> GenDate:
    return GenDate(original=str(year), start=PartialDate(year=year), modifier=modifier)


def marriage(year: int | None, certainty: Certainty = Certainty.PROBABLE) -> CoupleEvent:
    date = gdate(year) if year is not None else None
    return CoupleEvent(kind=CoupleEventKind.MARRIAGE, date=date, certainty=certainty)


def couple(
    n: int,
    *partners: str,
    events: tuple[CoupleEvent, ...] = (),
    child_order: tuple[str, ...] = (),
    certainty: Certainty = Certainty.PROBABLE,
) -> Couple:
    evidence = parent_child("vz-999999", "os-0001", "os-0002").evidence
    return Couple.model_validate(
        {
            "id": f"vz-{n:06d}",
            "partners": partners,
            "events": events,
            "child_order": child_order,
            "certainty": certainty,
            "evidence": evidence,
            "attribution": attr(),
        }
    )


def born(n: int, who: str, date: GenDate, *, preferred: bool = True) -> EventFact:
    return evolve(birth(f"tv-{n:06d}", who, preferred=preferred), value=EventValue(date=date))


def texts(x: FamilyExport) -> list[str]:
    return [w.text for w in x.warnings]


def shape(f: ExportFamily) -> tuple[str | None, str | None, list[str], str | None]:
    return (f.husband, f.wife, [str(c) for c, _ in f.children], f.couple)


def pedigrees(x: FamilyExport, child: str = CHILD) -> list[tuple[str | None, str | None, str | None, bool]]:
    """`(husband, wife, pedi, putative)` of every FAMC of the child, in order."""
    by_xref = {f.xref: f for f in x.families}
    links = x.famc_of.get(PersonId(child), ())
    return [(by_xref[k.family].husband, by_xref[k.family].wife, k.pedi, bool(k.putative)) for k in links]


def test_couple_with_child(run: Run) -> None:
    c = couple(10, FATHER, MOTHER, events=(marriage(1850),))
    x = run(*BASE, c, rel(1, FATHER, CHILD), rel(2, MOTHER, CHILD))
    (f,) = x.families
    assert f.xref == "@F1@" and f.couple == RelationshipId("vz-000010") and f.events == c.events
    assert f.partners == (PersonId(FATHER), PersonId(MOTHER))
    assert f.children == ((PersonId(CHILD), ParentKind.BIOLOGICAL),)
    assert x.fams_of == {PersonId(FATHER): ("@F1@",), PersonId(MOTHER): ("@F1@",)}
    kinds = {PersonId(FATHER): ParentKind.BIOLOGICAL, PersonId(MOTHER): ParentKind.BIOLOGICAL}
    assert x.famc_of == {PersonId(CHILD): (FamilyLink(family="@F1@", pedi="birth", putative=(), kinds=kinds),)}
    assert x.warnings == ()


def test_childless_couple_is_a_family(run: Run) -> None:
    x = run(*BASE, couple(10, FATHER, MOTHER))
    assert [shape(f) for f in x.families] == [(FATHER, MOTHER, [], "vz-000010")]


def test_parents_without_couple_share_one_family(run: Run) -> None:
    x = run(*BASE, rel(1, FATHER, CHILD), rel(2, MOTHER, CHILD))
    assert [shape(f) for f in x.families] == [(FATHER, MOTHER, [CHILD], None)]


def test_lone_mother_is_the_wife(run: Run) -> None:
    x = run(*BASE, person("os-0004"), rel(1, MOTHER, CHILD), rel(2, MOTHER, "os-0004"))
    assert [shape(f) for f in x.families] == [(None, MOTHER, [CHILD, "os-0004"], None)]


@pytest.mark.parametrize(
    ("first", "second", "husband", "wife"),
    [
        (Sex.F, Sex.M, "os-0002", "os-0001"),
        (Sex.F, Sex.U, "os-0002", "os-0001"),
        (Sex.U, Sex.M, "os-0002", "os-0001"),
        (Sex.F, Sex.F, "os-0001", "os-0002"),
        (Sex.M, Sex.M, "os-0001", "os-0002"),
        (Sex.U, Sex.U, "os-0001", "os-0002"),
    ],
)
def test_partner_slots(run: Run, first: Sex, second: Sex, husband: str, wife: str) -> None:
    x = run(person("os-0001", first), person("os-0002", second), couple(10, "os-0001", "os-0002"))
    assert [shape(f) for f in x.families] == [(husband, wife, [], "vz-000010")]


# --- pedigree ------------------------------------------------------------------------------------------------


def test_adopted_child_has_two_families(run: Run) -> None:
    x = run(
        *BASE,
        person("os-0004"),
        person("os-0005", Sex.F),
        rel(1, FATHER, CHILD),
        rel(2, MOTHER, CHILD),
        rel(3, "os-0004", CHILD, ParentKind.ADOPTIVE),
        rel(4, "os-0005", CHILD, ParentKind.ADOPTIVE),
    )
    assert pedigrees(x) == [(FATHER, MOTHER, "birth", False), ("os-0004", "os-0005", "adopted", False)]


@pytest.mark.parametrize(
    ("kind", "pedi", "putative"),
    [
        (ParentKind.PUTATIVE, "birth", True),
        (ParentKind.UNKNOWN, None, False),
        (ParentKind.FOSTER, "foster", False),
        (ParentKind.ADOPTIVE, "adopted", False),
    ],
)
def test_pedigree_of_a_lone_parent(run: Run, kind: ParentKind, pedi: str | None, putative: bool) -> None:
    x = run(*BASE, rel(1, FATHER, CHILD, kind))
    assert pedigrees(x) == [(FATHER, None, pedi, putative)]
    assert x.families[0].children == ((PersonId(CHILD), kind),)


def test_mother_and_putative_father_are_one_family(run: Run) -> None:
    x = run(*BASE, rel(1, FATHER, CHILD, ParentKind.PUTATIVE), rel(2, MOTHER, CHILD))
    assert pedigrees(x) == [(FATHER, MOTHER, "birth", True)]


def test_putative_father_outside_leaves_no_mark(run: Run) -> None:
    x = run(*BASE, rel(1, FATHER, CHILD, ParentKind.PUTATIVE), rel(2, MOTHER, CHILD), without=(FATHER,))
    assert pedigrees(x) == [(None, MOTHER, "birth", False)]


def test_putative_father_beside_the_biological_one(run: Run) -> None:
    parents = (rel(1, FATHER, CHILD), rel(2, MOTHER, CHILD), rel(3, "os-0004", CHILD, ParentKind.PUTATIVE))
    x = run(*BASE, person("os-0004"), *parents)
    assert pedigrees(x) == [(FATHER, MOTHER, "birth", False), ("os-0004", None, "birth", True)]
    x = run(*BASE, person("os-0004"), *parents, couple(10, MOTHER, "os-0004"))
    assert pedigrees(x) == [(FATHER, MOTHER, "birth", False), ("os-0004", MOTHER, "birth", True)]


def test_two_putative_fathers_are_not_a_couple(run: Run) -> None:
    x = run(
        *BASE,
        person("os-0004"),
        rel(1, FATHER, CHILD, ParentKind.PUTATIVE),
        rel(2, "os-0004", CHILD, ParentKind.PUTATIVE),
    )
    assert pedigrees(x) == [(FATHER, None, "birth", True), ("os-0004", None, "birth", True)]


def test_two_preferred_biological_fathers_share_a_family_with_a_warning(run: Run) -> None:
    entities = (*BASE, person("os-0004"), rel(1, FATHER, CHILD), rel(2, "os-0004", CHILD))
    x = run(*entities)
    assert pedigrees(x) == [(FATHER, "os-0004", "birth", False)]
    (w,) = texts(x)
    assert CHILD in w and FATHER in w and "os-0004" in w
    assert run(*entities, couple(10, FATHER, "os-0004")).warnings == ()
    assert all("stejného pohlaví" not in w for w in texts(run(*entities, without=(FATHER,))))


@pytest.mark.parametrize("kind", [ParentKind.BIOLOGICAL, ParentKind.PUTATIVE])
def test_parents_of_different_sex_pair_first(run: Run, kind: ParentKind) -> None:
    parents = (rel(1, "os-0001", CHILD), rel(2, "os-0002", CHILD), rel(3, "os-0004", CHILD, kind))
    x = run(person("os-0001"), person("os-0002"), person("os-0004", Sex.F), person(CHILD), *parents)
    putative = kind is ParentKind.PUTATIVE
    assert pedigrees(x) == [("os-0001", "os-0004", "birth", putative), ("os-0002", None, "birth", False)]
    same_sex = [w for w in x.warnings if "stejného pohlaví" in w.text]  # whatever the pairing
    assert len(same_sex) == 1 and set(same_sex[0].persons) == {"os-0001", "os-0002", CHILD}


def test_biological_mother_and_her_husband_who_adopted(run: Run) -> None:
    parents = (rel(1, FATHER, CHILD, ParentKind.ADOPTIVE), rel(2, MOTHER, CHILD))
    x = run(*BASE, *parents, couple(10, FATHER, MOTHER))
    assert pedigrees(x) == [(None, MOTHER, "birth", False), (FATHER, MOTHER, "adopted", False)]
    x = run(*BASE, *parents)  # no couple: nothing says they lived together
    assert pedigrees(x) == [(None, MOTHER, "birth", False), (FATHER, None, "adopted", False)]


def test_adoptive_father_outside_does_not_make_the_mother_adoptive(run: Run) -> None:
    parents = (rel(1, FATHER, CHILD, ParentKind.ADOPTIVE), rel(2, MOTHER, CHILD))
    x = run(*BASE, *parents, couple(10, FATHER, MOTHER), without=(FATHER,))
    assert pedigrees(x) == [(None, MOTHER, "birth", False)]
    assert [shape(f) for f in x.families] == [(None, MOTHER, [], "vz-000010"), (None, MOTHER, [CHILD], None)]


def test_child_is_once_in_a_family(run: Run) -> None:
    x = run(
        *BASE,
        rel(1, FATHER, CHILD, ParentKind.ADOPTIVE),
        rel(2, MOTHER, CHILD, ParentKind.FOSTER),
        couple(10, FATHER, MOTHER),
    )
    assert pedigrees(x) == [(FATHER, MOTHER, "adopted", False)]
    assert len(x.families[0].children) == 1
    (w,) = texts(x)
    assert CHILD in w and "vz-000010" in w and "pěstounský" in w and "foster" not in w


def test_step_father_makes_no_famc(run: Run) -> None:
    x = run(
        *BASE,
        person("os-0004"),
        rel(1, FATHER, CHILD),
        rel(2, MOTHER, CHILD),
        rel(3, "os-0004", CHILD, ParentKind.STEP),
        couple(10, MOTHER, "os-0004"),
    )
    assert pedigrees(x) == [(FATHER, MOTHER, "birth", False)]
    assert [shape(f) for f in x.families] == [("os-0004", MOTHER, [], "vz-000010"), (FATHER, MOTHER, [CHILD], None)]
    assert x.warnings == ()  # the child has other parents


def test_child_with_only_a_step_parent_is_reported(run: Run) -> None:
    entities = (*BASE, rel(1, FATHER, CHILD, ParentKind.STEP))
    x = run(*entities)
    assert x.families == () and x.famc_of == {}
    (w,) = texts(x)
    assert "vz-000001" in w and FATHER in w and CHILD in w
    assert run(*entities, without=(FATHER,)).warnings == ()
    (w,) = texts(run(*entities, rel(2, MOTHER, CHILD), without=(MOTHER,)))  # the real parent is not exported
    assert "vz-000001" in w
    (w,) = texts(run(*entities, rel(2, MOTHER, CHILD, preferred=False)))  # only the dropped candidate
    assert "vz-000002" in w and FATHER not in w
    (w,) = texts(run(*entities, rel(2, MOTHER, CHILD, preferred=False), without=(MOTHER,)))
    assert "vz-000001" in w
    assert run(*BASE, rel(1, FATHER, CHILD, ParentKind.STEP, certainty=Certainty.DISPROVED)).warnings == ()


@pytest.mark.parametrize("kind", [ParentKind.ADOPTIVE, ParentKind.FOSTER])
def test_private_child_is_only_in_the_adoptive_family(run: Run, kind: ParentKind) -> None:
    entities = (
        *BASE,
        person("os-0004"),
        person("os-0005", Sex.F),
        rel(1, FATHER, CHILD),
        rel(2, MOTHER, CHILD),
        rel(3, "os-0004", CHILD, kind),
        rel(4, "os-0005", CHILD, kind),
    )
    x = run(*entities, private=(CHILD,))
    assert [shape(f) for f in x.families] == [("os-0004", "os-0005", [CHILD], None)]
    assert len(x.famc_of[PersonId(CHILD)]) == 1 and MOTHER not in x.fams_of
    (w,) = x.warnings
    assert CHILD in w.persons
    x = run(*entities, couple(10, FATHER, MOTHER), private=(CHILD,))
    assert [shape(f)[:3] for f in x.families] == [(FATHER, MOTHER, []), ("os-0004", "os-0005", [CHILD])]
    x = run(*entities, private=(CHILD,), without=("os-0004", "os-0005"))  # nothing to hide in this file
    assert [shape(f) for f in x.families] == [(FATHER, MOTHER, [CHILD], None)] and x.warnings == ()


def test_private_child_with_two_birth_families_has_the_first(run: Run) -> None:
    parents = (rel(1, FATHER, CHILD), rel(2, MOTHER, CHILD), rel(3, "os-0004", CHILD, ParentKind.PUTATIVE))
    x = run(*BASE, person("os-0004"), *parents, private=(CHILD,))
    assert [(h, w) for h, w, _, _ in pedigrees(x)] == [(FATHER, MOTHER)] and len(x.warnings) == 1


# --- what is left out ----------------------------------------------------------------------------------------


def test_not_preferred_candidate_is_dropped_with_a_warning(run: Run) -> None:
    entities = (*BASE, person("os-0004"), rel(1, FATHER, CHILD), rel(2, "os-0004", CHILD, preferred=False))
    x = run(*entities)
    assert pedigrees(x) == [(FATHER, None, "birth", False)]
    (w,) = texts(x)
    assert "os-0004" in w and CHILD in w and "vz-000002" in w
    assert run(*entities, without=("os-0004",)).warnings == ()  # not in the export anyway


@pytest.mark.parametrize("kind", [ParentKind.BIOLOGICAL, ParentKind.ADOPTIVE])
def test_disproved_parent_is_dropped_with_a_warning(run: Run, kind: ParentKind) -> None:
    x = run(*BASE, rel(1, FATHER, CHILD, kind, preferred=True, certainty=Certainty.DISPROVED))
    assert x.families == () and x.famc_of == {} and x.fams_of == {}
    assert len(x.warnings) == 1 and "vz-000001" in texts(x)[0]


def test_disproved_couple_and_event(run: Run) -> None:
    x = run(*BASE, couple(10, FATHER, MOTHER, certainty=Certainty.DISPROVED))
    assert x.families == () and len(x.warnings) == 1 and "vz-000010" in texts(x)[0]
    good = marriage(1850)
    x = run(*BASE, couple(10, FATHER, MOTHER, events=(marriage(1840, Certainty.DISPROVED), good)))
    assert x.families[0].events == (good,)


def test_people_outside_the_export(run: Run) -> None:
    entities = (*BASE, couple(10, FATHER, MOTHER), rel(1, FATHER, CHILD), rel(2, MOTHER, CHILD))
    x = run(*entities, without=(FATHER,))
    assert [shape(f) for f in x.families] == [(None, MOTHER, [CHILD], "vz-000010")]
    assert set(x.fams_of) == {MOTHER}
    assert x.families[0].partner_name is None
    (w,) = texts(x)
    assert "vz-000010" in w and FATHER in w
    x = run(*entities, without=(CHILD,))
    assert [shape(f) for f in x.families] == [(FATHER, MOTHER, [], "vz-000010")]
    assert x.famc_of == {}
    x = run(*entities, without=(FATHER, CHILD))  # a couple stays also with one exported member
    assert [shape(f) for f in x.families] == [(None, MOTHER, [], "vz-000010")]
    x = run(*entities, without=(FATHER, MOTHER))
    assert x == FamilyExport(families=(), warnings=(), fams_of={}, famc_of={})
    x = run(*BASE, rel(1, FATHER, CHILD), without=(CHILD,))  # no couple and one member: no family
    assert x == FamilyExport(families=(), warnings=(), fams_of={}, famc_of={})


def test_half_siblings_stay_apart_when_the_fathers_are_outside(run: Run) -> None:
    x = run(
        *BASE,
        person("os-0004"),
        person("os-0005"),
        rel(1, FATHER, CHILD),
        rel(2, MOTHER, CHILD),
        rel(3, "os-0004", "os-0005"),
        rel(4, MOTHER, "os-0005"),
        without=(FATHER, "os-0004"),
    )
    assert [shape(f) for f in x.families] == [(None, MOTHER, [CHILD], None), (None, MOTHER, ["os-0005"], None)]


def test_couple_with_an_unknown_partner(run: Run) -> None:
    name = PersonName(given="Josef", surname="Testovský")
    c = evolve(couple(10, MOTHER, events=(marriage(1850),)), partner_name=name)
    x = run(*BASE, c)
    (f,) = x.families
    assert shape(f) == (None, MOTHER, [], "vz-000010") and f.events == c.events
    assert f.partner_name == name
    assert x.fams_of == {PersonId(MOTHER): ("@F1@",)} and x.warnings == ()
    (f,) = run(*BASE, couple(10, FATHER)).families
    assert shape(f) == (FATHER, None, [], "vz-000010") and f.partner_name is None


def test_child_joins_a_couple_with_an_unknown_partner_only_when_named(run: Run) -> None:
    x = run(*BASE, couple(10, MOTHER, child_order=(CHILD,)), rel(1, MOTHER, CHILD))
    assert [shape(f) for f in x.families] == [(None, MOTHER, [CHILD], "vz-000010")]
    assert x.warnings == ()
    x = run(*BASE, couple(10, MOTHER), rel(1, MOTHER, CHILD))
    assert [shape(f) for f in x.families] == [(None, MOTHER, [], "vz-000010"), (None, MOTHER, [CHILD], None)]
    (w,) = texts(x)
    assert "vz-000010" in w and CHILD in w


def test_two_couples_of_one_pair(run: Run) -> None:
    """The child belongs to the couple that names it, else to the one with the lowest ID."""
    kids = (person("os-0004"), person("os-0005"))
    parents = [rel(n, p, k.id) for n, (p, k) in enumerate(((p, k) for p in (FATHER, MOTHER) for k in kids), start=1)]
    x = run(*BASE, *kids, *parents, couple(10, FATHER, MOTHER), couple(11, FATHER, MOTHER, child_order=("os-0004",)))
    assert [shape(f) for f in x.families] == [
        (FATHER, MOTHER, ["os-0005"], "vz-000010"),
        (FATHER, MOTHER, ["os-0004"], "vz-000011"),
    ]
    assert x.warnings == ()


def test_warning_knows_the_people_it_does_not_name(run: Run) -> None:
    """The caller leaves out warnings about private people, also when only the couple is named."""
    x = run(*BASE, couple(10, MOTHER), rel(1, MOTHER, CHILD))
    assert [set(w.persons) for w in x.warnings] == [{MOTHER, CHILD}]
    x = run(*BASE, couple(10, FATHER, MOTHER), without=(FATHER,))
    assert [set(w.persons) for w in x.warnings] == [{FATHER, MOTHER}]


def test_family_carries_what_its_record_needs(run: Run) -> None:
    c = couple(10, FATHER, MOTHER, certainty=Certainty.FAMILY)
    f = run(*BASE, c, without=(FATHER,)).families[0]
    assert (f.evidence, f.certainty, f.outside) == (c.evidence, Certainty.FAMILY, (PersonId(FATHER),))
    f = run(*BASE, rel(1, FATHER, CHILD), rel(2, MOTHER, CHILD), without=(MOTHER,)).families[0]
    assert (f.evidence, f.certainty, f.outside) == ((), None, (PersonId(MOTHER),))


# --- orders --------------------------------------------------------------------------------------------------

WIVES = (person("os-0001"), person("os-0002", Sex.F), person("os-0003", Sex.F), person("os-0004", Sex.F))


def fams(x: FamilyExport) -> list[str | None]:
    couple_of = {f.xref: f.couple for f in x.families}
    return [couple_of[f] for f in x.fams_of[PersonId("os-0001")]]


def test_marriages_by_first_event_then_id(run: Run) -> None:
    couples = (
        couple(10, "os-0001", "os-0002"),
        couple(11, "os-0001", "os-0003", events=(marriage(None), marriage(1860))),
        couple(12, "os-0001", "os-0004", events=(marriage(1870), marriage(1850))),
    )
    assert fams(run(*WIVES, *couples)) == ["vz-000012", "vz-000011", "vz-000010"]


def test_couple_order_wins_over_dates(run: Run) -> None:
    husband = evolve(WIVES[0], couple_order=(RelationshipId("vz-000011"), RelationshipId("vz-000010")))
    couples = (
        couple(10, "os-0001", "os-0002", events=(marriage(1850),)),
        couple(11, "os-0001", "os-0003", events=(marriage(1860),)),
        couple(12, "os-0001", "os-0004", events=(marriage(1840),)),  # not in `couple_order`: after it
    )
    assert fams(run(husband, *WIVES[1:], *couples)) == ["vz-000011", "vz-000010", "vz-000012"]


def test_children_by_birth_then_id(run: Run) -> None:
    kids = [f"os-{n:04d}" for n in range(10, 16)]
    x = run(
        *BASE,
        *evidence_chain(FATHER),
        *(person(k) for k in kids),
        *(rel(n, FATHER, k) for n, k in enumerate(kids, start=1)),
        born(1, "os-0011", gdate(1855)),
        born(2, "os-0012", gdate(1852, DateModifier.BEFORE)),
        born(3, "os-0013", gdate(1853, DateModifier.AFTER)),
        born(4, "os-0014", gdate(1840), preferred=False),  # an alternative, the preferred one decides
        born(5, "os-0014", gdate(1860)),
        born(6, "os-0015", gdate(1850), preferred=False),  # the only one: it counts
    )
    (f,) = x.families
    assert [c for c, _ in f.children] == ["os-0015", "os-0012", "os-0013", "os-0011", "os-0014", "os-0010"]


def test_child_order_goes_first(run: Run) -> None:
    kids = ("os-0010", "os-0011", "os-0012", "os-0013")
    x = run(
        *BASE,
        *evidence_chain(FATHER),
        *(person(k) for k in kids),
        couple(50, FATHER, MOTHER, child_order=("os-0012", "os-0010")),
        *(rel(n, FATHER, k) for n, k in enumerate(kids, start=1)),
        *(rel(n, MOTHER, k) for n, k in enumerate(kids, start=11)),
        born(1, "os-0010", gdate(1850)),
        born(2, "os-0011", gdate(1849)),
        born(3, "os-0013", gdate(1848)),
    )
    assert shape(x.families[0])[2] == ["os-0012", "os-0010", "os-0013", "os-0011"]


def test_private_children_go_last_by_id(run: Run) -> None:
    kids = ("os-0010", "os-0011", "os-0012", "os-0013", "os-0014")
    entities = (
        *BASE,
        *evidence_chain(FATHER),
        *(person(k) for k in kids),
        *(rel(n, FATHER, k) for n, k in enumerate(kids, start=1)),
        *(rel(n, MOTHER, k) for n, k in enumerate(kids, start=11)),
        born(1, "os-0010", gdate(1850)),
        born(2, "os-0011", gdate(1849)),
        born(3, "os-0013", gdate(1848)),
        born(4, "os-0014", gdate(1860)),  # os-0012 has no date
    )
    x = run(*entities, private=("os-0010", "os-0011"))
    assert shape(x.families[0])[2] == ["os-0013", "os-0014", "os-0012", "os-0010", "os-0011"]
    ordered = couple(50, FATHER, MOTHER, child_order=("os-0012", "os-0011"))
    x = run(*entities, ordered, private=("os-0010", "os-0011"))
    assert shape(x.families[0])[2] == ["os-0012", "os-0011", "os-0013", "os-0014", "os-0010"]


@pytest.mark.parametrize("without", [(), ("os-0002",)])
def test_private_marriages_go_last(run: Run, without: tuple[str, ...]) -> None:
    couples = (
        couple(10, "os-0001", "os-0002", events=(marriage(1850),)),
        couple(11, "os-0001", "os-0003", events=(marriage(1860),)),
        couple(12, "os-0001", "os-0004"),
    )
    x = run(*WIVES, *couples, private=("os-0002",), without=without)  # also with the private wife outside
    assert fams(x) == ["vz-000011", "vz-000012", "vz-000010"]
    husband = evolve(WIVES[0], couple_order=(RelationshipId("vz-000010"),))
    x = run(husband, *WIVES[1:], *couples, private=("os-0002",), without=without)
    assert fams(x) == ["vz-000010", "vz-000011", "vz-000012"]


def test_xrefs_couples_by_id_then_the_rest(run: Run) -> None:
    entities = (
        *WIVES,
        person("os-9999"),
        person("os-10000"),
        rel(1, "os-0002", "os-9999"),
        rel(2, "os-0003", "os-10000"),
        couple(1000000, "os-0001", "os-0002"),
        couple(999999, "os-0001", "os-0004"),
    )
    x = run(*entities)
    assert [(f.xref, f.couple, f.wife) for f in x.families] == [
        ("@F1@", "vz-999999", "os-0004"),
        ("@F2@", "vz-1000000", "os-0002"),
        ("@F3@", None, "os-0002"),
        ("@F4@", None, "os-0003"),
    ]
    assert run(*reversed(entities)) == x
