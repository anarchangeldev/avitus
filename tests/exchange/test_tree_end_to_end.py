"""An invented .ged through the real import, `compare`, acceptance and `adopt`: what one writes the other reads."""

import re
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

import pytest

from rodokmen import clock
from rodokmen.exchange.adopt import AdoptSourceResult, adopt_source
from rodokmen.exchange.compare import compare_source
from rodokmen.exchange.export.diff import classify_diff
from rodokmen.model.conclusions import AttributeValue, Couple, EventFact, EventValue, ParentChild, Person
from rodokmen.model.enums import Certainty, FactKind, IdentificationState, ParentKind, PersonaRole, Sex
from rodokmen.model.ids import Agent, PersonId, SourceId
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.project import Project
from rodokmen.queries.facts import AnyFact, candidate_facts
from rodokmen.rules.privacy import LivingLimits, is_private_in
from rodokmen.storage.store import Store
from rodokmen.write.conclusions import identify, set_identification_state
from tests.exchange.tree_and_ours import REGISTER, ours
from tests.exchange.tree_import import NOW, all_personas, import_text, snapshot
from tests.factories import couple
from tests.project import make_project, open_store

CLAUDE = Agent("claude")


def individual(n: int, name: str, sex: str, *lines: str, uid: str | None = None) -> str:
    head = (f"0 @I{n}@ INDI", f"1 NAME {name}", f"1 SEX {sex}", f"1 _UID {uid or f'OSOBA-{n}'}")
    return "\n".join((*head, *lines))


def lived(born: int, died: int) -> tuple[str, ...]:
    return ("1 BIRT", f"2 DATE {born}", "1 DEAT", f"2 DATE {died}")


def family(n: int, he: int, she: int, married: int, *children: int) -> str:
    head = (f"0 @F{n}@ FAM", f"1 _UID RODINA-{n}", f"1 HUSB @I{he}@", f"1 WIFE @I{she}@", "1 MARR", f"2 DATE {married}")
    return "\n".join((*head, "2 PLAC Testov", *(f"1 CHIL @I{c}@" for c in children)))


def ged(*records: str) -> str:
    return "\n".join(("0 HEAD", "1 GEDC", "2 VERS 5.5.1", "1 CHAR UTF-8", *records, "0 TRLR", ""))


def project_with(tmp_path: Path, *people: Iterable[Entity]) -> Project:
    return make_project(tmp_path / "p", *REGISTER, *(e for one in people for e in one))


def accept_proposals(store: Store, source: SourceId) -> int:
    """Compare and accept until nothing more is proposed; returns how many there were."""
    count = 0
    while found := compare_source(store, source).proposed:
        for id in found:
            set_identification_state(store, id, IdentificationState.ACCEPTED, None, CLAUDE, clock.now())
        count += len(found)
    return count


def adopted(project: Project, source: SourceId) -> AdoptSourceResult:
    with open_store(project) as store:
        accept_proposals(store, source)
        result = adopt_source(store, source)
        assert result.failed == ()
        assert store.integrity() == ()
        return result


def weddings(project: Project) -> dict[tuple[PersonId, ...], list[tuple[str | None, str | None]]]:
    """Date and place of the marriages of every couple."""
    with open_store(project) as store:
        couples = [c for c in store.iter(EntityKind.COUPLE) if isinstance(c, Couple)]
    return {
        c.partners: [(e.date.original if e.date else None, e.place.original if e.place else None) for e in c.events]
        for c in couples
    }


def parents(store: Store, child: str) -> dict[str, ParentKind]:
    links = (e for e in store.iter(EntityKind.PARENT_CHILD) if isinstance(e, ParentChild))
    return {str(k.parent): k.kind for k in links if k.child == child}


# --- namesakes -------------------------------------------------------------------------------------------------


