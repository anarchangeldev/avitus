"""Somebody stops being living: what only that protected stops the release until it is decided, item by item."""

from datetime import date
from pathlib import Path

import pytest

from rodokmen.commands.web_run import run_web_allow, run_web_data
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeValue, EventValue, Person
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import FactKind, LifeStatus, PrivacyOverride, Restriction
from rodokmen.model.family import Note
from rodokmen.model.ids import NoteId, PersonId, RecordId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import Ledger
from rodokmen.model.refs import EvidenceRef
from rodokmen.project import Project
from rodokmen.site.build import Builds, build_both
from rodokmen.site.gate_people import people_of
from rodokmen.site.news import advance
from rodokmen.site.no_longer_living import after_release
from rodokmen.storage.lists import read_ledger, write_ledger
from tests.factories import fact
from tests.site.project import TODAY, sampled, site_project

WHO, DEAD = "os-0020", "os-0004"
RELEASE = "20261222T181800Z"
PROOF = (EvidenceRef(record=RecordId("ci-000004")),)
STOPS, READ = "no_longer_living", "no_longer_living_old"


def event(id: str, kind: FactKind, day: str, **changes: object) -> Entity:
    value = EventValue(date=parse_cs(day))
    return evolve(fact(kind, id, WHO, value=value, evidence=PROOF), **changes)


def note(id: str, *about: str, **changes: object) -> Note:
    return evolve(sampled(Note, NoteId("po-0001"), text="Ráda zpívala.", about=about), id=NoteId(id), **changes)


JOB = fact(FactKind.OCCUPATION, "tv-000902", WHO, value=AttributeValue(text="včelařka"), evidence=PROOF)
BIRTH = event("tv-000120", FactKind.BIRTH, "6. 10. 1983")
DEATH = event("tv-000903", FactKind.DEATH, "1. 12. 2026")
PERSON = sampled(Person, WHO, life=LifeStatus.UNKNOWN)  # the dates decide
DETAILS: tuple[Entity, ...] = (PERSON, BIRTH, JOB, note("po-0901", WHO), note("po-0902", WHO, DEAD))
ITEMS = {"tv-000120", "tv-000902", "tv-000903", "po-0901"}


def released(folder: Path, *changed: Entity, living: bool = True) -> Project:
    """The state after some deaths; the book remembers that WHO was living in the last release."""
    project = site_project(folder / "p", *DETAILS, *changed)
    before = {*people_of(project, TODAY).private, *([PersonId(WHO)] if living else [])}
    write_ledger(project.root, Ledger(baseline=date(2026, 12, 1), living=tuple(sorted(before))))
    return project


def built(project: Project) -> Builds:
    return build_both(project, RELEASE, TODAY)


def said(builds: Builds, rule: str = STOPS) -> set[str]:
    return {p.entity for p in (*builds.problems, *builds.review) if p.rule == rule and p.field == WHO}


def named(items: set[str]) -> set[str]:
    """Without the name and the wedding, which the sample has."""
    return {i for i in items if i in ITEMS or i.startswith("po-")}


def test_death_stops_the_release_and_says_everything_it_would_show(tmp_path: Path) -> None:
    builds = built(released(tmp_path, DEATH))
    assert named(said(builds)) == ITEMS  # po-0902 is on the card of the dead one already
    messages = " ".join(p.message for p in builds.problems if p.rule == STOPS)
    assert "včelařka" in messages and "6. 10. 1983" in messages and "Ráda zpívala" in messages


def test_nothing_is_said_while_they_live_or_when_nobody_knows_they_did(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert said(built(released(tmp_path / "a"))) == set()
    assert said(built(released(tmp_path / "b", DEATH, living=False))) == set()


@pytest.mark.parametrize("restriction", [Restriction.CONFIDENTIAL, Restriction.PRIVACY])
def test_restricted_item_is_decided(tmp_path: Path, restriction: Restriction) -> None:
    hidden = (evolve(JOB, restriction=restriction), note("po-0901", WHO, restriction=restriction))
    assert named(said(built(released(tmp_path, DEATH, *hidden)))) == ITEMS - {"tv-000902", "po-0901"}


def test_whole_person_may_stay_hidden(tmp_path: Path) -> None:
    hidden = evolve(PERSON, privacy=PrivacyOverride.HIDE)
    assert said(built(released(tmp_path, DEATH, hidden))) == set()


def test_allowed_items_let_the_release_out_and_a_new_one_stops_it_again(tmp_path: Path) -> None:
    project = released(tmp_path, DEATH)
    items = said(built(project))
    run_web_allow(project.root, ["tv-000902"])
    assert said(built(project)) == items - {"tv-000902"}
    run_web_allow(project.root, sorted(items - {"tv-000902"}))
    assert said(built(project)) == set()
    assert {p.rule for p in run_web_data(project.root).items.items} == set()


def test_only_what_waits_can_be_allowed(tmp_path: Path) -> None:
    project = released(tmp_path, DEATH)
    before = read_ledger(project.root)
    with pytest.raises(RodokmenError, match="po-0902"):
        run_web_allow(project.root, ["tv-000902", "po-0902"])
    assert read_ledger(project.root) == before


def test_who_was_born_long_ago_is_only_to_be_read(tmp_path: Path) -> None:
    """Of an ancestor nobody knew anything about somebody found the baptism."""
    old = event("tv-000120", FactKind.BIRTH, "6. 10. 1855")
    builds = built(released(tmp_path, old))
    assert said(builds) == set()
    assert [p.rule for p in builds.review if p.field == WHO or p.entity == WHO] == [READ]
    assert builds.problems == ()


def test_release_remembers_the_living_and_forgets_what_was_allowed(tmp_path: Path) -> None:
    project = released(tmp_path, DEATH)
    run_web_allow(project.root, ["tv-000902"])
    living = people_of(project, TODAY).private
    ledger = after_release(advance(read_ledger(project.root), ["os-0001"], TODAY), living)
    assert set(ledger.living or ()) == living and ledger.allowed == () and ledger.baseline == date(2026, 12, 1)
    write_ledger(project.root, ledger)
    assert read_ledger(project.root) == ledger
    assert said(built(project)) == set()


def test_book_without_the_living_is_as_before(tmp_path: Path) -> None:
    project = released(tmp_path, DEATH)
    write_ledger(project.root, Ledger(baseline=date(2026, 12, 1)))
    assert "living" not in (project.root / "data/site_releases.json").read_text(encoding="utf-8")
    assert said(built(project)) == set()
