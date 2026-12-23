"""Names of tree personas, on invented names."""

import itertools

import pytest

from rodokmen.exchange.persona_names import NO_NAME, UnregisteredName, person_names
from rodokmen.gedcom.tree import GedName
from rodokmen.model.enums import NameKind


def names(*given: GedName) -> list[tuple[str, NameKind, str | None, str | None]]:
    return [(n.original, n.kind, n.given, n.surname) for n in person_names(given)]


def name(original: str, given: str | None = None, surname: str | None = None, **kw: object) -> GedName:
    data = {"original": original, "given": given, "surname": surname, "kind": NameKind.BIRTH}
    return GedName.model_validate(data | kw)


B, M = NameKind.BIRTH, NameKind.MARRIED


@pytest.mark.parametrize(
    ("ged", "expected"),
    [
        (name("Jan Kolář", "Jan", "Kolář"), [("Jan Kolář", B, "Jan", "Kolář")]),
        (name("Jan"), [("Jan", B, None, None)]),
        (name(""), [(NO_NAME, B, None, None)]),
        # `_MARNM`
        (
            name("Anna Dvořáková", "Anna", "Dvořáková", married="Nováková"),
            [("Anna Dvořáková", B, "Anna", "Dvořáková"), ("Anna Nováková", M, "Anna", "Nováková")],
        ),
        # the same surname as `_MARNM` is kept, only the form with r. adds nothing (as in the conversion)
        (
            name("Jan Novák", "Jan", "Novák", married="Novák"),
            [("Jan Novák", B, "Jan", "Novák"), ("Jan Novák", M, "Jan", "Novák")],
        ),
        (
            name("Anna Nováková", "Anna", "Nováková", married="Nováková, r.Nováková"),
            [("Anna Nováková", B, "Anna", "Nováková")],
        ),
        # not split by the reader
        (
            name("Anna Nováková, r.Dvořáková", "Anna", "Nováková, r.Dvořáková"),
            [("Anna Nováková, r.Dvořáková", B, "Anna", "Dvořáková"), ("Anna Nováková", M, "Anna", "Nováková")],
        ),
        # two different birth surnames: both are kept
        (
            name("Anna Dvořáková", "Anna", "Dvořáková", married="Nováková, r.Malá"),
            [
                ("Anna Dvořáková", B, "Anna", "Dvořáková"),
                ("Anna Malá", B, "Anna", "Malá"),
                ("Anna Nováková", M, "Anna", "Nováková"),
            ],
        ),
        # K2: another spelling of letters is taken as it stands in the name
        (name("Jan KOLÁŘ", "Jan", "Kolář"), [("Jan KOLÁŘ", B, "Jan", "KOLÁŘ")]),
        # K2: SURN that is not in NAME: the literal name stays first, the surname gets a name of its own
        (name("Jan Kolář", "Jan", "Kollar"), [("Jan Kolář", B, "Jan", None), ("Jan Kollar", B, "Jan", "Kollar")]),
        (name("", "Jan", "Kolář"), [("Jan Kolář", B, "Jan", "Kolář")]),
        (name("Honza", "Honza", kind=NameKind.NICKNAME), [("Honza", NameKind.NICKNAME, "Honza", None)]),
    ],
)
def test_names(ged: GedName, expected: list[tuple[str, NameKind, str | None, str | None]]) -> None:
    assert names(ged) == expected


def test_separate_married_name_same_as_from_marnm() -> None:
    """Family Tree Builder gives the married name as a name of its own."""
    birth = name("Anna Nováková, r.Dvořáková", "Anna", "Dvořáková", married="Nováková")
    married = name("Anna Nováková", "Anna", "Nováková", kind=M)
    assert names(birth, married) == names(birth)
    assert names(name("Anna Nováková", "Anna", "Nováková"), married) == names(
        name("Anna Nováková", "Anna", "Nováková", married="Nováková")
    )
    assert names(married) == [("Anna Nováková", M, "Anna", "Nováková")]


def test_person_without_name() -> None:
    assert person_names(()) == (UnregisteredName(original=NO_NAME),)
    assert NO_NAME == "(bez jména)"  # stored in projects, must not change


