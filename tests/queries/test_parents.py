from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, NameValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, FactKind, ReasoningKind, ReasoningState, Sex, Thoroughness
from rodokmen.model.ids import PersonId, PlaceId, ReasoningId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Coverage, Reasoning, SearchTarget
from rodokmen.model.values import PersonName, PlaceRef
from rodokmen.queries.parents import Pair, ParentsOutput, parents
from rodokmen.storage.store import Store
from tests.factories import attr, couple, evidence_chain, fact, parent_child, person, place, search
from tests.project import make_project

CHILD = "os-0001"


def human(id: str, name: str, born: str | None = None, at: str | None = None, died: str | None = None) -> list[Entity]:
    """A person with a name, a birth and a death; from os-0050 up a woman."""
    given, last = name.split()
    n = int(id[-4:])
    found: list[Entity] = [person(id, Sex.F if n >= 50 else Sex.M), *evidence_chain(id)]
    found.append(fact(FactKind.NAME, f"tv-{n:04d}10", id, value=NameValue(name=PersonName(given=given, surname=last))))
    for kind, code, when, where in ((FactKind.BIRTH, 20, born, at), (FactKind.DEATH, 30, died, None)):
        if when is not None:
            there = PlaceRef(place=PlaceId(where)) if where else None
            event = EventValue(date=parse_cs(when), place=there)
            found.append(fact(kind, f"tv-{n:04d}{code}", id, value=event))
    return found


def link(
    n: int, parent: str, child: str = CHILD, certainty: Certainty = Certainty.PROBABLE, preferred: bool = True
) -> Entity:
    return parent_child(f"vz-0000{n:02d}", parent, child, certainty=certainty, preferred=preferred)


def ask(tmp_path: Path, *entities: Entity, also: tuple[str, ...] = ()) -> ParentsOutput:
    with Store.open(make_project(tmp_path, *entities)) as store, store.read():
        return parents(store, PersonId(CHILD), [PersonId(a) for a in also])


def said(pair: Pair, field: str) -> str:
    return " | ".join(r.text for r in getattr(pair, field))


def test_pairs_come_from_the_likeliest_and_the_impossible_last(tmp_path: Path) -> None:
    output = ask(
        tmp_path,
        *human(CHILD, "Jan Novák", "3. 5. 1800"),
        *human("os-0002", "Josef Novák", "1. 1. 1783"),
        *human("os-0003", "Karel Novák", "1. 1. 1770", died="1. 1. 1799"),
        *human("os-0004", "Petr Novák", "1. 1. 1770"),
        *human("os-0050", "Anna Nováková", "1. 1. 1775"),
        *human("os-0005", "Pavel Hrnčíř"),
        link(1, "os-0002", certainty=Certainty.DISPUTED),
        link(2, "os-0003", certainty=Certainty.DOCUMENTED, preferred=False),
        link(3, "os-0004", preferred=False),
        link(4, "os-0050"),
        link(5, "os-0005", certainty=Certainty.DISPROVED, preferred=False),
        couple("vz-000009", "os-0004", "os-0050"),
    )
    assert [[p.person.id for p in pair.parents] for pair in output.pairs] == [
        ["os-0004", "os-0050"],
        ["os-0002"],
        ["os-0003"],
    ]
    likely, young, dead = output.pairs
    assert not likely.against and likely.parents[0].age == "30 let"
    assert "neobvyklý věk rodiče, 17 let" in said(young, "against")
    assert "zemřel(a) před narozením dítěte" in said(dead, "impossible")
    assert [p.id for p in output.disproved] == ["os-0005"]
    text = output.as_text()
    assert "sporné, dnes zvolený rodič" in text and "podle dat nemožná" in text


def test_a_child_of_the_same_name_speaks_against_unless_it_died_before(tmp_path: Path) -> None:
    def pair(folder: str, died: str | None) -> Pair:
        entities = [
            *human(CHILD, "Jan Novák", "3. 5. 1800"),
            *human("os-0002", "Josef Novák"),
            *human("os-0006", "Johann Novák", "1. 1. 1796", died=died),
            *human("os-0007", "Karel Novák", "1. 1. 1803"),
        ]
        links = [link(1, "os-0002"), link(2, "os-0002", "os-0006"), link(3, "os-0002", "os-0007")]
        return ask(tmp_path / folder, *entities, *links).pairs[0]

    unknown, died = pair("unknown", None), pair("died", "1. 1. 1797")
    assert "není to totéž dítě?" in said(unknown, "against") and not unknown.cleared
    assert "jméno mohli dát znovu" in said(died, "cleared") and not died.against
    assert "zapadá mezi jejich děti" in said(died, "supporting")


