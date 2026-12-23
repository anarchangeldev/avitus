"""Czech kinship on invented graphs."""

from itertools import pairwise
from pathlib import Path

import pytest

from rodokmen.model.conclusions import CoupleEvent
from rodokmen.model.enums import Certainty, CoupleEventKind, ParentKind, Sex
from rodokmen.model.ids import PersonId
from rodokmen.model.kinds import Entity
from rodokmen.queries.kinship import Kin, KinGraph
from tests.factories import couple, evidence_chain, parent_child, person
from tests.project import make_project, open_store

VIEWER = PersonId("os-0001")
TARGET = PersonId("os-0002")
TOP, SECOND_TOP = PersonId("os-0003"), PersonId("os-0004")  # the common ancestors
SPOUSE = PersonId("os-0005")
M, F, U = Sex.M, Sex.F, Sex.U

type Link = tuple[PersonId, PersonId, bool]


def os(n: int) -> PersonId:
    return PersonId(f"os-{n:04d}")


def chain(bottom: PersonId, top: PersonId, steps: int, first: int) -> list[Link]:
    """`steps` generations between the two over new people from `first` on."""
    people = [bottom, *(os(first + i) for i in range(steps - 1)), top]
    return [(child, parent, False) for child, parent in pairwise(people)]


def related(up: int, down: int) -> list[Link]:
    if down == 0:
        return chain(VIEWER, TARGET, up, 100)
    if up == 0:
        return chain(TARGET, VIEWER, down, 200)
    mine, theirs = chain(VIEWER, TOP, up, 100), chain(TARGET, TOP, down, 200)
    return [*mine, *theirs, (mine[-1][0], SECOND_TOP, False), (theirs[-1][0], SECOND_TOP, False)]


def graph(links: list[Link], sexes: dict[PersonId, Sex], *couples: tuple[PersonId, PersonId, bool, bool]) -> KinGraph:
    everyone = {p for child, parent, _ in links for p in (child, parent)} | {p for a, b, *_ in couples for p in (a, b)}
    return KinGraph({p: M for p in (VIEWER, *everyone)} | sexes, links, couples)


def name_of(id: PersonId) -> str | None:
    return {TOP: "Jan Testovský"}.get(id)


def text(g: KinGraph, who: PersonId = TARGET, *, address: bool = True, viewer: PersonId = VIEWER) -> str:
    return g.relations(viewer, address=address, name_of=name_of)[who].text


DISTANT = " (společný předek Jan Testovský)"
# up, down; a man and a woman; the same in the second case
TABLE = [
    (1, 0, "otec", "matka", "otce", "matky"),
    (2, 0, "dědeček", "babička", "dědečka", "babičky"),
    (3, 0, "pradědeček", "prababička", "pradědečka", "prababičky"),
    (6, 0, "prapraprapradědeček", "praprapraprababička", "prapraprapradědečka", "praprapraprababičky"),
    (7, 0, "předek| v 7. generaci", "předkyně| v 7. generaci", "předka", "předkyně"),
    (0, 1, "syn", "dcera", "syna", "dcery"),
    (0, 2, "vnuk", "vnučka", "vnuka", "vnučky"),
    (0, 4, "prapravnuk", "prapravnučka", "prapravnuka", "prapravnučky"),
    (0, 7, "potomek| v 7. generaci", "potomek| v 7. generaci", "potomka", "potomka"),
    (1, 1, "bratr", "sestra", "bratra", "sestry"),
    (2, 1, "strýc", "teta", "strýce", "tety"),
    (3, 1, "prastrýc", "prateta", "prastrýce", "pratety"),
    (1, 2, "synovec", "neteř", "synovce", "neteře"),
    (1, 3, "prasynovec", "praneteř", "prasynovce", "praneteře"),
    (2, 2, "bratranec", "sestřenice", "bratrance", "sestřenice"),
    *(
        (up, down, f"vzdálený příbuzný|{DISTANT}", f"vzdálená příbuzná|{DISTANT}",
         "vzdáleného příbuzného", "vzdálené příbuzné")
        for up, down in ((2, 3), (3, 2), (3, 3), (7, 1), (1, 7))
    ),
]  # fmt: skip


@pytest.mark.parametrize(("up", "down", "man", "woman", "of_man", "of_woman"), TABLE)
def test_every_row_of_the_table(up: int, down: int, man: str, woman: str, of_man: str, of_woman: str) -> None:
    links = related(up, down)
    of_the_potomek = "potomek" in woman
    for sex, term, your in ((M, man, "tvůj"), (F, woman, "tvůj" if of_the_potomek else "tvoje")):
        g = graph(links, {TARGET: sex})
        assert text(g) == f"{your} {term.replace('|', '')}"
        assert text(g, address=False) == term.replace("|", "")
    assert text(graph(links, {TARGET: U})) == "tvoje příbuzná osoba"