ANNA = name("Anna Dvořáková", "Anna", "Dvořáková")
D_ONLY = ("Anna Dvořáková", B, "Anna", "Dvořáková")
N_BIRTH = ("Anna Nováková", B, "Anna", "Nováková")
N_MARRIED = ("Anna Nováková", M, "Anna", "Nováková")


def married(surname: str, given: str | None = "Anna") -> GedName:
    return name(" ".join(p for p in (given, surname) if p), given, surname, kind=M)


@pytest.mark.parametrize(
    ("birth", "text", "expected"),
    [
        ("Dvořáková", "Nováková, r.Dvořáková", [D_ONLY, N_MARRIED]),
        ("Nováková", "Nováková, r.Nováková", [N_BIRTH]),
        ("Dvořáková", "Nováková, r.Malá", [D_ONLY, ("Anna Malá", B, "Anna", "Malá"), N_MARRIED]),
        ("Dvořáková", "Nováková", [D_ONLY, N_MARRIED]),
        ("Nováková", "Nováková", [N_BIRTH, N_MARRIED]),
        (None, "Nováková, r.Dvořáková", [("Anna", B, "Anna", None), D_ONLY, N_MARRIED]),
    ],
)
def test_separate_married_name_equals_marnm(
    birth: str | None, text: str, expected: list[tuple[str, NameKind, str | None, str | None]]
) -> None:
    original = f"Anna {birth}" if birth else "Anna"
    own = name(original, "Anna", birth)
    both = name(original, "Anna", birth, married=text)
    assert names(both) == expected
    for given in ((own, married(text)), (married(text), own), (both, married(text)), (married(text), both)):
        assert names(*given) == expected


def test_married_name_without_a_birth_name() -> None:
    expected = [("Anna Nováková, r.Dvořáková", B, "Anna", "Dvořáková"), N_MARRIED]
    assert names(married("Nováková, r.Dvořáková")) == expected
    for order in itertools.permutations((married("Nováková, r.Dvořáková"), married("Nováková"))):
        assert names(*order) == expected
    nickname = name("Anka", "Anka", kind=NameKind.NICKNAME)  # not a birth name
    assert names(nickname, married("Nováková, r.Dvořáková")) == [*expected, ("Anka", NameKind.NICKNAME, "Anka", None)]


@pytest.mark.parametrize("blank", [name("", kind=M), name(" ", " ", " ", kind=M), name("Anna", "Anna", kind=M)])
def test_blank_married_name_adds_nothing(blank: GedName) -> None:
    assert names(ANNA, blank) == names(blank, ANNA) == [D_ONLY]
    unparsed = name("Anna Nováková", kind=M)  # without slashes: the text is worth keeping
    assert names(ANNA, unparsed) == [D_ONLY, ("Anna Nováková", M, None, None)]


def test_order_of_names_changes_nothing() -> None:
    given = (ANNA, married("Nováková"), married("Malá, r.Dvořáková"), married("Nováková, r.Dvořáková"))
    results = [names(*order) for order in itertools.permutations(given)]
    assert all(sorted(r, key=str) == sorted(results[0], key=str) and r[0] == D_ONLY for r in results)
    assert len(results[0]) == 3


def test_married_name_whose_marnm_is_another_surname_is_the_birth_one() -> None:
    assert names(name("Anna Dvořáková", "Anna", "Dvořáková", married="Nováková", kind=M)) == [D_ONLY, N_MARRIED]


def test_blanks_around_surnames() -> None:
    assert names(name("Anna Dvořáková", "Anna", " Dvořáková ", married=" Nováková ")) == [D_ONLY, N_MARRIED]
    assert names(name("Anna", "Anna", " ", married=" ")) == [("Anna", B, "Anna", None)]


def test_surname_without_a_letter_stays_only_in_the_original() -> None:
    assert names(name("Anna ?", "Anna", "?", married="…")) == [
        ("Anna ?", B, "Anna", None),
        ("Anna …", M, "Anna", None),
    ]
    assert names(name("", "Anna", "?")) == [("Anna ?", B, "Anna", None)]


def test_surname_in_another_script_is_a_surname() -> None:
    assert names(name("Иван Иванов", "Иван", "Иванов")) == [("Иван Иванов", B, "Иван", "Иванов")]
