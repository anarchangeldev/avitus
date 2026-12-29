"""Facts and relationships taken over from accepted personas of a foreign tree, over invented people."""

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest

from rodokmen import clock
from rodokmen.cli import main
from rodokmen.errors import RodokmenError
from rodokmen.exchange import adopt as adopt_module
from rodokmen.exchange.adopt import AdoptResult, adopt, adopt_source
from rodokmen.exchange.compare import compare_source
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import (
    AttributeFact,
    AttributeValue,
    Couple,
    CoupleEvent,
    EventFact,
    EventValue,
    NameFact,
    ParentChild,
)
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    DetailKind,
    FactKind,
    IdentificationState,
    LifeStatus,
    NameKind,
    ParentKind,
    RecordState,
    Sex,
)
from rodokmen.model.ids import Agent, IdentificationId, PersonId, PlaceId, RecordId, RelationshipId, SourceId
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import PlaceRef
from rodokmen.project import load_project
from rodokmen.queries.facts import AnyFact, candidate_facts, conflicts, preferred_fact
from rodokmen.storage import store as store_module
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.apply import FindingResult, apply_finding
from rodokmen.write.conclusions import set_identification_state
from tests.exchange.tree_and_ours import (
    REGISTER,
    TREE,
    aged,
    at,
    born,
    family,
    husband,
    in_tree,
    linked,
    on,
    ours,
    says,
    sexed,
    tree_source,
    vy,
    wife,
    zt,
)
from tests.factories import attr, couple, evidence_chain, evidence_ref, fact, parent_child, person, place
from tests.project import make_project, open_store

NOTHING = AdoptResult(facts_new=0, evidence_added=0, relations_new=0, skipped=())
OS1 = PersonId("os-0001")
IN_REGISTER = PlaceRef(place=PlaceId("mi-0001"))
REF1 = EvidenceRef(record=RecordId("ci-500001"), persona=vy(1))


def opened(tmp_path: Path, *entities: Entity, held_by: str | None = None) -> AbstractContextManager[Store]:
    return open_store(make_project(tmp_path, *REGISTER, *tree_source(held_by=held_by), *entities))


def facts(store: Store, kind: FactKind, person: PersonId = OS1) -> tuple[AnyFact, ...]:
    return candidate_facts(store, person, kind)


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in sorted((root / "data").rglob("*.json"))}


def all_of[E: Entity](store: Store, kind: EntityKind, cls: type[E]) -> list[E]:
    return [e for e in store.iter(kind) if isinstance(e, cls)]


# --- facts -----------------------------------------------------------------------------------------------------


def test_adopt_never_beats_documented(tmp_path: Path) -> None:
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1851"), on(DetailKind.DEATH_DATE, "1900")),
        *ours(1, "Karel", "Novotný", "1850"),
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))
        birth = facts(store, FactKind.BIRTH)
        assert (r.facts_new, r.evidence_added) == (2, 1)  # the birth and the death; the name is ours already
        assert [f.preferred for f in birth] == [True, False]
        assert [f.certainty for f in birth] == [Certainty.DOCUMENTED, Certainty.FOREIGN_TREE]
        assert birth[1].evidence == (REF1,)
        assert birth[1].attribution.by == Agent("claude")
        (death,) = facts(store, FactKind.DEATH)
        assert (death.preferred, death.certainty) == (True, Certainty.FOREIGN_TREE)
        (name,) = facts(store, FactKind.NAME)
        assert name.evidence == (evidence_ref("os-0001"), REF1)
        assert store.integrity() == ()


def test_a_documented_fact_nobody_marked_stays_the_shown_one(tmp_path: Path) -> None:
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1851")),
        *ours(1, "Karel", "Novotný", "1850", preferred=False),
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        adopt(store, zt(1))
        shown = preferred_fact(store, OS1, FactKind.BIRTH)
        assert shown is not None and shown.certainty is Certainty.DOCUMENTED


def test_adopt_twice_adds_nothing(tmp_path: Path) -> None:
    he, she = in_tree(1, "Karel", "Novotný", born("1850"), parents=(3,)), in_tree(2, "Anna", "Dvořáková")
    entities = (
        *he,
        *she,
        *in_tree(3, "Josef", "Novotný"),
        *family(1, he, she, on(DetailKind.MARRIAGE_DATE, "1875"), at(DetailKind.EVENT_PLACE, "Testov")),
        *ours(1, "Karel", "Novotný"),
        *ours(2, "Anna", "Dvořáková", sex=Sex.F),
        *ours(3, "Josef", "Novotný"),
        *(linked(n, vy(n), n) for n in (1, 2, 3)),
        linked(4, husband(1), 1),
        linked(5, wife(1), 2),
    )
    with opened(tmp_path, *entities) as store:
        first = [adopt(store, zt(n)) for n in range(1, 6)]
        assert sum(r.relations_new for r in first) == 2
        before = snapshot(tmp_path)
        assert [adopt(store, zt(n)) for n in range(1, 6)] == [NOTHING] * 5
        assert snapshot(tmp_path) == before
        assert store.integrity() == ()