@pytest.mark.parametrize(("up", "down", "man", "woman", "of_man", "of_woman"), TABLE)
def test_second_case_of_every_term(up: int, down: int, man: str, woman: str, of_man: str, of_woman: str) -> None:
    for sex, term, second, your in ((M, man, of_man, "tvého"), (F, woman, of_woman, "tvé")):
        rest = term.partition("|")[2]
        g = graph(related(up, down), {TARGET: sex, SPOUSE: F if sex is M else M}, (TARGET, SPOUSE, True, False))
        spouse = "manželka" if sex is M else "manžel"
        your = "tvého" if second == "potomka" else your
        assert text(g, SPOUSE) == f"{spouse} {your} {second}{rest}"
        assert text(g, SPOUSE, address=False) == f"{spouse} {second}{rest}"


def test_viewer() -> None:
    assert text(graph([], {}), VIEWER) == "ty"
    assert graph([], {}).relations(TARGET, address=True, name_of=name_of) == {}


@pytest.mark.parametrize(("sex", "term", "second"), [(M, "poloviční bratr", "tvého polovičního bratra"),
                                                     (F, "poloviční sestra", "tvé poloviční sestry")])  # fmt: skip
def test_one_common_parent(sex: Sex, term: str, second: str) -> None:
    links = [(VIEWER, TOP, False), (TARGET, TOP, False), (VIEWER, os(10), False), (TARGET, os(11), False)]
    g = graph(links, {TARGET: sex, SPOUSE: M}, (TARGET, SPOUSE, False, False))
    assert text(g, address=False) == term
    assert text(g, SPOUSE) == f"partner {second}"


@pytest.mark.parametrize("others", [(), ((VIEWER, os(10), False),), ((TARGET, os(10), False),)])
def test_sibling_whose_other_parent_is_not_known(others: tuple[Link, ...]) -> None:
    links = [(VIEWER, TOP, False), (TARGET, TOP, False), *others]
    assert text(graph(links, {TARGET: F})) == "tvoje sestra"


@pytest.mark.parametrize(
    ("sex", "married", "text_", "second"),
    [
        (M, True, "tvůj manžel", "tvého manžela"),
        (F, True, "tvoje manželka", "tvé manželky"),
        (M, False, "tvůj partner", "tvého partnera"),
        (F, False, "tvoje partnerka", "tvé partnerky"),
    ],
)
def test_partner_and_their_family(sex: Sex, married: bool, text_: str, second: str) -> None:
    links = [(SPOUSE, os(10), False), (os(10), os(11), False), (os(11), os(12), False)]
    g = graph(links, {SPOUSE: sex, os(13): U}, (VIEWER, SPOUSE, married, False), (os(12), os(14), True, False))
    assert text(g, SPOUSE) == text_
    assert text(g, os(12)) == f"pradědeček {second}"
    assert text(g, os(12), address=False) == f"pradědeček {second.split(' ', 1)[1]}"
    assert os(14) not in g.relations(VIEWER, address=True, name_of=name_of)  # nothing longer


def test_partner_of_unknown_sex() -> None:
    g = graph(related(3, 1), {SPOUSE: U}, (TARGET, SPOUSE, True, False), (VIEWER, os(10), True, False))
    assert text(g, SPOUSE) == "tvoje příbuzná osoba"


def test_blood_goes_before_a_partner() -> None:
    """The mother is not „manželka tvého otce“, one's own child is not the child of the wife, but a cousin one married
    is a wife."""
    links = [(VIEWER, TOP, False), (VIEWER, SECOND_TOP, False), (os(20), VIEWER, False), (os(20), SPOUSE, False)]
    cousin = [(TOP, os(10), False), (os(11), os(10), False), (SPOUSE, os(11), False)]
    g = graph(
        [*links, *cousin], {SECOND_TOP: F, SPOUSE: F}, (TOP, SECOND_TOP, True, False), (VIEWER, SPOUSE, True, False)
    )
    assert text(g, SECOND_TOP) == "tvoje matka"
    assert text(g, os(20)) == "tvůj syn"
    assert text(g, SPOUSE) == "tvoje manželka"


def test_ancestor_twice_uses_the_nearest() -> None:
    links = [*chain(VIEWER, TOP, 3, 100), *chain(VIEWER, TOP, 5, 120), (TARGET, TOP, False)]
    g = graph(links, {})
    assert text(g, TOP) == "tvůj pradědeček"
    assert text(g) == "tvůj prastrýc"


