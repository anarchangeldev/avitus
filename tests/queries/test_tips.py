"""What may still be found of a person by who they were; all persons are invented."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from rodokmen.cli import main
from rodokmen.model.base import evolve
from rodokmen.model.common import PlaceParent
from rodokmen.model.conclusions import AttributeValue, EventValue
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoordsSource,
    FactKind,
    Hierarchy,
    IdentificationState,
    LeadState,
    LifeStatus,
    PlaceKind,
    Restriction,
    Sex,
)
from rodokmen.model.ids import PersonId, PlaceId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import PersonaName
from rodokmen.model.values import Coords, PlaceRef
from rodokmen.queries.next import NextOutput, next_tips
from rodokmen.queries.person import person_card
from rodokmen.queries.tips import PersonTip, TipLine, tips_of
from rodokmen.queries.views import DEFAULT_LIMIT, Clipped
from tests.factories import (
    evidence_chain,
    evidence_ref,
    fact,
    identification,
    lead,
    parent_child,
    person,
    persona,
    place,
    record,
    search,
    source,
)
from tests.project import make_project, open_store

P = "os-0001"
CONFIG = ProjectConfig(data_format=1, name="Test", root_person=PersonId(P))


def _is(text: str, id: str = "tv-000010", kind: FactKind = FactKind.OCCUPATION, who: str = P) -> Entity:
    return fact(kind, id, who, value=AttributeValue(text=text), evidence=(evidence_ref(who),))


def _life(born: str | None, died: str | None, who: str = P, town: str | None = None) -> list[Entity]:
    where = PlaceRef(place=PlaceId(town)) if town else None
    dates = ((FactKind.BIRTH, "tv-000001", born), (FactKind.DEATH, "tv-000002", died))
    return [
        fact(kind, id, who, value=EventValue(date=parse_cs(text), place=where), evidence=(evidence_ref(who),))
        for kind, id, text in dates
        if text
    ]


def _tips(tmp_path: Path, *entities: Entity) -> list[TipLine]:
    project = make_project(tmp_path, person(P), *evidence_chain(P), *entities, config=CONFIG)
    with open_store(project) as store:
        return tips_of(store, project, PersonId(P))


def _ids(tips: list[TipLine]) -> list[str]:
    return [t.id for t in tips]


def test_a_soldier_by_the_years_of_birth_and_death(tmp_path: Path) -> None:
    soldier = _is("pěší pluk 28", kind=FactKind.MILITARY_SERVICE)
    assert _ids(_tips(tmp_path / "a", *_life("1880", "1915"), soldier)) == ["padly", "pomnik", "kmenovy-list"]
    assert _ids(_tips(tmp_path / "b", *_life("1880", "1936"), soldier)) == ["kmenovy-list"]
    assert _ids(_tips(tmp_path / "c", *_life("1770", "1830"), soldier)) == ["odvodni-listina"]
    assert _ids(_tips(tmp_path / "d", soldier)) == []  # nothing is known of the times


def test_a_tip_says_what_it_stands_on_and_where_to_go(tmp_path: Path) -> None:
    (first, *_) = _tips(tmp_path, *_life("1840", "1910"), _is("vlakvedoucí státní dráhy"))
    assert (first.who, first.because, [s.name for s in first.sites]) == (
        "železničář",
        "tv-000010",
        ["Kramerius", "ANNO"],
    )


def test_the_best_tip_of_each_role_comes_first(tmp_path: Path) -> None:
    tips = _tips(tmp_path, *_life("1780", "1850"), _is("domkář a rychtář v Horní Lhotě"))
    assert [t.who for t in tips[:2]] == ["rychtář", "sedlák"]


def test_words_of_other_facts_and_disproved_or_hidden_ones_do_not_count(tmp_path: Path) -> None:
    service = _is("pluk rytíře Rohana", kind=FactKind.MILITARY_SERVICE)
    disproved = evolve(_is("učitel", "tv-000011"), certainty=Certainty.DISPROVED)
    hidden = evolve(_is("sochař", "tv-000012"), restriction=Restriction.CONFIDENTIAL)
    tips = _tips(tmp_path, *_life("1770", "1900"), service, disproved, hidden)
    assert {t.who for t in tips} == {"voják"}


def _named(original: str, state: IdentificationState = IdentificationState.ACCEPTED) -> list[Entity]:
    name = PersonaName(original=original)
    who = evolve(persona("vy-000500", "ci-000500"), names=(name,))
    return [source("zd-0009"), record("ci-000500", "zd-0009"), who, identification("zt-0500", "vy-000500", P, state)]


def test_a_title_in_an_entry_counts_but_a_surname_does_not(tmp_path: Path) -> None:
    assert _tips(tmp_path / "a", *_named("rytíře Jana Testovského"))[0].because == "vy-000500"
    assert _tips(tmp_path / "b", *_named("Jan Rytíř")) == []
    assert _tips(tmp_path / "c", *_named("rytíř Jan Testovský", IdentificationState.PROPOSED)) == []


def test_the_country_decides_where_to_look(tmp_path: Path) -> None:
    coords = Coords(lat=48, lon=19, source=CoordsSource.OSM, label="Dolná Ves, okres Zvolen, Slovensko")
    abroad = place("mi-0001", coords=coords)
    tips = _tips(tmp_path / "sk", abroad, *_life("1700", "1760", town="mi-0001"), _is("rytíř"))
    assert [s.name for s in tips[0].sites] == ["Rakouský státní archiv, Adelsakten", "Libri Regii"]
    home = _tips(tmp_path / "cz", *_life("1700", "1760"), _is("rytíř"))
    assert "Libri Regii" not in [s.name for s in home[0].sites]


def test_the_archive_is_the_one_the_entries_come_from(tmp_path: Path) -> None:
    entry = evolve(record("ci-000500", "zd-0009"), url="https://www.portafontium.eu/iipimage/1")
    chain = [source("zd-0009"), entry, persona("vy-000500", "ci-000500"), identification("zt-0500", "vy-000500", P)]
    tips = _tips(tmp_path / "a", *_life("1780", "1850"), _is("sedlák"), *chain)
    assert [s.name for s in tips[0].sites] == ["SOA Plzeň (Porta fontium)", "Gruntovní knihy"]
    tips = _tips(tmp_path / "b", *_life("1780", "1850"), _is("sedlák"))
    assert tips[0].sites[0].url is None


@pytest.mark.parametrize("state", [LeadState.NEW, LeadState.REJECTED])
def test_what_a_lead_or_a_search_deals_with_is_not_offered(tmp_path: Path, state: LeadState) -> None:
    life = [*_life("1880", "1936"), _is("voják")]
    taken = evolve(lead("st-0001", "Kmenový list", state=state), about=(PersonId(P),))
    assert _tips(tmp_path / "a", *life, taken) == []
    looked = evolve(search("hl-0001"), goal="Kmenový list ve Vídni", persons=(PersonId(P),))
    assert _tips(tmp_path / "b", *life, looked) == []
    of_another = lead("st-0001", "Kmenový list")
    assert _ids(_tips(tmp_path / "c", *life, of_another)) == ["kmenovy-list"]


def test_nobody_who_may_live_has_tips(tmp_path: Path) -> None:
    project = make_project(
        tmp_path, evolve(person(P), life=LifeStatus.LIVING), *evidence_chain(P), _is("sochař"), config=CONFIG
    )
    with open_store(project) as store:
        assert tips_of(store, project, PersonId(P)) == []
        assert next_tips(store, project, None, detail=True).items == ()


def test_the_card_keeps_three_and_next_one_of_each_ancestor(tmp_path: Path) -> None:
    father = "os-0002"
    entities = [
        *(person(P), person(father, Sex.M), *evidence_chain(P), *evidence_chain(father)),
        *(*_life("1840", "1914"), _is("voják, sochař, vlakvedoucí a obuvník")),
        parent_child("vz-000001", father, P, preferred=True),
        _is("sochař", "tv-000020", who=father),
    ]
    project = make_project(tmp_path, *entities, config=CONFIG)
    with open_store(project) as store:
        card = person_card(store, project, PersonId(P), DEFAULT_LIMIT)
        assert (len(card.tips.items), card.tips.more > 0) == (3, True)
        assert "Možná se dá najít" in card.as_text()
        assert [str(t.person.id) for t in next_tips(store, project, None, detail=False).items] == [P, father]


def test_take_makes_a_lead_and_the_tip_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path, person(P), *evidence_chain(P), *_life("1880", "1936"), _is("voják"), config=CONFIG)
    monkeypatch.chdir(tmp_path)

    def run(*args: str) -> dict[str, object]:
        with pytest.raises(SystemExit):
            main(list(args))
        out = capsys.readouterr().out
        return json.loads(out)

    assert run("next", "--take", f"{P}:kmenovy-list")["created"] == {"@stopa": "st-0001"}
    out = run("next")
    assert "kmenový list podle" in json.dumps(out["ready"], ensure_ascii=False)
    assert out["tips"] == {"items": [], "more": 0}
    assert run("next", "--take", f"{P}:kmenovy-list")["error"] == "not_found"


FATHER, GRANDFATHER = "os-0002", "os-0003"
TOWN = "mi-0001"


def _line_of_three(town: str | None = TOWN, trades: Sequence[str] = ("mistr švec",) * 3) -> list[Entity]:
    """Son, father and grandfather, each with a trade; the town is known from where they died."""
    out: list[Entity] = [place(TOWN, "Horní Testov"), place("mi-0002", "Dolní Testov")]
    for n, (who, trade) in enumerate(zip((P, FATHER, GRANDFATHER), trades, strict=True)):
        born, died = parse_cs(str(1800 - 30 * n)), parse_cs(str(1860 - 30 * n))
        where = PlaceRef(place=PlaceId(town)) if town else None
        out += [
            *(person(who), *evidence_chain(who), _is(trade, f"tv-00010{n}", who=who)),
            fact(FactKind.BIRTH, f"tv-00020{n}", who, value=EventValue(date=born), evidence=(evidence_ref(who),)),
            fact(
                *(FactKind.DEATH, f"tv-00030{n}", who),
                value=EventValue(date=died, place=where),
                evidence=(evidence_ref(who),),
            ),
        ]
    return [
        *out,
        parent_child("vz-000001", FATHER, P, preferred=True),
        parent_child("vz-000002", GRANDFATHER, FATHER, preferred=True),
    ]


def _next(tmp_path: Path, *entities: Entity) -> list[PersonTip]:
    project = make_project(tmp_path, *entities, config=CONFIG)
    with open_store(project) as store:
        return list(next_tips(store, project, None, detail=True).items)


def test_a_book_of_the_town_is_offered_once_for_all_its_people(tmp_path: Path) -> None:
    (tip,) = _next(tmp_path, *_line_of_three())
    assert (tip.person.id, tip.tip.id, [p.id for p in tip.others]) == (P, "cech", [FATHER, GRANDFATHER])
    assert tip.tip.town is not None
    assert tip.tip.town.name == "Horní Testov"
    text = NextOutput(ready=Clipped(items=()), waiting=Clipped(items=()), tips=Clipped(items=(tip,))).as_text()
    assert "Horní Testov" in text
    assert GRANDFATHER in text


def test_one_land_register_serves_the_reeve_and_the_farmer(tmp_path: Path) -> None:
    (tip,) = _next(tmp_path, *_line_of_three(trades=("sedlák", "rychtář", "chalupník")))
    assert (tip.person.id, tip.tip.id, [p.id for p in tip.others]) == (FATHER, "mestske-knihy", [P, GRANDFATHER])


def test_without_a_town_everybody_keeps_their_tip(tmp_path: Path) -> None:
    assert [(str(t.person.id), t.others) for t in _next(tmp_path, *_line_of_three(town=None))] == [
        (P, ()),
        (FATHER, ()),
        (GRANDFATHER, ()),
    ]


def test_a_searched_book_is_done_for_the_town_and_brings_no_other_tip_of_the_role(tmp_path: Path) -> None:
    looked = evolve(search("hl-0001"), goal="Cechovní knihy", persons=(PersonId(P),))
    project = make_project(tmp_path, *_line_of_three(), looked, config=CONFIG)
    with open_store(project) as store:
        assert next_tips(store, project, None, detail=True).items == ()
        assert _ids(tips_of(store, project, PersonId(FATHER))) == ["dilna"]  # the card still tells what is left


def test_a_book_of_another_town_is_still_offered(tmp_path: Path) -> None:
    elsewhere = lead("st-0001", "Cechovní knihy", about=("mi-0002",))
    here = lead("st-0001", "Cechovní knihy", about=(TOWN,))
    assert [t.tip.id for t in _next(tmp_path / "a", *_line_of_three(), elsewhere)] == ["cech"]
    assert _next(tmp_path / "b", *_line_of_three(), here) == []


def test_the_town_is_where_they_did_it_then_where_they_lived_not_where_they_were_born(tmp_path: Path) -> None:
    towns = [
        place("mi-0001", "Rodná"),
        place("mi-0002", "Horní Testov", kind=PlaceKind.MUNICIPALITY),
        place(
            "mi-0003",
            "Předměstí",
            kind=PlaceKind.TOWN_PART,
            parents=(PlaceParent(place=PlaceId("mi-0002"), hierarchy=Hierarchy.CIVIL),),
        ),
        place("mi-0004", "Dílnice"),
    ]
    died = fact(
        *(FactKind.DEATH, "tv-000003", P),
        value=EventValue(date=parse_cs("1850"), place=PlaceRef(place=PlaceId("mi-0003"))),
        evidence=(evidence_ref(P),),
    )
    life = [*towns, *_life("1780", None, town="mi-0001"), died]
    tip = _tips(tmp_path / "a", *life, _is("mistr švec"))[0]
    assert tip.town is not None
    assert tip.town.id == "mi-0002"
    working = AttributeValue(text="mistr švec", place=PlaceRef(place=PlaceId("mi-0004")))
    trade = fact(FactKind.OCCUPATION, "tv-000010", P, value=working, evidence=(evidence_ref(P),))
    tip = _tips(tmp_path / "b", *life, trade)[0]
    assert tip.town is not None
    assert tip.town.id == "mi-0004"


def test_the_site_with_guild_books_is_named_only_for_the_towns_it_has(tmp_path: Path) -> None:
    def sites(folder: str, town: str) -> list[str]:
        life = _life("1780", "1850", town="mi-0001")
        return [s.name for s in _tips(tmp_path / folder, place("mi-0001", town), *life, _is("mistr švec"))[0].sites]

    assert sites("a", "Krnov") == ["státní okresní archiv", "Cechovní knihy"]
    assert sites("b", "Horní Testov") == ["státní okresní archiv"]


def test_take_of_a_book_makes_one_lead_for_the_town(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path, *_line_of_three(), config=CONFIG)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        main(["next", "--take", f"{FATHER}:cech"])
    assert json.loads(capsys.readouterr().out)["created"] == {"@stopa": "st-0001"}
    made = json.loads(next(tmp_path.glob("data/lead/st-0001.json")).read_text("utf-8"))
    assert made["title"].startswith("Horní Testov: ")
    assert set(made["about"]) == {P, FATHER, GRANDFATHER, TOWN}
    with open_store(project) as store:
        assert next_tips(store, project, None, detail=True).items == ()