def test_adopt_from_family_tree_gives_family(tmp_path: Path) -> None:
    entities = (*in_tree(1, "Karel", "Novotný", born("1850")), *ours(1, "Karel", "Novotný"), linked(1, vy(1), 1))
    with opened(tmp_path, *entities, held_by="os-0001") as store:
        adopt(store, zt(1))
        assert [f.certainty for f in facts(store, FactKind.BIRTH)] == [Certainty.FAMILY]


def test_same_value_in_other_words_adds_only_evidence(tmp_path: Path) -> None:
    """The day and the wording of the place decide, not how the date is written."""
    theirs = evolve(born("1. 5. 1850"), value=evolve(parse_cs("1. 5. 1850"), original="1 MAY 1850"))
    entities = (
        *in_tree(1, "Karel", "Novotný", theirs, at(DetailKind.BIRTH_PLACE, "Testov")),
        *ours(1, "Karel", "Novotný", "1. 5. 1850", place="Testov"),
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))
        assert (r.facts_new, r.evidence_added, r.skipped) == (0, 2, ())
        (birth,) = facts(store, FactKind.BIRTH)
        assert birth.certainty is Certainty.DOCUMENTED
        assert birth.evidence[-1] == REF1


def test_another_place_is_another_fact(tmp_path: Path) -> None:
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1850"), at(DetailKind.BIRTH_PLACE, "Jinov")),
        *ours(1, "Karel", "Novotný", "1850", place="Testov"),
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        assert adopt(store, zt(1)).facts_new == 1


@pytest.mark.parametrize(
    ("wording", "own_wording", "new"),
    [
        ("Testov, okres Jinov", None, 0),
        ("Testov, okres Jinov", "in Testow", 0),
        ("TESTOV", None, 0),
        ("mlýn v obci Testov", None, 1),
        ("Nový Testov, okres Jinov", None, 1),  # another village
        ("Lhota, okres Testov", None, 1),
        ("Jinov", None, 1),
        ("Testovice", None, 1),
    ],
)
@pytest.mark.parametrize("cited", [True, False])
def test_the_tree_names_our_place_in_words(
    tmp_path: Path, wording: str, own_wording: str | None, new: int, cited: bool
) -> None:
    """Our place is in the register, the tree writes its name: also our own tree coming back from an export."""
    where = evolve(IN_REGISTER, original=own_wording)
    converted = evolve(
        fact(FactKind.BIRTH, "tv-000012", "os-0001", value=EventValue(date=parse_cs("1850"), place=where)),
        evidence=(REF1 if cited else evidence_ref("os-0001"),),
    )
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1850"), at(DetailKind.BIRTH_PLACE, wording)),
        *ours(1, "Karel", "Novotný"),
        place("mi-0001"),
        converted,
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))
        assert r.facts_new == new
        left_out = (f"místo „{wording}“ zůstává u persony, stejný fakt už máme",)
        assert r.skipped == (left_out if not new and "," in wording else ())
        assert len(facts(store, FactKind.BIRTH)) == 1 + new
        if not new:
            assert not conflicts(store, OS1)
            evidence = converted.evidence if cited else (*converted.evidence, REF1)
            assert store.get(converted.id) == evolve(converted, evidence=evidence)


def test_a_disproved_value_does_not_come_back(tmp_path: Path) -> None:
    wrong = fact(
        FactKind.BIRTH, "tv-000099", "os-0001", value=EventValue(date=parse_cs("1850")), certainty=Certainty.DISPROVED
    )
    entities = (*in_tree(1, "Karel", "Novotný", born("1850")), *ours(1, "Karel", "Novotný"), wrong)
    with opened(tmp_path, *entities, linked(1, vy(1), 1)) as store:
        assert adopt(store, zt(1)).facts_new == 0
        assert facts(store, FactKind.BIRTH) == ()


def test_a_denied_value_does_not_come_back(tmp_path: Path) -> None:
    denied = evolve(fact(FactKind.OCCUPATION, "tv-000099", OS1, value=AttributeValue(text="mlynář")), negated=True)
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1850"), says(DetailKind.OCCUPATION, "mlynář")),
        *ours(1, "Karel", "Novotný", "1850"),
        denied,
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))
        assert r.facts_new == 0
        assert r.skipped == ("occupation „mlynář“: náš fakt tv-000099 to popírá",)
        assert store.get(denied.id) == denied


def test_a_denied_value_makes_place_for_another(tmp_path: Path) -> None:
    denied = evolve(
        fact(FactKind.BIRTH, "tv-000099", OS1, value=EventValue(date=parse_cs("1849")), preferred=False), negated=True
    )
    entities = (*in_tree(1, "Karel", "Novotný", born("1850")), *ours(1, "Karel", "Novotný"), denied)
    with opened(tmp_path, *entities, linked(1, vy(1), 1)) as store:
        adopt(store, zt(1))
        (birth,) = facts(store, FactKind.BIRTH)
        assert birth.preferred


def test_foreign_text_is_never_our_key(tmp_path: Path) -> None:
    """`@slovo` and `{@slovo}` would be local keys of the finding."""
    says_so = (says(DetailKind.OCCUPATION, "@mlynar"), says(DetailKind.OTHER, "viz {@otec}"))
    entities = (*in_tree(1, "Karel", "Novotný", born("1850"), *says_so), *ours(1, "Karel", "Novotný", "1850"))
    with opened(tmp_path, *entities, linked(1, vy(1), 1)) as store:
        assert adopt(store, zt(1)).facts_new == 2
        (occupation,) = facts(store, FactKind.OCCUPATION)
        assert isinstance(occupation.value, AttributeValue) and occupation.value.text == "mlynar"
        assert adopt(store, zt(1)) == NOTHING