def test_unrelated_person_is_missing() -> None:
    links = [*related(1, 0), (os(30), os(31), False)]
    assert set(graph(links, {}).relations(VIEWER, address=True, name_of=name_of)) == {VIEWER, TARGET}


def test_common_ancestor_without_a_name() -> None:
    relations = graph(related(3, 3), {}).relations(VIEWER, address=True, name_of=lambda _: None)
    assert relations[TARGET].text == "tvůj vzdálený příbuzný"


def test_other_common_ancestor_is_named_when_the_first_must_not_be() -> None:
    named = {SECOND_TOP: "Eva Testovská"}
    relations = graph(related(3, 3), {}).relations(VIEWER, address=True, name_of=named.get)
    assert relations[TARGET].text == "tvůj vzdálený příbuzný (společný předek Eva Testovská)"


def test_distant_relative_of_the_partner() -> None:
    links = [*chain(SPOUSE, TOP, 3, 100), *chain(TARGET, TOP, 3, 200)]
    g = graph(links, {SPOUSE: F}, (VIEWER, SPOUSE, True, False))
    assert text(g) == f"vzdálený příbuzný tvé manželky{DISTANT}"


def test_cycle_in_the_data_ends() -> None:
    g = graph([(VIEWER, TOP, False), (TOP, VIEWER, False)], {})
    assert text(g, VIEWER) == "ty"
    assert text(g, TOP) == "tvůj syn"  # as near as the father, with fewer steps up


# --- from the database ---


def family(root: Path, *entities: Entity, count: int = 3) -> KinGraph:
    people = [e for n in range(1, count + 1) for e in (person(os(n)), *evidence_chain(os(n)))]
    with open_store(make_project(root, *people, *entities)) as store:
        return KinGraph.of(store)


def all_of(g: KinGraph) -> dict[PersonId, Kin]:
    return g.relations(VIEWER, address=True, name_of=name_of)


@pytest.mark.parametrize("kind", [k for k in ParentKind if k is not ParentKind.BIOLOGICAL])
def test_adoptive_parent_gives_no_blood_relation(tmp_path: Path, kind: ParentKind) -> None:
    g = family(tmp_path, parent_child("vz-000001", os(2), VIEWER, kind=kind, preferred=True))
    assert set(all_of(g)) == {VIEWER}


def test_only_preferred_links_that_are_not_disproved(tmp_path: Path) -> None:
    g = family(
        tmp_path,
        parent_child("vz-000001", os(2), VIEWER),
        parent_child("vz-000002", os(3), VIEWER, certainty=Certainty.DISPROVED),
        couple("vz-000003", VIEWER, os(3), certainty=Certainty.DISPROVED),
        parent_child("vz-000004", os(4), VIEWER, preferred=True),
        count=4,
    )
    assert set(all_of(g)) == {VIEWER, os(4)}


def test_uncertain_link_is_said(tmp_path: Path) -> None:
    g = family(
        tmp_path,
        parent_child("vz-000001", os(2), VIEWER, preferred=True, certainty=Certainty.DISPUTED),
        parent_child("vz-000002", os(3), os(2), preferred=True),
        couple("vz-000003", os(3), os(4)),
        count=4,
    )
    assert all_of(g) == {
        VIEWER: Kin(text="ty", uncertain=False),
        os(2): Kin(text="tvůj otec (nejisté)", uncertain=True),
        os(3): Kin(text="tvůj dědeček (nejisté)", uncertain=True),
        os(4): Kin(text="partner tvého dědečka (nejisté)", uncertain=True),
    }


def test_certain_way_of_the_same_length_wins() -> None:
    """Up over either parent to one grandparent; and a full sibling is certain only over both parents."""
    links = [(VIEWER, os(10), True), (VIEWER, os(11), False), (os(10), TOP, False), (os(11), TOP, False)]
    relations = graph([*links, (TARGET, os(10), False), (TARGET, os(11), False)], {}).relations(
        VIEWER, address=True, name_of=name_of
    )
    assert relations[TOP] == Kin(text="tvůj dědeček", uncertain=False)
    assert relations[TARGET] == Kin(text="tvůj bratr (nejisté)", uncertain=True)


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ((CoupleEventKind.MARRIAGE,), "tvůj manžel"),
        ((CoupleEventKind.ENGAGEMENT, CoupleEventKind.BANNS), "tvůj partner"),
        ((), "tvůj partner"),
    ],
)
def test_marriage_makes_a_spouse(tmp_path: Path, events: tuple[CoupleEventKind, ...], expected: str) -> None:
    made = tuple(CoupleEvent(kind=kind, certainty=Certainty.PROBABLE) for kind in events)
    assert all_of(family(tmp_path, couple("vz-000001", VIEWER, os(2), events=made)))[os(2)].text == expected