def two_couples(*, swapped: bool = False) -> str:
    """Karel and Anna married in 1840 without children, another Karel and Anna in 1870 with Josef. `swapped`: the
    program that exported the file gave the namesakes each other's number, and the rest new ones."""
    he, he2, she, she2, son = (2, 1, 14, 13, 15) if swapped else (1, 2, 3, 4, 5)
    records = (
        individual(he, "Karel /Novotný/", "M", *lived(1815, 1880), uid="KAREL-1"),
        individual(he2, "Karel /Novotný/", "M", *lived(1845, 1910), uid="KAREL-2"),
        individual(she, "Anna /Dvořáková/", "F", *lived(1820, 1890), uid="ANNA-1"),
        individual(she2, "Anna /Dvořáková/", "F", *lived(1848, 1915), uid="ANNA-2"),
        individual(son, "Josef /Novotný/", "M", *lived(1872, 1930), uid="JOSEF"),
        family(1, he, she, 1840),
        family(2, he2, she2, 1870, son),
    )
    return ged(*(reversed(records) if swapped else records))


def our_two_couples(tmp_path: Path) -> Project:
    return project_with(
        tmp_path,
        ours(1, "Karel", "Novotný", "1815"),
        ours(2, "Karel", "Novotný", "1845"),
        ours(3, "Anna", "Dvořáková", "1820", sex=Sex.F),
        ours(4, "Anna", "Dvořáková", "1848", sex=Sex.F),
        ours(5, "Josef", "Novotný", "1872"),
    )


THEIR_WEDDINGS = {("os-0001", "os-0003"): [("1840", "Testov")], ("os-0002", "os-0004"): [("1870", "Testov")]}


def test_two_couples_of_namesakes(tmp_path: Path) -> None:
    project = our_two_couples(tmp_path)
    source = import_text(project, two_couples()).source
    with open_store(project) as store:
        assert accept_proposals(store, source) == 5 + 4
    r = adopted(project, source)
    assert (r.identifications, r.relations_new, r.skipped) == (9, 2 + 2, ())
    assert weddings(project) == THEIR_WEDDINGS
    with open_store(project) as store:
        assert parents(store, "os-0005") == {"os-0002": ParentKind.BIOLOGICAL, "os-0004": ParentKind.BIOLOGICAL}


def test_two_namesake_husbands_of_one_wife(tmp_path: Path) -> None:
    project = project_with(
        tmp_path,
        ours(1, "Karel", "Novotný", "1815"),
        ours(2, "Karel", "Novotný", "1845"),
        ours(3, "Anna", "Dvořáková", "1838", sex=Sex.F),
    )
    text = ged(
        individual(1, "Karel /Novotný/", "M", *lived(1815, 1865)),
        individual(2, "Karel /Novotný/", "M", *lived(1845, 1910)),
        individual(3, "Anna /Dvořáková/", "F", *lived(1838, 1900)),
        individual(4, "Josef /Novotný/", "M", *lived(1872, 1930)),
        family(1, 1, 3, 1860),
        family(2, 2, 3, 1870, 4),
    )
    adopted(project, import_text(project, text).source)
    assert weddings(project) == {
        ("os-0001", "os-0003"): [("1860", "Testov")],
        ("os-0002", "os-0003"): [("1870", "Testov")],
    }


# --- the same tree again ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("swapped", [False, True])
def test_importing_again_changes_nothing(tmp_path: Path, swapped: bool) -> None:
    project = our_two_couples(tmp_path)
    source = import_text(project, two_couples()).source
    adopted(project, source)
    again = import_text(project, two_couples(swapped=swapped), source=source)
    assert (again.counts.records_new, again.counts.records_removed) == (0, 0)
    before = snapshot(project)
    with open_store(project) as store:
        result = compare_source(store, source)
        assert (result.proposed, result.ambiguous, result.clashes, result.unmatched) == ((), (), (), 0)
    r = adopted(project, source)
    assert (r.facts_new, r.evidence_added, r.relations_new) == (0, 0, 0)
    assert snapshot(project) == before
    assert weddings(project) == THEIR_WEDDINGS


