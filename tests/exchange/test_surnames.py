"""Planning of surnames for the import, on invented names."""

from pathlib import Path

import pytest

from rodokmen.exchange.surnames import NewSurname, SurnamePlan, plan_surnames
from rodokmen.model.ids import SurnameId
from rodokmen.project import init_project, load_project
from rodokmen.storage.store import Store
from tests.factories import persona, record, source, surname, write_entity


def plan(root: Path, *texts: str) -> SurnamePlan:
    init_project(root, "Test")
    write_entity(root, surname("pj-0002", "Kolář", ("kolar",)))
    write_entity(root, surname("pj-0010", "Dvojí", ("dvoji",)))
    write_entity(root, surname("pj-0009", "Dvojí", ("dvoji",)))
    store = Store.open(load_project(root))
    try:
        return plan_surnames(store, texts)
    finally:
        store.close()


def test_known_surname_found_by_stem(tmp_path: Path) -> None:
    p = plan(tmp_path, "Kolářová", "KOLÁŘ")
    assert p.ref_of == {"Kolářová": SurnameId("pj-0002"), "KOLÁŘ": SurnameId("pj-0002")}
    assert p.new == ()


def test_both_genders_share_one_new_surname(tmp_path: Path) -> None:
    p = plan(tmp_path, "Testovská", "Nováková", "Testovský", "Kolář", "Testovská")
    assert p.ref_of == {
        "Testovská": "@pj_1",
        "Nováková": "@pj_2",
        "Testovský": "@pj_1",
        "Kolář": SurnameId("pj-0002"),
    }
    assert p.new == (
        NewSurname(key="@pj_1", name="Testovský", stems=("testovsk",)),  # masculine, although less frequent
        NewSurname(key="@pj_2", name="Nováková", stems=("novak",)),  # no masculine form was written
    )


@pytest.mark.parametrize(
    ("texts", "name"),
    [(("Němec", "NĚMEC", "NĚMEC"), "NĚMEC"), (("Němec", "NĚMEC"), "Němec")],
)
def test_most_frequent_form_first_on_a_tie(tmp_path: Path, texts: tuple[str, ...], name: str) -> None:
    assert [n.name for n in plan(tmp_path, *texts).new] == [name]


def test_stem_in_two_surnames_takes_the_lowest_id(tmp_path: Path) -> None:
    assert plan(tmp_path, "Dvojí").ref_of == {"Dvojí": SurnameId("pj-0009")}


def test_text_without_a_letter_is_no_surname(tmp_path: Path) -> None:
    assert plan(tmp_path, "", " ", "?", "…") == SurnamePlan(ref_of={}, new=())


def test_other_scripts_have_their_own_entries(tmp_path: Path) -> None:
    p = plan(tmp_path, "Иванов", "ИВАНОВ", "Петров")
    assert p.ref_of == {"Иванов": "@pj_1", "ИВАНОВ": "@pj_1", "Петров": "@pj_2"}
    assert [(n.name, n.stems) for n in p.new] == [("Иванов", ("иванов",)), ("Петров", ("петров",))]


def test_surname_in_another_script_passes_integrity(tmp_path: Path) -> None:
    init_project(tmp_path, "Test")
    write_entity(tmp_path, source("zd-0001"))
    write_entity(tmp_path, record("ci-000001", "zd-0001"))
    write_entity(tmp_path, surname("pj-0001", "Иванов", ("иванов",)))
    write_entity(tmp_path, persona("vy-000001", "ci-000001", "Иванов", "pj-0001"))
    store = Store.open(load_project(tmp_path))
    try:
        assert store.integrity() == ()
        assert plan_surnames(store, ["Иванов"]).ref_of == {"Иванов": SurnameId("pj-0001")}
    finally:
        store.close()
