"""Reminders on invented data: godparents and witnesses left in the transcript, books the map cannot place."""

from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import PersonaRole, RecordKind, SourceKind
from rodokmen.model.family import Article
from rodokmen.model.ids import ArticleId, PlaceId, SourceId
from rodokmen.model.sources import Record
from rodokmen.model.values import Period, Transcript
from rodokmen.rules.warnings import check_warnings
from rodokmen.rules.warnings.forgotten import reminders
from tests.factories import attr, persona, record, source
from tests.project import make_project, open_store


def told(original: str, kind: RecordKind = RecordKind.BIRTH) -> Record:
    return evolve(record("ci-000001", "zd-0001", kind), transcript=Transcript(original=original))


def fired(root: Path, rule: str, *entities: object) -> list[tuple[str, ...]]:
    project = make_project(root, *entities)  # type: ignore[arg-type]
    with open_store(project) as store:
        return [w.ids for w in check_warnings(store, project, rule)]


@pytest.mark.parametrize("text", ["Kmotr Jan Novák", "Svědci: Petr", "Levans: Eduard", "Testis Anna", "Zeugen: Karl"])
def test_sponsors_only_in_the_transcript(tmp_path: Path, text: str) -> None:
    assert fired(tmp_path, "record_no_sponsors", source("zd-0001"), told(text)) == [("ci-000001",)]


def test_no_reminder_when_there_is_nothing_to_write(tmp_path: Path) -> None:
    assert fired(tmp_path, "record_no_sponsors", source("zd-0001"), told("Otec Jan, matka Marie")) == []


def test_a_death_needs_no_witnesses(tmp_path: Path) -> None:
    assert fired(tmp_path, "record_no_sponsors", source("zd-0001"), told("svědek", RecordKind.DEATH)) == []


@pytest.mark.parametrize("role", [PersonaRole.GODPARENT, PersonaRole.WITNESS])
def test_a_written_sponsor_is_enough(tmp_path: Path, role: PersonaRole) -> None:
    sponsor = evolve(persona("vy-000001", "ci-000001"), role=role)
    assert fired(tmp_path, "record_no_sponsors", source("zd-0001"), told("Kmotr Jan"), sponsor) == []


def test_only_a_register_has_to_say_what_it_covers(tmp_path: Path) -> None:
    book = evolve(source("zd-0002"), kind=SourceKind.BOOK)
    assert fired(tmp_path, "source_incomplete", source("zd-0001"), book) == [("zd-0001",)]


def test_a_public_story_needs_its_sources(tmp_path: Path) -> None:
    def story(n: int, **changes: object) -> Article:
        plain = Article(id=ArticleId(f"za-{n:04}"), title="Mlýn", text="Text.", order=n, attribution=attr())
        return evolve(plain, **changes)

    told_by = (SourceId("zd-0001"),)
    entities = (source("zd-0001"), story(1), story(2, public=True), story(3, public=True, sources=told_by))
    assert fired(tmp_path, "article_no_sources", *entities) == [("za-0002",)]


def test_reminders_after_writing(tmp_path: Path) -> None:
    with open_store(make_project(tmp_path, source("zd-0001"), told("Kmotr Jan"))) as store:
        found = reminders(store, [told("Kmotr Jan"), source("zd-0001")], search_ended=True, lead_written=False)
        assert [m.split(":")[0] for m in found[:2]] == ["ci-000001", "zd-0001"] and "stopy" in found[2]
        assert "místo" in found[1] and "období" in found[1] and "obsah" in found[1]
        assert reminders(store, [told("Otec Jan")], search_ended=True, lead_written=True) == ()


def test_a_whole_book_is_quiet(tmp_path: Path) -> None:
    when = parse_cs("1800")
    whole = evolve(source("zd-0001"), covers=Period(start=when, end=when), contains=(RecordKind.BIRTH,))
    with open_store(make_project(tmp_path, source("zd-0001"))) as store:
        found = reminders(store, [evolve(whole, places=(PlaceId("mi-0001"),))], search_ended=False, lead_written=False)
    assert found == ()