def test_what_was_not_adopted_before_the_renumbering_is_right_after_it(tmp_path: Path) -> None:
    """The people were accepted under their old numbers, the families are only compared under the new ones."""
    project = our_two_couples(tmp_path)
    source = import_text(project, two_couples()).source
    with open_store(project) as store:
        for id in compare_source(store, source).proposed:
            set_identification_state(store, id, IdentificationState.ACCEPTED, None, CLAUDE, clock.now())
    import_text(project, two_couples(swapped=True), source=source)
    adopted(project, source)
    assert weddings(project) == THEIR_WEDDINGS


# --- one person ------------------------------------------------------------------------------------------------


def identified(project: Project, **people: str) -> None:
    """Accept `I1="os-0001"`, …"""
    accepted, sure = IdentificationState.ACCEPTED, Certainty.PROBABLE
    with open_store(project) as store:
        personas = all_personas(store)
        for number, person in people.items():
            persona = personas[f"@{number}@", PersonaRole.PRINCIPAL].id
            identify(store, persona, PersonId(person), accepted, sure, "zkouška", CLAUDE, clock.now())


def said(facts: Iterable[AnyFact]) -> list[tuple[str | None, ...]]:
    """Date or text, place, age and cause of the facts."""
    out: list[tuple[str | None, ...]] = []
    for f in facts:
        v = f.value
        assert isinstance(v, EventValue | AttributeValue)
        date, place = v.date.original if v.date else None, v.place.original if v.place else None
        if isinstance(v, EventValue):
            out.append((date, place, v.age.original if v.age else None, v.cause))
        else:
            out.append((v.text, date, place))
    return out


def test_living_person_brings_the_name_and_relations_only(tmp_path: Path) -> None:
    project = project_with(
        tmp_path,
        ours(1, "Karel", "Novotný"),
        ours(2, "Anna", "Dvořáková", sex=Sex.F),
        ours(3, "Petr", "Dvořák"),
        ours(4, "Eva", "Veselá", sex=Sex.F),
    )
    text = ged(
        individual(1, "Karel /Novotný/", "M", *lived(1930, 1999)),
        individual(2, "Anna /Dvořáková/", "F", *lived(1935, 2001)),
        individual(
            3,
            "Petr /Novotný/",
            "M",
            *("1 BIRT", "2 DATE 5 MAY 1965", "2 PLAC Testov", "1 OCCU mlynar", "1 RESI", "2 PLAC Testov"),
            *("1 NOTE tajemstvi", "1 FAMC @F1@", "2 PEDI adopted"),
        ),
        individual(4, "Eva /Veselá/", "F", "1 BIRT", "2 DATE 1970"),
        family(1, 1, 2, 1960, 3),
        family(2, 3, 4, 1990),
    )
    source = import_text(project, text).source
    identified(project, I1="os-0001", I2="os-0002", I3="os-0003", I4="os-0004")
    adopted(project, source)
    with open_store(project) as store:
        found = {k: candidate_facts(store, PersonId("os-0003"), k) for k in FactKind}
        assert {k for k, facts in found.items() if facts} == {FactKind.NAME}
        assert len(found[FactKind.NAME]) == 2  # ours and the one of the tree
        assert parents(store, "os-0003") == {"os-0001": ParentKind.UNKNOWN, "os-0002": ParentKind.UNKNOWN}
    assert weddings(project) == {("os-0001", "os-0002"): [("1960", "Testov")], ("os-0003", "os-0004"): []}
    data = "".join(f.read_text(encoding="utf-8") for f in (project.root / "data").rglob("*.json"))
    data = re.sub(r"T\d\d:\d\d:\d\d\.\d+", "", data)  # the time of writing may hold any digits
    assert "1990" not in data and "tajemstvi" not in data and "mlynar" not in data