def test_evidence_without_the_persona_is_enough(tmp_path: Path) -> None:
    """The conversion of the old data cites the record of the tree only."""
    cited = fact(
        FactKind.BIRTH,
        "tv-000099",
        "os-0001",
        value=EventValue(date=parse_cs("1850")),
        evidence=(EvidenceRef(record=REF1.record),),
    )
    entities = (*in_tree(1, "Karel", "Novotný", born("1850")), *ours(1, "Karel", "Novotný"), cited)
    with opened(tmp_path, *entities, linked(1, vy(1), 1)) as store:
        assert adopt(store, zt(1)).evidence_added == 1  # only the name


def test_events_get_their_place_age_and_cause(tmp_path: Path) -> None:
    details = (
        at(DetailKind.EVENT_PLACE, "Nikde"),  # an undated event: nobody knows which one
        sexed(Sex.M),
        born("1850"),
        at(DetailKind.BIRTH_PLACE, "Testov"),
        on(DetailKind.BAPTISM_DATE, "2. 5. 1850"),
        at(DetailKind.EVENT_PLACE, "Křtinov"),
        on(DetailKind.DEATH_DATE, "1900"),
        at(DetailKind.EVENT_PLACE, "Umrlov"),
        aged(50),
        says(DetailKind.CAUSE_OF_DEATH, "souchotiny"),
        on(DetailKind.BURIAL_DATE, "3. 6. 1900"),
        says(DetailKind.OCCUPATION, "mlynář"),
        says(DetailKind.RELIGION, "katolík"),
        at(DetailKind.RESIDENCE, "Bydlov"),
        says(DetailKind.OTHER, "Titul: mistr"),
    )
    entities = (
        *in_tree(1, "Karel", "Novotný", *details, married="Veselý"),
        *evidence_chain("os-0001"),
        person("os-0001"),
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))

        def event(kind: FactKind) -> EventValue:
            (found,) = facts(store, kind)
            assert isinstance(found, EventFact) and found.preferred
            return found.value

        def text(kind: FactKind) -> AttributeValue:
            (found,) = facts(store, kind)
            assert isinstance(found, AttributeFact) and not found.preferred
            return found.value

        assert event(FactKind.BIRTH).place == PlaceRef(original="Testov")
        assert event(FactKind.BAPTISM).place == PlaceRef(original="Křtinov")
        death = event(FactKind.DEATH)
        assert death.place == PlaceRef(original="Umrlov")
        assert death.age is not None and death.age.years == 50
        assert death.cause == "souchotiny"
        assert event(FactKind.BURIAL).place is None
        assert text(FactKind.OCCUPATION).text == "mlynář"
        assert text(FactKind.RELIGION).text == "katolík"
        assert text(FactKind.RESIDENCE).place == PlaceRef(original="Bydlov")
        assert text(FactKind.OTHER).text == "Titul: mistr"
        names = [f for f in facts(store, FactKind.NAME) if isinstance(f, NameFact)]
        assert [(f.value.name.kind, f.value.name.surname, f.preferred) for f in names] == [
            (NameKind.BIRTH, "Novotný", True),
            (NameKind.MARRIED, "Veselý", False),
        ]
        assert names[0].value.name.surname_id == "pj-0001"
        assert r.facts_new == 10
        assert r.skipped == ("event_place „Nikde“: u persony není vidět, ke které události patří",)


def test_places_of_events_without_a_date_become_facts(tmp_path: Path) -> None:
    details = (
        born("1850"),
        at(DetailKind.BAPTISM_PLACE, "Křtinov"),
        at(DetailKind.DEATH_PLACE, "Umrlov"),
        aged(50),
        at(DetailKind.BURIAL_PLACE, "Hrobov"),
    )
    entities = (*in_tree(1, "Karel", "Veselý", *details), *ours(1, "Karel", "Veselý"), linked(1, vy(1), 1))
    with opened(tmp_path, *entities) as store:
        assert adopt(store, zt(1)).skipped == ()
        found = {
            f.kind: f.value
            for kind in (FactKind.BIRTH, FactKind.BAPTISM, FactKind.DEATH, FactKind.BURIAL)
            for f in facts(store, kind)
            if isinstance(f, EventFact)
        }
    assert found[FactKind.BIRTH].place is None
    assert found[FactKind.BAPTISM] == EventValue(place=PlaceRef(original="Křtinov"))
    death = found[FactKind.DEATH]
    assert death.place == PlaceRef(original="Umrlov") and death.age is not None and death.date is None
    assert found[FactKind.BURIAL] == EventValue(place=PlaceRef(original="Hrobov"))


def test_two_births_in_the_tree_give_one_preferred(tmp_path: Path) -> None:
    entities = (*in_tree(1, "Karel", "Novotný", born("1850"), born("1852")), *ours(1, "Karel", "Novotný"))
    with opened(tmp_path, *entities, linked(1, vy(1), 1)) as store:
        adopt(store, zt(1))
        assert [f.preferred for f in facts(store, FactKind.BIRTH)] == [True, False]