def test_a_place_in_common_another_surname_and_the_search_of_the_baptism(tmp_path: Path) -> None:
    looked = Coverage(
        source=SourceId("zd-0002"),
        years=None,
        target=SearchTarget(surnames=("Novák",)),
        thoroughness=Thoroughness.WITH_EVIDENCE,
    )
    output = ask(
        tmp_path,
        place("mi-0001", "Testov"),
        *human(CHILD, "Jan Novák", "3. 5. 1800", "mi-0001"),
        *human("os-0002", "Josef Hrnčíř", "1. 1. 1770", "mi-0001"),
        link(1, "os-0002"),
        evolve(search("hl-0001"), coverage=(evolve(looked, source=SourceId("zd-0001")),)),
    )
    (pair,) = output.pairs
    assert "jiné příjmení: otec Hrnčíř, dítě Novák" in said(pair, "against")
    assert "stejná obec, Testov" in said(pair, "supporting")
    assert [v.name for v in pair.baptism] == ["Testov"] and "Rozhodl by zápis o křtu" in output.as_text()


def test_somebody_without_a_link_and_what_was_thought_of_him(tmp_path: Path) -> None:
    thought = Reasoning(
        id=ReasoningId("uv-0001"),
        kind=ReasoningKind.CONCLUSION,
        state=ReasoningState.VALID,
        text="Otcem může být {os-0002}.",
        about=(PersonId(CHILD), PersonId("os-0002")),
        attribution=attr(),
    )
    withdrawn = evolve(thought, id=ReasoningId("uv-0002"), state=ReasoningState.WITHDRAWN)
    output = ask(
        tmp_path, *human(CHILD, "Jan Novák"), *human("os-0002", "Josef Novák"), thought, withdrawn, also=("os-0002",)
    )
    (pair,) = output.pairs
    assert pair.parents[0].link is None and "bez vazby v datech" in output.as_text()
    assert [(t.reasoning, t.text) for t in output.thoughts] == [("uv-0001", "Otcem může být os-0002.")]


def test_an_unknown_child_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError):
        ask(tmp_path, *human("os-0002", "Josef Novák"))


@pytest.mark.parametrize(("born", "warned"), [("1. 1. 1790", True), ("1. 1. 1812", False)])
def test_one_number_before_and_after_the_renumbering_may_be_two_houses(tmp_path: Path, born: str, warned: bool) -> None:
    def lived(id: str, person: str, when: str) -> Entity:
        there = PlaceRef(place=PlaceId("mi-0001"), house_number="12")
        return fact(FactKind.BIRTH, id, person, value=EventValue(date=parse_cs(when), place=there))

    output = ask(
        tmp_path,
        place("mi-0001", "Testov"),
        *human(CHILD, "Jan Novák"),
        lived("tv-000091", CHILD, "3. 5. 1830"),
        *human("os-0002", "Josef Novák"),
        lived("tv-000092", "os-0002", born),
        link(1, "os-0002"),
    )
    text = said(output.pairs[0], "supporting")
    assert "stejný dům č. 12" in text and ("může to být jiný dům" in text) is warned


def test_a_documented_baptism_asks_whether_the_child_died_small(tmp_path: Path) -> None:
    def childhood(folder: str, certainty: Certainty) -> ParentsOutput:
        there = PlaceRef(place=PlaceId("mi-0001"))
        value = EventValue(date=parse_cs("3. 5. 1800"), place=there)
        born = fact(FactKind.BIRTH, "tv-000091", CHILD, value=value, certainty=certainty)
        return ask(tmp_path / folder, place("mi-0001", "Testov"), *human(CHILD, "Jan Novák"), born)

    documented, probable = childhood("a", Certainty.DOCUMENTED), childhood("b", Certainty.PROBABLE)
    assert documented.childhood is not None and documented.childhood.name == "Testov"
    assert "Nezemřelo to dítě malé?" in documented.as_text()
    assert probable.childhood is None and "Nezemřelo" not in probable.as_text()
