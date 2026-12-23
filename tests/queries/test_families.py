import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.errors import RodokmenError
from rodokmen.queries.families import Families, propose, read_children


def proposed(*rows: dict[str, str]) -> Families:
    return propose(read_children(json.dumps(rows).encode()))


def child(date: str, given: str, father: str = "", mother: str = "", house: str = "") -> dict[str, str]:
    row = {"date": date, "given": given, "father": father, "mother": mother, "house": house}
    return {key: value for key, value in row.items() if value}


def members(families: Families) -> list[list[str]]:
    return [[c.given for c in f.children] for f in families.families]


def test_parents_in_any_language_make_a_family() -> None:
    families = proposed(
        child("17. 7. 1872", "Theresia", "Venzl", "Anna"),
        child("24. 2. 1872", "Barbara", "Karl", "Francisca"),
        child("18. 8. 1874", "Anton", "Wenzel", "Anna"),
        child("3. 6. 1873", "Karl", "Karel", "Franciska"),
    )
    assert members(families) == [["Barbara", "Karl"], ["Theresia", "Anton"]]
    assert families.unsure == ()


def test_births_too_close_are_two_families() -> None:
    families = proposed(
        child("1. 3. 1800", "Jan", "Josef", "Anna", "12"),
        child("1. 7. 1800", "Marie", "Josef", "Anna", "40"),
        child("2. 7. 1800", "Eva", "Josef", "Anna", "40"),  # a twin
    )
    assert members(families) == [["Jan"], ["Marie", "Eva"]]


def test_a_child_that_fits_more_families_stays_out() -> None:
    families = proposed(
        child("1. 3. 1800", "Jan", "Josef", "Anna"),
        child("1. 5. 1800", "Marie", "Josef", "Eva"),
        child("1. 5. 1803", "Petr", "Josef"),
        child("1. 5. 1806", "Pavel"),
    )
    assert members(families) == [["Jan"], ["Marie"]]
    assert [(u.child.given, u.families) for u in families.unsure] == [("Petr", (1, 2)), ("Pavel", (1, 2))]


def test_what_to_check_is_said() -> None:
    families = proposed(
        child("1. 3. 1800", "Jan", "Josef", "Anna", "12"),
        child("1. 3. 1802", "Johann", "Josef", "Anna", "12"),
        child("1. 3. 1815", "Marie", "Josef", "Anna", "12"),
        child("1. 3. 1818", "Eva", "Josef", "Kateřina", "12"),
    )
    first, second = families.families
    assert any("Jan" in c and "1802" in c for c in first.check)
    assert any("13 let" in c for c in first.check)
    assert any("druhé manželství" in c for c in second.check)


def test_more_than_a_generation_is_not_one_mother() -> None:
    families = proposed(child("1800", "Jan", "Josef", "Anna"), child("1840", "Marie", "Josef", "Anna"))
    assert members(families) == [["Jan"], ["Marie"]]


@pytest.mark.parametrize("data", [b"[]", b"{}", b'[{"given": "Jan"}]', b'[{"date": "kdysi", "given": "Jan"}]'])
def test_bad_input(data: bytes) -> None:
    with pytest.raises(RodokmenError):
        read_children(data)


def test_command_says_it_is_no_evidence(tmp_path: Path, cli: Callable[[list[str]], Result]) -> None:
    file = tmp_path / "deti.json"
    file.write_text(json.dumps([child("1. 3. 1800", "Jan", "Josef", "Anna", "12")]), encoding="utf-8")
    result = cli(["--text", "families", str(file)])
    assert result.exit_code == 0
    assert "Návrh, ne doklad" in result.stdout