@pytest.mark.parametrize("birth", ["1980", None, "po 1850", "35", "1. 1. 35"])
def test_adopt_living_persona_only_name(tmp_path: Path, birth: str | None) -> None:
    details = (sexed(Sex.M), *([born(birth)] if birth else []), says(DetailKind.OCCUPATION, "mlynář"))
    entities = (
        *in_tree(1, "Karel", "Novotný", *details),
        *evidence_chain("os-0001"),
        person("os-0001"),
        linked(1, vy(1), 1),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))
        assert r.facts_new == 1
        assert [f.kind for f in all_of(store, EntityKind.FACT, NameFact)] == [FactKind.NAME]
        assert all_of(store, EntityKind.FACT, EventFact) == all_of(store, EntityKind.FACT, AttributeFact) == []
        assert r.skipped == ("osoba stromu může žít: z údajů převzato jen jméno",)


def died_in_tree(*more: Entity) -> tuple[Entity, ...]:
    """Born in 1980 and dead, nobody says when."""
    rec, who = in_tree(1, "Karel", "Novotný", born("1980"), says(DetailKind.OCCUPATION, "mlynář"))
    return (rec, evolve(who, died=True), *evidence_chain("os-0001"), person("os-0001"), linked(1, vy(1), 1), *more)


def test_undated_death_of_the_tree_is_adopted(tmp_path: Path) -> None:
    with opened(tmp_path, *died_in_tree()) as store:
        assert adopt(store, zt(1)).facts_new == 4  # name, birth, occupation, death
        (death,) = facts(store, FactKind.DEATH)
        assert (death.value, death.preferred, death.evidence) == (EventValue(), True, (REF1,))
        assert adopt(store, zt(1)).facts_new == 0


def test_undated_death_adds_nothing_to_ours(tmp_path: Path) -> None:
    ours = fact(FactKind.DEATH, "tv-000901", "os-0001", value=EventValue(date=parse_cs("1999")))
    with opened(tmp_path, *died_in_tree(ours)) as store:
        assert adopt(store, zt(1)).facts_new == 3
        assert facts(store, FactKind.DEATH) == (ours,)


def test_our_living_person_gets_only_the_name(tmp_path: Path) -> None:
    alive = evolve(person("os-0001"), life=LifeStatus.LIVING)
    entities = (*in_tree(1, "Karel", "Novotný", born("1850")), *evidence_chain("os-0001"), alive, linked(1, vy(1), 1))
    with opened(tmp_path, *entities) as store:
        assert adopt(store, zt(1)).facts_new == 1


def test_person_without_a_name_in_the_tree(tmp_path: Path) -> None:
    rec, who = in_tree(1, "Karel", "Novotný", born("1850"))
    nameless = evolve(who, names=({"original": "(bez jména)"},))
    with opened(tmp_path, rec, nameless, *ours(1, "Karel", "Novotný"), linked(1, vy(1), 1)) as store:
        r = adopt(store, zt(1))
        assert (r.facts_new, r.evidence_added) == (1, 0)


# --- parents ---------------------------------------------------------------------------------------------------


def child_and_parents(*, pedigree: ParentKind | None = None) -> tuple[Entity, ...]:
    return (
        *in_tree(1, "Karel", "Novotný", parents=(2, 3), pedigree=pedigree),
        *in_tree(2, "Josef", "Novotný"),
        *in_tree(3, "Anna", "Dvořáková"),
        *ours(1, "Karel", "Novotný"),
        *ours(2, "Josef", "Novotný"),
        *ours(3, "Anna", "Dvořáková", sex=Sex.F),
        linked(1, vy(1), 1),
        linked(2, vy(2), 2),
    )


def test_only_accepted_parents(tmp_path: Path) -> None:
    proposed = linked(3, vy(3), 3, IdentificationState.PROPOSED)
    with opened(tmp_path, *child_and_parents(), proposed) as store:
        r = adopt(store, zt(1))
        assert r.relations_new == 1
        assert r.skipped == (f"rodič {vy(3)} Anna Dvořáková nemá přijaté ztotožnění",)
        (link,) = all_of(store, EntityKind.PARENT_CHILD, ParentChild)
        assert (link.parent, link.child, link.kind) == ("os-0002", "os-0001", ParentKind.BIOLOGICAL)
        assert (link.preferred, link.certainty, link.evidence) == (True, Certainty.FOREIGN_TREE, (REF1,))


def test_pedigree_is_kept(tmp_path: Path) -> None:
    with opened(tmp_path, *child_and_parents(pedigree=ParentKind.ADOPTIVE), linked(3, vy(3), 3)) as store:
        assert adopt(store, zt(1)).relations_new == 2
        links = all_of(store, EntityKind.PARENT_CHILD, ParentChild)
        assert {(link.kind, link.preferred) for link in links} == {(ParentKind.ADOPTIVE, False)}


