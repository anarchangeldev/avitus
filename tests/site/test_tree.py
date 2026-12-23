from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventFact
from rodokmen.model.enums import Certainty, LifeStatus, Sex
from rodokmen.model.ids import RecordId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.site.model import ANONYMOUS, Edition, Tree
from rodokmen.site.tree import tree
from tests.factories import parent_child, person
from tests.site.family import OTHER_FATHER, PEOPLE, pid
from tests.site.project import sampled, site_context
from tests.site.sample import sample_site

FULL, OVERVIEW = Edition.VSE, Edition.PREHLED


def made(tmp_path: Path, edition: Edition, *changed: Entity) -> Tree:
    tmp_path.mkdir(exist_ok=True)
    with site_context(tmp_path, edition, *changed) as ctx:
        return tree(ctx)


@pytest.mark.parametrize("edition", list(Edition))
def test_tree_comes_to_the_sample(tmp_path: Path, edition: Edition) -> None:
    got, expected = made(tmp_path, edition), sample_site(edition).tree
    assert got.root == expected.root
    assert sorted(got.persons, key=lambda p: p.id) == sorted(expected.persons, key=lambda p: p.id)
    assert sorted(got.parents, key=str) == sorted(expected.parents, key=str)
    assert {frozenset(c.partners) for c in got.couples} == {frozenset(c.partners) for c in expected.couples}


def test_overview_tree_has_no_ids_names_or_sex_of_living(tmp_path: Path) -> None:
    got = made(tmp_path, OVERVIEW)
    text = got.model_dump_json()
    assert not [n for n, who in PEOPLE.items() if who.private and pid(n) in text]
    living = [p for p in got.persons if p.living]
    assert living
    for p in living:
        assert (p.name, p.sex, p.years, p.birth_place, p.death_place) == (ANONYMOUS, Sex.U, "", "", "")


def test_overview_tree_drops_links_between_living_people_off_the_root_line(tmp_path: Path) -> None:
    got = made(tmp_path, OVERVIEW)
    living = {p.id: p.relation.value for p in got.persons if p.living}
    ends = [(t.parent, t.child) for t in got.parents] + [c.partners for c in got.couples if len(c.partners) == 2]
    for a, b in ends:
        if a in living and b in living:
            assert {living[a], living[b]} <= {"root", "ancestor"}


def test_order_of_the_boxes_is_not_that_of_the_ids(tmp_path: Path) -> None:
    """The dead stand first, then the living by where they are: os-0041 before os-0023, whose father has a higher ID
    than hers."""
    daughter = evolve(person(pid(41)), life=LifeStatus.LIVING)
    proof = (EvidenceRef(record=RecordId("ci-000004")),)
    got = made(tmp_path, OVERVIEW, daughter, parent_child("vz-000950", pid(4), pid(41), preferred=True, evidence=proof))
    order = [p.living for p in got.persons]
    assert order == sorted(order)
    living = [p.id for p in got.persons if p.living]
    assert living == [f"z{n}" for n in range(1, len(living) + 1)]
    root_line = {p.id for p in got.persons if p.relation in ("root", "ancestor")}
    box = {t.parent: int(t.child[1:]) for t in got.parents if t.child in living and t.child not in root_line}
    assert box[pid(3)] < box[pid(4)] < box[pid(25)]


def test_certainty_of_a_box_says_nothing(tmp_path: Path) -> None:
    born = [sampled(EventFact, f"tv-{100 + n:06d}", certainty=Certainty.FAMILY) for n in (2, 20, 23)]
    got = made(tmp_path, OVERVIEW, *born)
    assert {p.certainty for p in got.persons if p.living} == {Certainty.DOCUMENTED}


def test_root_line_stays_connected(tmp_path: Path) -> None:
    got = made(tmp_path, OVERVIEW)
    ties = {(t.parent, t.child) for t in got.parents}
    assert ("z2", "z1") in ties and ("os-0004", "z2") in ties and (pid(3), "z1") in ties


def test_living_children_left_with_one_dead_parent_are_one_box(tmp_path: Path) -> None:
    """A dead man and two living women, a child with each: the mothers are held by nothing, the children are one."""
    living = [evolve(person(pid(n)), life=LifeStatus.LIVING) for n in (41, 42, 43, 44)]
    proof = (EvidenceRef(record=RecordId("ci-000025")),)
    pairs = ((25, 41), (25, 42), (43, 41), (44, 42))
    ties = [parent_child(f"vz-0009{n:02d}", pid(p), pid(c), preferred=p == 25, evidence=proof)
            for n, (p, c) in enumerate(pairs)]  # fmt: skip
    before = {p.id for p in made(tmp_path / "a", OVERVIEW).persons}
    got = made(tmp_path / "b", OVERVIEW, *living, *ties)
    assert len({p.id for p in got.persons} - before) == 0  # 23 is a living child of the same man
    assert len([t for t in got.parents if t.parent == pid(25)]) == 1


def test_candidate_parents_are_in_the_tree(tmp_path: Path) -> None:
    got = made(tmp_path, OVERVIEW)
    parent, child = map(pid, OTHER_FATHER)
    link = next(t for t in got.parents if (t.parent, t.child) == (parent, child))
    assert not link.preferred
    assert next(p.relation for p in got.persons if p.id == parent) == "candidate"
