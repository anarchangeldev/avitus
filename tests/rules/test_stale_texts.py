"""Texts of the website a finding may have made out of date, on invented data."""

from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.enums import Restriction
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import ArticleId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.rules.warnings.stale_texts import texts_to_recheck
from tests.factories import attr, birth, evidence_chain, name_fact, note, parent_child, person, source, surname
from tests.project import make_project, open_store


def story(text: str, *, public: bool = True) -> Article:
    return Article(id=ArticleId("za-0001"), title="Příběh", text=text, order=1, public=public, attribution=attr())


def about(*ids: str) -> Note:
    return evolve(note("po-0001", "Rod z Dolan."), public=True, about=ids)


def found(root: Path, written: list[Entity], *entities: Entity) -> tuple[str, ...]:
    with open_store(make_project(root, *entities)) as store:
        return texts_to_recheck(store, written)


def test_a_story_that_names_the_person(tmp_path: Path) -> None:
    [message] = found(
        tmp_path, [birth("tv-000001", "os-0001")], person("os-0001"), story("Mlynář {os-0001|Jan} z Dolan.")
    )
    assert "za-0001" in message and "intro" not in message


def test_the_text_of_the_family_of_a_child(tmp_path: Path) -> None:
    plain = name_fact("tv-000002", "os-0002")
    name = evolve(plain.value.name, surname_id=SurnameId("pj-0001"))
    named = evolve(plain, value=evolve(plain.value, name=name))
    link = parent_child("vz-000001", "os-0001", "os-0002")
    people = person("os-0001"), person("os-0002")
    [message] = found(
        tmp_path,
        [people[0], link],
        *people,
        *evidence_chain("os-0002"),
        surname("pj-0001", "Testovský", ("testovsk",)),
        named,
        about("pj-0001"),
    )
    assert "intro, po-0001" in message


@pytest.mark.parametrize(
    "text",
    [
        story("Mlynář {os-0001}.", public=False),
        story("Někdo jiný {os-0011}."),
        evolve(about("os-0001"), restriction=Restriction.CONFIDENTIAL),
    ],
)
def test_other_texts_are_left_alone(tmp_path: Path, text: Entity) -> None:
    assert found(tmp_path, [birth("tv-000001", "os-0001")], person("os-0001"), person("os-0011"), text) == ()


def test_a_text_written_with_the_finding_is_fresh(tmp_path: Path) -> None:
    text = story("Mlynář {os-0001}.")
    assert found(tmp_path, [birth("tv-000001", "os-0001"), text], person("os-0001"), text) == ()


def test_a_book_alone_changes_no_text(tmp_path: Path) -> None:
    assert found(tmp_path, [source("zd-0001")], person("os-0001"), story("{os-0001}")) == ()
