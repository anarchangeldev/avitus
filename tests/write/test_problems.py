"""Validation errors as a short list: the path in the data, one problem per mistake."""

import json
from datetime import date, datetime
from typing import Annotated, Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from rodokmen.model.kinds import EntityKind, decode_entity
from rodokmen.write.problems import describe_errors

BASE: dict[EntityKind, dict[str, JsonValue]] = {
    EntityKind.FACT: {
        "id": "tv-000001",
        "kind": "birth",
        "person": "os-0001",
        "certainty": "probable",
        "evidence": [{"record": "ci-000001"}],
        "value": {},
    },
    EntityKind.COUPLE: {
        "id": "vz-000001",
        "partners": ["os-0001"],
        "certainty": "probable",
        "evidence": [{"record": "ci-000001"}],
    },
    EntityKind.NOTE: {"id": "po-0001", "kind": "context", "text": "x"},
    EntityKind.REASONING: {"id": "uv-0001", "kind": "conclusion", "state": "valid", "text": "x"},
    EntityKind.PERSONA: {
        "id": "vy-000001",
        "record": "ci-000001",
        "role": "child",
        "names": [{"original": "Jan"}],
    },
}


def problems(kind: EntityKind, /, **changes: JsonValue) -> tuple[str, ...]:
    data: dict[str, JsonValue] = {**BASE[kind], "attribution": {"by": "claude"}, **changes}
    with pytest.raises(ValidationError) as e:
        decode_entity(kind, json.dumps(data).encode())
    return describe_errors(e.value, data)


def test_wrong_kind_of_id_in_evidence():
    assert problems(EntityKind.FACT, evidence=[{"record": "os-0001"}]) == (
        "evidence.0.record: 'os-0001' není RecordId (ci-000000)",
    )


def test_every_bad_evidence_is_one_problem():
    found = problems(EntityKind.FACT, evidence=[{"record": "os-0001"}, {"record": "ci-000001"}, "os-0002"])
    assert [p.split(": ")[0] for p in found] == ["evidence.0.record", "evidence.2"]


def test_empty_evidence_is_still_reported():
    (problem,) = problems(EntityKind.FACT, evidence=[])
    assert problem == "evidence: příliš málo položek, nejméně 1 (je 0)"


def test_missing_and_extra_fields_keep_their_names():
    found = problems(EntityKind.FACT, evidence=[{}], strana=1)
    assert {p.split(": ")[0] for p in found} == {"evidence.0.record", "strana"}


@pytest.mark.parametrize(
    ("partners", "expected"),
    [
        (["os-0001", "nikdo"], "partners.1: 'nikdo' není PersonId (os-0000)"),
        (["nikdo", "os-0001"], "partners.0: 'nikdo' není PersonId (os-0000)"),
        (["nikdo"], "partners.0: 'nikdo' není PersonId (os-0000)"),
    ],
)
def test_one_bad_partner(partners: JsonValue, expected: str):
    assert problems(EntityKind.COUPLE, partners=partners) == (expected,)


def test_bad_number_of_partners():
    (few,) = problems(EntityKind.COUPLE, partners=[])
    (many,) = problems(EntityKind.COUPLE, partners=["os-0001", "os-0002", "os-0003"])
    assert few.startswith("partners.0: ")
    assert many == "partners: příliš mnoho položek, nejvýš 2 (je 3)"


def test_bad_id_of_any_kind():
    assert problems(EntityKind.NOTE, about=["os-0001", "os-1"]) == ("about.1: 'os-1' není platné ID",)


def test_valid_id_of_a_kind_that_is_not_allowed():
    (problem,) = problems(EntityKind.REASONING, supports=["os-0001"])
    assert problem.startswith("supports.0: ") and "'os-0001' je ID druhu, který sem nepatří" in problem


def test_unknown_kind_of_fact():
    (problem,) = problems(EntityKind.FACT, kind="narozeni")
    assert problem.startswith("kind: neznámá hodnota 'narozeni', povolené: name, birth, baptism, ")
    assert "FactKind" not in problem and len(problem) < 350


def test_missing_kind_of_fact():
    data = {k: v for k, v in BASE[EntityKind.FACT].items() if k != "kind"}
    with pytest.raises(ValidationError) as e:
        decode_entity(EntityKind.FACT, json.dumps(data).encode())
    assert describe_errors(e.value, data) == ("kind: chybí",)