def test_every_event_finds_its_own_date_and_place(tmp_path: Path) -> None:
    project = project_with(tmp_path, ours(1, "Karel", "Novotný"))
    events = (
        *("1 BIRT", "2 DATE 1 MAR 1850", "2 PLAC Horni Testov"),
        *("1 CHR", "2 DATE 2 MAR 1850", "2 PLAC Dolni Testov"),
        *("1 DEAT", "2 DATE 1900", "2 PLAC Testov", "2 AGE 50y", "2 CAUS stari"),
        *("1 BURI", "2 PLAC Zatestov"),
        *("1 OCCU @mlynar", "1 RELI katolicke", "1 RESI", "2 PLAC Podtestov"),
    )
    source = import_text(project, ged(individual(1, "Karel /Novotný/", "M", *events))).source
    identified(project, I1="os-0001")
    with open_store(project) as store:
        r = adopt_source(store, source)
        kinds = (FactKind.BIRTH, FactKind.BAPTISM, FactKind.DEATH, FactKind.BURIAL)
        found = {k.value: said(candidate_facts(store, PersonId("os-0001"), k)) for k in kinds}
        texts = {
            k.value: said(candidate_facts(store, PersonId("os-0001"), k))
            for k in (FactKind.OCCUPATION, FactKind.RELIGION, FactKind.RESIDENCE)
        }
    ((death_date, death_place, age, cause),) = found.pop("death")
    assert (death_date, death_place, cause) == ("1900", "Testov", "stari")
    assert age is not None and "50" in age
    ((_, born_at, *_),), ((_, christened_at, *_),) = found["birth"], found["baptism"]
    assert (born_at, christened_at, found["burial"][0][1]) == ("Horni Testov", "Dolni Testov", "Zatestov")
    assert texts == {
        "occupation": [("mlynar", None, None)],
        "religion": [("katolicke", None, None)],
        "residence": [(None, None, "Podtestov")],
    }
    assert r.skipped == ()


# --- the diff export after the adoption ------------------------------------------------------------------------


def test_adoption_is_no_news_for_the_tree(tmp_path: Path) -> None:
    """The adopted facts and weddings of ours get the tree as evidence, which the tree does not want back."""
    project = our_two_couples(tmp_path)
    with open_store(project) as store, store.transaction() as tx:
        tx.put(couple("vz-000099", "os-0001", "os-0003"))
    source = import_text(project, two_couples()).source
    import_text(project, two_couples(), source=source, now=NOW + timedelta(days=1), sha256="1" * 64)
    r = adopted(project, source)
    assert r.evidence_added
    with open_store(project) as store:
        d = classify_diff(store, source, {PersonId(f"os-{n:04}") for n in range(1, 6)})
    assert len(d.in_tree) == 5 and d.changed == ()


@pytest.mark.parametrize("event", ["1 DEAT Y", "1 DEAT\n2 PLAC Testov", "1 BURI\n2 PLAC Testov"])
def test_undated_death_survives_the_import(tmp_path: Path, event: str) -> None:
    project = project_with(tmp_path, ours(1, "Karel", "Novotný"))
    text = ged(individual(1, "Karel /Novotný/", "M", "1 BIRT", "2 DATE 1980", "1 OCCU mlynar", event))
    source = import_text(project, text).source
    identified(project, I1="os-0001")
    adopted(project, source)
    with open_store(project) as store:
        who = PersonId("os-0001")
        (death,) = (f for k in (FactKind.DEATH, FactKind.BURIAL) for f in candidate_facts(store, who, k))
        assert isinstance(death, EventFact) and death.value.date is None
        assert candidate_facts(store, who, FactKind.OCCUPATION)
        assert not is_private_in(store, store.get_as(Person, who), LivingLimits(1915, date(2026, 12, 20)))


@pytest.mark.parametrize("event", ["1 DEAT N", "1 DEAT"])
def test_denied_or_bare_death_is_no_death(tmp_path: Path, event: str) -> None:
    project = project_with(tmp_path, ours(1, "Karel", "Novotný"))
    text = ged(individual(1, "Karel /Novotný/", "M", "1 BIRT", "2 DATE 1980", "1 OCCU mlynar", event))
    source = import_text(project, text).source
    identified(project, I1="os-0001")
    adopted(project, source)
    with open_store(project) as store:
        assert not any(candidate_facts(store, PersonId("os-0001"), k) for k in (FactKind.DEATH, FactKind.OCCUPATION))
