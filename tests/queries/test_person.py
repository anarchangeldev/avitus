"""The person card (`rodokmen person show`); all persons are invented."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import CoupleEvent, EventValue, NameValue, ParentChild
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    IdentificationState,
    LifeStatus,
    NameKind,
    ParentKind,
    ReasoningKind,
    ReasoningState,
    Sex,
)
from rodokmen.model.ids import LeadId, NoteId, PersonId, PlaceId, ReasoningId, RelationshipId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect
from rodokmen.model.research import Reasoning
from rodokmen.model.values import PersonName, PlaceRef
from rodokmen.queries.person import PersonCard, person_card
from rodokmen.queries.views import DEFAULT_LIMIT
from rodokmen.storage.store import Store
from tests.factories import (
    attr,
    couple,
    evidence_chain,
    evidence_ref,
    fact,
    identification,
    lead,
    note,
    parent_child,
    person,
    persona,
    place,
    record,
    source,
)
from tests.project import make_project, open_store

CHILD, P, FATHER, MOTHER, WIFE = "os-0001", "os-0002", "os-0003", "os-0004", "os-0005"
CONFIG = ProjectConfig(data_format=1, name="Test", root_person=PersonId(CHILD))


def name(id: str, who: str, given: str, surname: str, kind: NameKind = NameKind.BIRTH) -> Entity:
    value = NameValue(name=PersonName(kind=kind, given=given, surname=surname))
    return fact(FactKind.NAME, id, who, value=value, evidence=(evidence_ref(who),))


def event(id: str, kind: FactKind, who: str, date: str, *, preferred: bool = False) -> Entity:
    value = EventValue(date=parse_cs(date) if date else None)
    return fact(kind, id, who, value=value, preferred=preferred, evidence=(evidence_ref(who),))


def family(personas: int = 2) -> list[Entity]:
    """P with parents, a wife, a child (the root person) and `personas` accepted personas."""
    reasoning = Reasoning(
        id=ReasoningId("uv-0001"),
        kind=ReasoningKind.CONCLUSION,
        state=ReasoningState.VALID,
        text="Platná úvaha",
        about=(PersonId(P),),
        attribution=attr(),
    )
    withdrawn = Reasoning(
        id=ReasoningId("uv-0002"),
        kind=ReasoningKind.CONCLUSION,
        state=ReasoningState.WITHDRAWN,
        text="Odvolaná úvaha",
        about=(PersonId(P),),
        attribution=attr(),
    )
    out: list[Entity] = [
        person(CHILD),
        person(P),
        person(FATHER),
        person(MOTHER, Sex.F),
        person(WIFE, Sex.F),
        name("tv-000001", P, "Jan", "Novák"),
        name("tv-000002", FATHER, "Josef", "Novák"),
        name("tv-000003", MOTHER, "Anna", "Nováková"),
        name("tv-000004", WIFE, "Marie", "Svobodová"),
        name("tv-000005", CHILD, "Petr", "Novák"),
        event("tv-000006", FactKind.BIRTH, P, "1850"),
        event("tv-000007", FactKind.DEATH, P, "1910", preferred=True),
        fact(FactKind.OCCUPATION, "tv-000008", P, evidence=(evidence_ref(P),)),
        parent_child("vz-000001", FATHER, P, preferred=True, evidence=(evidence_ref(P),)),
        parent_child("vz-000002", MOTHER, P, preferred=True, evidence=(evidence_ref(P),)),
        parent_child("vz-000003", P, CHILD, preferred=True, evidence=(evidence_ref(P),)),
        place("mi-0001", "Testov"),
        couple(
            "vz-000004",
            P,
            WIFE,
            evidence=(evidence_ref(P),),
            events=(
                CoupleEvent(
                    kind=CoupleEventKind.MARRIAGE,
                    date=parse_cs("1875"),
                    place=PlaceRef(place=PlaceId("mi-0001"), original="Testov"),
                    certainty=Certainty.DOCUMENTED,
                    evidence=(evidence_ref(P),),
                ),
            ),
        ),
        lead("st-0001", "Stopa na mlýn", about=(P,)),
        lead("st-0002", "Cizí stopa", about=(FATHER,)),
        note("po-0001", "Bez osoby"),
        reasoning,
        withdrawn,
    ]
    for who in (CHILD, FATHER, MOTHER, WIFE):
        out += evidence_chain(who)
    for n in range(1, personas + 1):
        out += evidence_chain(P, n)
    return out


def card_of(tmp_path: Path, entities: Sequence[Entity], who: str = P, limit: int | None = DEFAULT_LIMIT) -> PersonCard:
    project = make_project(tmp_path, *entities, config=CONFIG)
    with open_store(project) as store:
        return person_card(store, project, PersonId(who), limit)


def test_card_has_everything_in_one_call(tmp_path: Path) -> None:
    card = card_of(tmp_path, family())
    assert card.person.name == "Jan Novák" and card.person.years == "1850–1910"
    assert card.kekule == (2,)
    assert (card.sex, card.life, card.private, card.redirected_from) == (Sex.M, LifeStatus.DECEASED, False, None)
    assert [p.person.id for p in card.parents] == [FATHER, MOTHER]
    assert [(p.relationship, p.preferred) for p in card.parents] == [("vz-000001", True), ("vz-000002", True)]
    assert [f.text for f in card.names.items] == ["Jan Novák"]
    assert [f.kind for f in card.facts.items] == [FactKind.DEATH, FactKind.BIRTH, FactKind.OCCUPATION]
    [union] = card.couples
    assert union.relationship == RelationshipId("vz-000004")
    assert union.partner is not None and union.partner.name == "Marie Svobodová"
    assert union.partner_name is None and union.marriage == "1875, Testov"
    assert [c.name for c in card.children.items] == ["Petr Novák"]
    assert card.personas.accepted == 2 and card.personas.proposed == 0
    assert [line.id for line in card.personas.items.items] == ["vy-000101", "vy-000102"]
    assert [x.id for x in card.leads.items] == [LeadId("st-0001")]
    assert card.notes.items == ()
    assert [r.id for r in card.reasonings.items] == [ReasoningId("uv-0001")]


def test_card_clips_long_lists(tmp_path: Path) -> None:  # Review Focus 4
    card = card_of(tmp_path, family(personas=40))
    assert card.personas.accepted == 40
    assert len(card.personas.items.items) == 10 and card.personas.items.more == 30


def test_detail_keeps_everything(tmp_path: Path) -> None:
    card = card_of(tmp_path, family(personas=40), limit=None)
    assert len(card.personas.items.items) == 40 and card.personas.items.more == 0


def test_proposed_after_accepted_and_rejected_left_out(tmp_path: Path) -> None:
    extra: list[Entity] = [
        source("zd-0001"),
        record("ci-000900", "zd-0001"),
        persona("vy-000901", "ci-000900"),
        persona("vy-000902", "ci-000900"),
        identification("zt-0900", "vy-000901", P, IdentificationState.PROPOSED),
        identification("zt-0901", "vy-000902", P, IdentificationState.REJECTED),
    ]
    card = card_of(tmp_path, family() + extra)
    assert (card.personas.accepted, card.personas.proposed) == (2, 1)
    assert [line.id for line in card.personas.items.items] == ["vy-000101", "vy-000102", "vy-000901"]


def test_conflicts_stay_with_the_preferred(tmp_path: Path) -> None:  # R13
    card = card_of(tmp_path, [*family(), event("tv-000009", FactKind.DEATH, P, "1911")])
    [conflict] = card.conflicts
    assert conflict.facts == ("tv-000007", "tv-000009") and conflict.preferred == "tv-000007"


def test_single_parent_couple_and_notes(tmp_path: Path) -> None:
    entities = [
        *family(),
        couple("vz-000005", P, partner_name=PersonName(given="Eva", surname="Malá"), evidence=(evidence_ref(P),)),
        evolve(note("po-0002", "O Janovi"), about=(PersonId(P),)),
    ]
    card = card_of(tmp_path, entities)
    unknown = card.couples[1]
    assert (unknown.partner, unknown.partner_name, unknown.marriage) == (None, "Eva Malá", None)
    assert [n.id for n in card.notes.items] == [NoteId("po-0002")]


def test_disproved_child_is_left_out_but_parent_candidate_stays(tmp_path: Path) -> None:
    wrong: list[Entity] = [
        person("os-0006"),
        person("os-0007"),
        parent_child("vz-000006", P, "os-0006", certainty=Certainty.DISPROVED, evidence=(evidence_ref(P),)),
        parent_child("vz-000007", "os-0007", P, certainty=Certainty.DISPROVED, evidence=(evidence_ref(P),)),
    ]
    card = card_of(tmp_path, family() + wrong)
    assert [c.id for c in card.children.items] == [CHILD]
    assert [p.person.id for p in card.parents] == [FATHER, MOTHER, "os-0007"]


def test_disproved_couple_is_left_out(tmp_path: Path) -> None:
    wrong = couple("vz-000005", P, MOTHER, certainty=Certainty.DISPROVED, evidence=(evidence_ref(P),))
    card = card_of(tmp_path, [*family(), wrong])
    assert [c.relationship for c in card.couples] == ["vz-000004"]


def test_disproved_parent_is_last_even_when_preferred(tmp_path: Path) -> None:
    entities = [e for e in family() if not (isinstance(e, ParentChild) and e.id == "vz-000001")] + [
        person("os-0006"),
        parent_child(
            "vz-000001", FATHER, P, preferred=True, certainty=Certainty.DISPROVED, evidence=(evidence_ref(P),)
        ),
        parent_child("vz-000006", "os-0006", P, evidence=(evidence_ref(P),)),
    ]
    card = card_of(tmp_path, entities)
    assert [p.person.id for p in card.parents] == [MOTHER, "os-0006", FATHER]


def test_children_of_other_kinds_and_listed_once(tmp_path: Path) -> None:
    extra: list[Entity] = [
        person("os-0006"),
        person("os-0007"),
        parent_child("vz-000006", P, "os-0006", kind=ParentKind.ADOPTIVE, evidence=(evidence_ref(P),)),
        parent_child("vz-000007", P, "os-0007", certainty=Certainty.DISPROVED, evidence=(evidence_ref(P),)),
        parent_child("vz-000008", P, "os-0007", kind=ParentKind.ADOPTIVE, evidence=(evidence_ref(P),)),
    ]
    card = card_of(tmp_path, family() + extra)
    assert [c.id for c in card.children.items] == [CHILD, "os-0006", "os-0007"]
    assert card.children.more == 0
    assert [c.kind for c in card.children.items] == [ParentKind.BIOLOGICAL, ParentKind.ADOPTIVE, ParentKind.ADOPTIVE]
    assert card.model_dump(mode="json")["children"]["items"][1]["kind"] == "adoptive"
    lines = card.as_text().splitlines()
    rows = lines[lines.index("Děti:") + 1 :]
    assert rows[0] == f"- {CHILD} Petr Novák"  # blood is not said
    assert rows[1].startswith("- os-0006") and rows[1].endswith("[adoptivní]")


def test_child_with_two_kinds_of_link_takes_the_preferred_else_blood(tmp_path: Path) -> None:
    def link(n: int, child: str, kind: ParentKind, *, preferred: bool = False) -> Entity:
        return parent_child(f"vz-{n:06d}", P, child, kind=kind, preferred=preferred, evidence=(evidence_ref(P),))

    extra: list[Entity] = [
        person("os-0006"),
        person("os-0007"),
        person("os-0008"),
        link(6, "os-0006", ParentKind.ADOPTIVE),
        link(7, "os-0006", ParentKind.BIOLOGICAL, preferred=True),
        parent_child("vz-000010", "os-0008", "os-0007", preferred=True, evidence=(evidence_ref(P),)),
        link(8, "os-0007", ParentKind.BIOLOGICAL),
        link(9, "os-0007", ParentKind.STEP, preferred=True),
    ]
    card = card_of(tmp_path, family() + extra)
    assert [c.kind for c in card.children.items][1:] == [ParentKind.BIOLOGICAL, ParentKind.STEP]


@pytest.mark.parametrize(
    ("certainty", "marriage"), [(Certainty.PROBABLE, "bez data a místa"), (Certainty.DISPROVED, None)]
)
def test_marriage_without_data_and_disproved(tmp_path: Path, certainty: Certainty, marriage: str | None) -> None:
    event_ = CoupleEvent(kind=CoupleEventKind.MARRIAGE, certainty=certainty, evidence=(evidence_ref(P),))
    other = couple("vz-000005", P, MOTHER, events=(event_,), evidence=(evidence_ref(P),))
    card = card_of(tmp_path, [*family(), other])
    [line] = [c for c in card.couples if c.relationship == "vz-000005"]
    assert line.marriage == marriage


@pytest.mark.parametrize(("root", "numbers"), [("os-0099", (2,)), ("os-0098", ())])
def test_root_person_merged_or_missing(tmp_path: Path, root: str, numbers: tuple[int, ...]) -> None:
    config = ProjectConfig(data_format=1, name="Test", root_person=PersonId(root))
    project = make_project(tmp_path, *family(), config=config)
    with open_store(project) as store:
        with store.transaction() as tx:
            tx.add_redirect(IdRedirect(old=PersonId("os-0099"), new=(PersonId(CHILD),)))
        assert person_card(store, project, PersonId(P), DEFAULT_LIMIT).kekule == numbers


def test_without_root_person_no_kekule(tmp_path: Path) -> None:
    project = make_project(tmp_path, *family())
    with open_store(project) as store:
        assert person_card(store, project, PersonId(P), DEFAULT_LIMIT).kekule == ()


def test_card_follows_redirect(tmp_path: Path) -> None:  # Review Focus 1
    project = make_project(tmp_path, *family(), config=CONFIG)
    with open_store(project) as store:
        with store.transaction() as tx:
            tx.add_redirect(IdRedirect(old=PersonId("os-0099"), new=(PersonId(P),)))
        card = person_card(store, project, PersonId("os-0099"), DEFAULT_LIMIT)
    assert card.person.id == P and card.redirected_from == PersonId("os-0099")


def test_unknown_person(tmp_path: Path) -> None:
    project = make_project(tmp_path, *family())
    with open_store(project) as store, pytest.raises(RodokmenError) as e:
        person_card(store, project, PersonId("os-9999"), DEFAULT_LIMIT)
    assert e.value.code == "not_found"


def test_text(tmp_path: Path) -> None:
    text = card_of(tmp_path, family(personas=12)).as_text()
    assert text.splitlines()[0] == "os-0002 Jan Novák (1850–1910) – muž, zemřelý, Kekulé 2"
    for part in (
        "Jména:",
        "Fakta:",
        "Rodiče:",
        "os-0003 Josef Novák",
        "Páry:",
        "sňatek 1875, Testov",
        "Děti:",
        "Persony: 12 přijatých, 0 navržených",
        "… a 2 dalších (--detail)",
        "Stopy:",
        "st-0001",
        "Úvahy:",
    ):
        assert part in text
    assert "Rozpory:" not in text and "Poznámky:" not in text


def test_text_shows_conflicts_and_redirect(tmp_path: Path) -> None:
    project = make_project(tmp_path, *family(), event("tv-000009", FactKind.DEATH, P, "1911"), config=CONFIG)
    with open_store(project) as store:
        with store.transaction() as tx:
            tx.add_redirect(IdRedirect(old=PersonId("os-0099"), new=(PersonId(P),)))
        text = person_card(store, project, PersonId("os-0099"), DEFAULT_LIMIT).as_text()
    assert "přesměrováno z os-0099" in text
    assert "Rozpory:\n- úmrtí: tv-000007, tv-000009 (preferovaný tv-000007)" in text


def large(store_personas: int = 40) -> list[Entity]:
    """The budget case: 40 personas, 10 more facts, 12 children."""
    out = family(personas=store_personas)
    for i in range(10):
        value_id = f"tv-{100 + i:06d}"
        out.append(event(value_id, FactKind.EMIGRATION, P, f"{1860 + i}"))
    for i in range(12):
        child = f"os-{10 + i:04d}"
        out += [
            person(child),
            *evidence_chain(child),
            name(f"tv-{200 + i:06d}", child, "František", "Novák"),
            event(f"tv-{300 + i:06d}", FactKind.BIRTH, child, f"{1876 + i}"),
            parent_child(f"vz-{100 + i:06d}", P, child, preferred=True, evidence=(evidence_ref(P),)),
        ]
    return out


def test_card_of_a_large_person_fits_the_budget(tmp_path: Path) -> None:
    card = card_of(tmp_path, large())
    assert card.facts.more == 3 and card.children.more == 3
    assert len(card.model_dump_json()) <= 6000


def test_store_reads_only(tmp_path: Path) -> None:
    project = make_project(tmp_path, *family(), config=CONFIG)
    store = Store.open(project)
    before = store.conn.total_changes
    person_card(store, project, PersonId(P), None)
    assert store.conn.total_changes == before
    store.close()


@pytest.mark.parametrize(
    ("sex", "life", "expected"),
    [
        (Sex.M, LifeStatus.DECEASED, "muž, zemřelý"),
        (Sex.F, LifeStatus.DECEASED, "žena, zemřelá"),
        (Sex.U, LifeStatus.DECEASED, "pohlaví neznámé, zemřel(a)"),
        (Sex.F, LifeStatus.LIVING, "žena, žijící"),
    ],
)
def test_life_is_said_by_sex(tmp_path: Path, sex: Sex, life: LifeStatus, expected: str) -> None:
    text = card_of(tmp_path, [evolve(person(P, sex), life=life)]).as_text()
    assert expected in text.splitlines()[0]