def test_tags_of_details_are_not_in_the_path():
    found = problems(
        EntityKind.PERSONA, details=[{"kind": "nic"}, {"kind": "age", "value": {}}, {"kind": "birth_date", "value": 1}]
    )
    assert [p.split(": ")[0] for p in found] == ["details.0.kind", "details.1.value.original", "details.2.value"]


def test_rule_of_the_whole_entity():
    (problem,) = problems(EntityKind.COUPLE, partners=["os-0001", "os-0001"])
    assert problem.startswith("(celek): partneři: ")


@pytest.mark.parametrize(
    ("kind", "changes", "expected"),
    [
        (EntityKind.NOTE, {"kind": "nic"}, "kind: neznámá hodnota 'nic', povolené: context, interesting, working"),
        (EntityKind.NOTE, {"kind": 1}, "kind: neznámá hodnota 1, povolené: context, interesting, working"),
        (EntityKind.NOTE, {"strana": 1}, "strana: neznámé pole"),
        (EntityKind.NOTE, {"text": 1}, "text: má být text"),
        (EntityKind.NOTE, {"about": "os-0001"}, "about: má být seznam"),
        (EntityKind.NOTE, {"attribution": "claude"}, "attribution: má být objekt"),
        (EntityKind.FACT, {"preferred": "možná"}, "preferred: má být true nebo false"),
        (EntityKind.FACT, {"evidence": [{"persona": "vy-000001"}]}, "evidence.0.record: povinný údaj chybí"),
    ],
)
def test_common_reasons_are_czech(kind: EntityKind, changes: dict[str, JsonValue], expected: str):
    assert expected in problems(kind, **changes)


class _Odd(BaseModel):
    """The types of errors that no field of an entity gives in a short way."""

    model_config = ConfigDict(strict=False)

    number: int = 0
    day: date = date(2000, 1, 1)
    moment: datetime = datetime(2000, 1, 1)
    short: Annotated[str, Field(min_length=2)] = "ab"
    long: Annotated[str, Field(max_length=2)] = "ab"
    word: Literal["a", "b"] = "a"
    big: Annotated[int, Field(gt=5)] = 6
    atleast: Annotated[int, Field(ge=5)] = 6
    under: Annotated[int, Field(lt=5)] = 1
    atmost: Annotated[int, Field(le=5)] = 1
    ratio: float = 0.0
    code: Annotated[str, Field(pattern="^[0-9]+$")] = "1"
    level: Literal[1, 2] = 1
    flag: Literal[True, None] = None
    even: Annotated[int, Field(multiple_of=2)] = 2


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"number": "x"}, "number: má být celé číslo"),
        ({"number": 1.5}, "number: má být celé číslo"),
        ({"number": []}, "number: má být celé číslo"),
        ({"day": "včera"}, "day: neplatné datum (RRRR-MM-DD)"),
        ({"day": []}, "day: neplatné datum (RRRR-MM-DD)"),
        ({"moment": "včera"}, "moment: neplatné datum a čas (RRRR-MM-DDTHH:MM:SS+01:00)"),
        ({"short": "a"}, "short: příliš krátký text, nejméně znaků: 2"),
        ({"long": "abc"}, "long: příliš dlouhý text, nejvýš znaků: 2"),
        ({"word": "c"}, "word: neznámá hodnota 'c', povolené: a, b"),
        ({"big": 1}, "big: má být větší než 5"),
        ({"atleast": 1}, "atleast: má být aspoň 5"),
        ({"under": 9}, "under: má být menší než 5"),
        ({"atmost": 9}, "atmost: má být nejvýš 5"),
        ({"ratio": "x"}, "ratio: má být číslo"),
        ({"ratio": []}, "ratio: má být číslo"),
        ({"code": "x"}, "code: neodpovídá požadovanému tvaru (vzor: ^[0-9]+$)"),
        ({"level": 3}, "level: neznámá hodnota 3, povolené: 1, 2"),
        ({"flag": 3}, "flag: neznámá hodnota 3, povolené: true, null"),
        ({"even": 3}, "even: Input should be a multiple of 2"),  # an unknown type keeps the original text
    ],
)
def test_reasons_of_other_types(data: dict[str, JsonValue], expected: str):
    with pytest.raises(ValidationError) as e:
        _Odd.model_validate(data)
    assert describe_errors(e.value, data) == (expected,)