def test_another_father_is_only_a_candidate(tmp_path: Path) -> None:
    known = parent_child("vz-000001", "os-0004", "os-0001", preferred=True, certainty=Certainty.DOCUMENTED)
    with opened(tmp_path, *child_and_parents(), *ours(4, "Emil", "Novotný"), known) as store:
        adopt(store, zt(1))
        links = {link.parent: link.preferred for link in all_of(store, EntityKind.PARENT_CHILD, ParentChild)}
        assert links == {"os-0004": True, "os-0002": False}
        assert store.integrity() == ()


def test_after_a_disproved_father_the_new_one_is_preferred(tmp_path: Path) -> None:
    wrong = parent_child("vz-000001", "os-0004", "os-0001", certainty=Certainty.DISPROVED)
    with opened(tmp_path, *child_and_parents(), *ours(4, "Emil", "Novotný"), wrong) as store:
        adopt(store, zt(1))
        links = {link.parent: link.preferred for link in all_of(store, EntityKind.PARENT_CHILD, ParentChild)}
        assert links == {"os-0004": False, "os-0002": True}


@pytest.mark.parametrize(
    ("pedigree", "new"), [(None, 0), (ParentKind.UNKNOWN, 0), (ParentKind.ADOPTIVE, 0), (ParentKind.FOSTER, 1)]
)
def test_known_parent_gets_evidence(tmp_path: Path, pedigree: ParentKind | None, new: int) -> None:
    """A tree that does not say the kind agrees with any kind of ours."""
    known = parent_child("vz-000001", "os-0002", "os-0001", kind=ParentKind.ADOPTIVE, certainty=Certainty.DOCUMENTED)
    with opened(tmp_path, *child_and_parents(pedigree=pedigree), known) as store:
        assert adopt(store, zt(1)).relations_new == new
        first = all_of(store, EntityKind.PARENT_CHILD, ParentChild)[0]
        assert first.certainty is Certainty.DOCUMENTED
        assert (REF1 in first.evidence) == (new == 0)


def test_child_and_parent_accepted_as_one_person(tmp_path: Path) -> None:
    entities = (
        *in_tree(1, "Karel", "Novotný", parents=(2,)),
        *in_tree(2, "Karel", "Novotný"),
        *ours(1, "Karel", "Novotný"),
        linked(1, vy(1), 1),
        linked(2, vy(2), 1),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))
        assert r.relations_new == 0
        assert r.skipped == (f"rodič {vy(2)} Karel Novotný je přijatý jako táž osoba {OS1}",)


# --- couples ---------------------------------------------------------------------------------------------------


def married(*extra: Entity, wife_accepted: bool = True) -> tuple[Entity, ...]:
    he, she = in_tree(1, "Karel", "Novotný"), in_tree(2, "Anna", "Dvořáková")
    return (
        *he,
        *she,
        *family(1, he, she, on(DetailKind.MARRIAGE_DATE, "1875"), at(DetailKind.EVENT_PLACE, "Testov")),
        *ours(1, "Karel", "Novotný"),
        *ours(2, "Anna", "Dvořáková", sex=Sex.F),
        linked(1, husband(1), 1),
        *((linked(2, wife(1), 2),) if wife_accepted else ()),
        *extra,
    )


@pytest.mark.parametrize("side", [1, 2])
def test_couple_with_its_marriage_from_either_side(tmp_path: Path, side: int) -> None:
    with opened(tmp_path, *married()) as store:
        r = adopt(store, zt(side))
        assert (r.facts_new, r.evidence_added, r.relations_new) == (0, 0, 1)
        (pair,) = all_of(store, EntityKind.COUPLE, Couple)
        assert pair.partners == ("os-0001", "os-0002")
        assert pair.certainty is Certainty.FOREIGN_TREE
        (wedding,) = pair.events
        assert (wedding.kind, wedding.preferred) == (CoupleEventKind.MARRIAGE, True)
        assert wedding.date is not None and wedding.date.original == "1875"
        assert wedding.place == PlaceRef(original="Testov")
        assert wedding.evidence == pair.evidence == (EvidenceRef(record=RecordId("ci-600001"), persona=husband(1)),)
        assert adopt(store, zt(3 - side)) == NOTHING


def test_partner_without_identification(tmp_path: Path) -> None:
    with opened(tmp_path, *married(wife_accepted=False)) as store:
        r = adopt(store, zt(1))
        assert r == evolve(NOTHING, skipped=(f"partner {wife(1)} Anna Dvořáková nemá přijaté ztotožnění",))


def test_a_documented_marriage_stays_preferred(tmp_path: Path) -> None:
    ours_says = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE,
        date=parse_cs("1874"),
        certainty=Certainty.DOCUMENTED,
        preferred=True,
        evidence=(evidence_ref("os-0001"),),
    )
    known = couple("vz-000001", "os-0001", "os-0002", events=(ours_says,), certainty=Certainty.DOCUMENTED)
    with opened(tmp_path, *married(known)) as store:
        r = adopt(store, zt(1))
        assert (r.facts_new, r.relations_new) == (1, 0)
        (pair,) = all_of(store, EntityKind.COUPLE, Couple)
        assert pair.events[0] == ours_says
        assert [e.preferred for e in pair.events] == [True, False]
        assert pair.certainty is Certainty.DOCUMENTED


def test_the_same_marriage_gets_evidence(tmp_path: Path) -> None:
    ours_says = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE,
        date=parse_cs("1875"),
        place=PlaceRef(original="Testov"),
        certainty=Certainty.DOCUMENTED,
        preferred=True,
        evidence=(evidence_ref("os-0001"),),
    )
    known = couple("vz-000001", "os-0001", "os-0002", events=(ours_says,))
    with opened(tmp_path, *married(known)) as store:
        r = adopt(store, zt(1))
        assert (r.facts_new, r.evidence_added, r.relations_new) == (0, 2, 0)  # the couple and the marriage
        (pair,) = all_of(store, EntityKind.COUPLE, Couple)
        (wedding,) = pair.events
        assert wedding.evidence[-1].persona == husband(1)
        assert wedding.certainty is Certainty.DOCUMENTED


def test_a_marriage_the_conversion_took_from_the_record(tmp_path: Path) -> None:
    of_tree = EvidenceRef(record=RecordId("ci-600001"), persona=husband(1))
    converted = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE,
        date=parse_cs("1875"),
        place=IN_REGISTER,
        certainty=Certainty.FAMILY,
        evidence=(of_tree,),
    )
    known = evolve(couple("vz-000001", "os-0001", "os-0002", events=(converted,)), evidence=(of_tree,))
    with opened(tmp_path, *married(known, place("mi-0001"))) as store:
        assert adopt(store, zt(1)) == NOTHING
        assert store.get(known.id) == known


def test_family_with_one_partner_makes_no_couple(tmp_path: Path) -> None:
    he = in_tree(1, "Karel", "Novotný")
    entities = (*he, *family(1, he, None, on(DetailKind.MARRIAGE_DATE, "1875")), *ours(1, "Karel", "Novotný"))
    with opened(tmp_path, *entities, linked(1, husband(1), 1)) as store:
        r = adopt(store, zt(1))
        assert r == evolve(NOTHING, skipped=("rodina nemá ve stromu druhého partnera, sňatek zůstává u persony",))


# --- what cannot be adopted ------------------------------------------------------------------------------------


@pytest.mark.parametrize("state", [IdentificationState.PROPOSED, IdentificationState.REJECTED])
def test_adopt_only_accepted(tmp_path: Path, state: IdentificationState) -> None:
    entities = (*in_tree(1, "Karel", "Novotný"), *ours(1, "Karel", "Novotný"), linked(1, vy(1), 1, state))
    with opened(tmp_path, *entities) as store:
        with pytest.raises(RodokmenError) as err:
            adopt(store, zt(1))
        assert err.value.code == "adopt_not_accepted"


def test_adopt_only_from_a_tree(tmp_path: Path) -> None:
    with opened(tmp_path, *ours(1, "Karel", "Novotný")) as store:
        with pytest.raises(RodokmenError) as err:
            adopt(store, IdentificationId("zt-0001"))
        assert err.value.code == "adopt_not_tree"
        with pytest.raises(RodokmenError) as err:
            adopt_source(store, SourceId("zd-0001"))
        assert err.value.code == "adopt_not_tree"


def test_removed_from_the_tree_is_not_adopted(tmp_path: Path) -> None:
    gone = in_tree(1, "Karel", "Novotný", born("1850"), state=RecordState.REMOVED_IN_SOURCE)
    with opened(tmp_path, *gone, *ours(1, "Karel", "Novotný"), linked(1, vy(1), 1)) as store:
        before = snapshot(tmp_path)
        with pytest.raises(RodokmenError) as err:
            adopt(store, zt(1))
        assert err.value.code == "adopt_removed"
        batch = adopt_source(store, TREE)
        assert [(f.identification, f.reason) for f in batch.failed] == [(zt(1), "zápis ci-500001 už ve stromu není")]
        assert snapshot(tmp_path) == before


def test_removed_parent_is_not_adopted(tmp_path: Path) -> None:
    entities = (
        *in_tree(1, "Karel", "Novotný", parents=(2,)),
        *in_tree(2, "Josef", "Novotný", state=RecordState.REMOVED_IN_SOURCE),
        *ours(1, "Karel", "Novotný"),
        *ours(2, "Josef", "Novotný"),
        linked(1, vy(1), 1),
        linked(2, vy(2), 2),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt(store, zt(1))
        assert (r.relations_new, r.skipped) == (0, (f"rodič {vy(2)} Josef Novotný už ve stromu není",))


def test_marriages_of_namesakes_go_to_their_own_couples(tmp_path: Path) -> None:
    """Karel and Anna married in 1840 without children, another Karel and Anna in 1870 with a child."""
    pairs = [(in_tree(n, "Karel", "Novotný"), in_tree(n + 2, "Anna", "Dvořáková")) for n in (1, 2)]
    entities = (
        *(e for pair in pairs for one in pair for e in one),
        *in_tree(5, "Josef", "Novotný", parents=(2, 4)),
        *family(1, *pairs[0], on(DetailKind.MARRIAGE_DATE, "1840")),
        *family(2, *pairs[1], on(DetailKind.MARRIAGE_DATE, "1870")),
        *(e for n in (1, 2) for e in ours(n, "Karel", "Novotný")),
        *(e for n in (3, 4) for e in ours(n, "Anna", "Dvořáková", sex=Sex.F)),
        *(linked(n, vy(n), n) for n in (1, 2, 3, 4)),
    )
    with opened(tmp_path, *entities) as store:
        for ident in compare_source(store, TREE).proposed:
            set_identification_state(store, ident, IdentificationState.ACCEPTED, None, Agent("claude"), clock.now())
        assert adopt_source(store, TREE).failed == ()
        weddings = {
            c.partners: [e.date.original for e in c.events if e.date is not None]
            for c in all_of(store, EntityKind.COUPLE, Couple)
        }
        assert weddings == {("os-0001", "os-0003"): ["1840"], ("os-0002", "os-0004"): ["1870"]}


def test_a_couple_with_an_unknown_partner_may_be_the_same(tmp_path: Path) -> None:
    alone = Couple(
        id=RelationshipId("vz-000001"),
        partners=(OS1,),
        certainty=Certainty.DOCUMENTED,
        evidence=(evidence_ref("os-0001"),),
        attribution=attr(),
    )
    with opened(tmp_path, *married(alone)) as store:
        r = adopt(store, zt(1))
        assert r.relations_new == 1
        assert r.skipped == (f"pár vz-000001 osoby {OS1} nemá známého partnera: může jít o týž pár, zkontroluj",)
        assert adopt(store, zt(1)) == NOTHING


# --- the whole source ------------------------------------------------------------------------------------------


def test_whole_source_in_one_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both personas of one person say the same: one fact with both as evidence."""
    entities = (
        *child_and_parents(),
        linked(3, vy(3), 3),
        *in_tree(4, "Karel", "Novotný", born("1850"), on(DetailKind.DEATH_DATE, "1900")),
        *in_tree(5, "Karel", "Novotný", born("1850"), on(DetailKind.DEATH_DATE, "1901")),
        linked(4, vy(4), 1),
        linked(5, vy(5), 1),
    )
    with opened(tmp_path, *entities) as store:
        commits: list[int] = []
        real = Store.transaction

        def counted(self: Store) -> AbstractContextManager[Transaction]:
            commits.append(1)
            return real(self)

        monkeypatch.setattr(Store, "transaction", counted)
        r = adopt_source(store, TREE)
        assert len(commits) == 1
        assert (r.identifications, r.relations_new, r.failed) == (5, 2, ())
        (birth,) = facts(store, FactKind.BIRTH)
        assert [e.persona for e in birth.evidence if isinstance(e, EvidenceRef)] == [vy(4), vy(5)]
        assert [f.preferred for f in facts(store, FactKind.DEATH)] == [True, False]
        assert store.integrity() == ()
        before = snapshot(tmp_path)
        again = adopt_source(store, TREE)
        assert (again.facts_new, again.evidence_added, again.relations_new) == (0, 0, 0)
        assert snapshot(tmp_path) == before


def test_one_failure_leaves_the_others_and_no_half_state(tmp_path: Path) -> None:
    """In the tree Karel is a son of Josef, ours has it the other way round: a cycle. His birth stays out as well."""
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1850"), parents=(2,)),
        *in_tree(2, "Josef", "Novotný", born("1820")),
        *in_tree(3, "Anna", "Dvořáková", born("1825")),
        *ours(1, "Karel", "Novotný"),
        *ours(2, "Josef", "Novotný"),
        *ours(3, "Anna", "Dvořáková", sex=Sex.F),
        parent_child("vz-000001", "os-0001", "os-0002", preferred=True),
        *(linked(n, vy(n), n) for n in (1, 2, 3)),
    )
    with opened(tmp_path, *entities) as store:
        r = adopt_source(store, TREE)
        (failure,) = r.failed
        assert failure.identification == zt(1)
        assert "cyklus v rodičích" in failure.reason
        assert facts(store, FactKind.BIRTH) == ()
        assert len(facts(store, FactKind.BIRTH, PersonId("os-0002"))) == 1
        assert len(facts(store, FactKind.BIRTH, PersonId("os-0003"))) == 1
        assert store.integrity() == ()


@pytest.mark.parametrize("failing", ["record_file", "clear_journal"])
def test_failure_after_the_data_are_stored_is_a_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """Of the halves 1+2 and 3+4 the first is split: 2 is stored without its index, 3 says the same."""
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1850"), says(DetailKind.OCCUPATION, "mlynář")),
        *in_tree(2, "Karel", "Novotný", born("1850"), says(DetailKind.OCCUPATION, "mlynář")),
        *in_tree(3, "Josef", "Novotný", state=RecordState.REMOVED_IN_SOURCE),  # cannot be adopted
        *in_tree(4, "Josef", "Novotný"),
        *ours(1, "Karel", "Novotný", "1850"),
        *ours(3, "Josef", "Novotný"),
        linked(1, vy(3), 3),
        linked(2, vy(1), 1),
        linked(3, vy(2), 1),
        linked(4, vy(4), 3),
    )
    real = getattr(store_module, failing)
    broken: list[int] = []

    def once(*args: object) -> object:
        if not broken:
            broken.append(1)
            raise OSError("disk")
        return real(*args)

    with opened(tmp_path, *entities) as store:
        monkeypatch.setattr(store_module, failing, once)
        r = adopt_source(store, TREE)
        assert r.note is not None
        assert "disk" in r.note
        assert [f.identification for f in r.failed] == [zt(1)]
        assert (r.identifications, r.facts_new, r.evidence_added) == (3, 1, 6)  # three names, two births, an occupation
        (occupation,) = facts(store, FactKind.OCCUPATION)  # no rule of integrity would mind two
        assert [e.persona for e in occupation.evidence if isinstance(e, EvidenceRef)] == [vy(1), vy(2)]
        assert store.integrity() == ()


# --- somebody else writes meanwhile ----------------------------------------------------------------------------


type _Between = Callable[[Store], object]


def between(monkeypatch: pytest.MonkeyPatch, change: _Between, *, times: int = 1) -> list[int]:
    """Another process makes `change` after the plan and before the write, at the first `times` writes."""
    done: list[int] = []

    def late(store: Store, *args: Any, **kwargs: Any) -> FindingResult:
        if len(done) < times:
            done.append(1)
            with open_store(load_project(store.root)) as other:
                change(other)
        return apply_finding(store, *args, **kwargs)

    monkeypatch.setattr(adopt_module, "apply_finding", late)
    return done


def put(store: Store, *entities: Entity) -> None:
    with store.transaction() as tx:
        for e in entities:
            tx.put(e)


def test_a_marriage_added_meanwhile_survives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    known = couple("vz-000001", "os-0001", "os-0002")
    ours_says = CoupleEvent(
        kind=CoupleEventKind.MARRIAGE,
        date=parse_cs("1874"),
        certainty=Certainty.DOCUMENTED,
        preferred=True,
        evidence=(evidence_ref("os-0001"),),
    )
    with opened(tmp_path, *married(known)) as store:
        between(monkeypatch, lambda other: put(other, evolve(known, events=(ours_says,))))
        assert adopt(store, zt(1)).facts_new == 1
        (pair,) = all_of(store, EntityKind.COUPLE, Couple)
        assert pair.events[0] == ours_says
        assert [e.preferred for e in pair.events] == [True, False]


def test_a_fact_added_meanwhile_is_not_doubled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1850"), says(DetailKind.OCCUPATION, "mlynář")),
        *ours(1, "Karel", "Novotný", "1850"),
        linked(1, vy(1), 1),
    )
    same = fact(FactKind.OCCUPATION, "tv-000099", OS1, value=AttributeValue(text="mlynář"))
    with opened(tmp_path, *entities) as store:
        between(monkeypatch, lambda other: put(other, same))
        r = adopt(store, zt(1))
        assert (r.facts_new, r.evidence_added) == (0, 3)
        assert [f.id for f in facts(store, FactKind.OCCUPATION)] == ["tv-000099"]


def test_one_plan_is_written_only_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entities = (
        *in_tree(1, "Karel", "Novotný", born("1850"), says(DetailKind.OCCUPATION, "mlynář")),
        *ours(1, "Karel", "Novotný", "1850"),
        linked(1, vy(1), 1),
    )

    def twice(*args: Any, **kwargs: Any) -> FindingResult:
        apply_finding(*args, **kwargs)
        return apply_finding(*args, **kwargs)

    with opened(tmp_path, *entities) as store:
        monkeypatch.setattr(adopt_module, "apply_finding", twice)
        adopt(store, zt(1))
        assert len(facts(store, FactKind.OCCUPATION)) == 1


@pytest.mark.parametrize("whole", [True, False])
def test_endless_changes_are_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, whole: bool) -> None:
    entities = (*in_tree(1, "Karel", "Novotný", born("1850")), *ours(1, "Karel", "Novotný"), linked(1, vy(1), 1))
    with opened(tmp_path, *entities) as store:
        numbers = iter(range(50, 99))
        done = between(monkeypatch, lambda other: put(other, person(f"os-{next(numbers):04d}", Sex.M)), times=40)
        with pytest.raises(RodokmenError) as err:
            adopt_source(store, TREE) if whole else adopt(store, zt(1))
        assert err.value.code == "changed_meanwhile"
        assert 2 < len(done) < 10
        assert facts(store, FactKind.BIRTH) == ()


# --- the command ----------------------------------------------------------------------------------------------


def test_cli_adopt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    make_project(tmp_path, *REGISTER, *tree_source(), *child_and_parents())
    monkeypatch.chdir(tmp_path)

    def run(*argv: str) -> tuple[int, str]:
        with pytest.raises(SystemExit) as done:
            main(list(argv))
        return int(str(done.value.code)), capsys.readouterr().out

    code, out = run("adopt", zt(1))
    one = json.loads(out)
    assert (code, one["evidence_added"], one["relations_new"]) == (0, 1, 1)
    code, out = run("adopt", "--source", TREE, "--all")
    batch = json.loads(out)
    assert (code, batch["identifications"], batch["evidence_added"], batch["failed"]["items"]) == (0, 2, 1, [])
    assert batch["skipped"]["items"] == [f"{zt(1)}: rodič {vy(3)} Anna Dvořáková nemá přijaté ztotožnění"]
    code, out = run("--text", "adopt", "--source", TREE, "--all")
    assert "Nových faktů: 0" in out
    for usage in ((), ("--all",), ("--source", TREE), (zt(1), "--all"), (zt(1), "--source", TREE)):
        code, out = run("adopt", *usage)
        assert (code, json.loads(out)["error"]) == (2, "usage")
