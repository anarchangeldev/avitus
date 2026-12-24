"""Surnames that may be one family written in two ways; invented people."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import DetailKind
from rodokmen.model.ids import PlaceId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.values import PlaceRef, TextDetail
from rodokmen.queries.find import find_persons
from rodokmen.queries.similar_names import SimilarSurnames, similar_surnames
from rodokmen.spelling import one_letter_apart, sound_of
from tests.factories import persona, place, record, source, surname
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]

DOLING = surname("pj-0001", "Doling", ("doling",))
DOLONG = surname("pj-0002", "Dolong", ("dolong",))
TESAR = surname("pj-0003", "Tesařík", ("tesarik",))


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Horžak", "Horák"),
        ("Worzech", "Vořech"),
        ("Schiedl", "Šídl"),
        ("Hradeyt", "Hradejt"),
        ("Hanesch", "Hanešová"),
        ("Tschapek", "Čapek"),
        ("Pohl", "Pohll"),
        ("Matthes", "Mates"),
    ],
)
def test_the_same_sound(a: str, b: str) -> None:
    assert sound_of(a) == sound_of(b) != ""


@pytest.mark.parametrize(
    ("a", "b", "near"),
    [
        ("doling", "dolong", True),
        ("vostal", "dostal", True),
        ("havran", "havrank", True),
        ("novak", "novak", False),
        ("novak", "nosal", False),
        ("kral", "krala", False),  # too short to tell
        ("kovar", "kovarik", False),
    ],
)
def test_one_letter(a: str, b: str, near: bool) -> None:
    assert one_letter_apart(a, b) is one_letter_apart(b, a) is near


def seen(n: int, surname_id: str, name: str, where: str, when: str, craft: str | None = None) -> tuple[Entity, ...]:
    entry = evolve(record(f"ci-{n:06d}", "zd-0001"), date=parse_cs(when), place=PlaceRef(place=PlaceId(where)))
    who = persona(f"vy-{n:06d}", entry.id, name, surname_id)
    if craft:
        who = evolve(who, details=(TextDetail(kind=DetailKind.OCCUPATION, value=craft),))
    return entry, who


def pairs(root: Path, *entities: Entity) -> tuple[SimilarSurnames, ...]:
    project = make_project(
        root, source("zd-0001"), place("mi-0001", "Dolany"), place("mi-0002", "Lhota"), TESAR, *entities
    )
    with open_store(project) as store, store.read():
        return similar_surnames(store, None, None).pairs.items


def test_one_letter_in_the_same_village_and_time(tmp_path: Path) -> None:
    here = (DOLING, DOLONG, *seen(1, "pj-0001", "Doling", "mi-0001", "1800", "Sochař"))
    (found,) = pairs(tmp_path / "a", *here, *seen(2, "pj-0002", "Dolong", "mi-0001", "1830", "sochař"))
    assert (found.same_sound, found.places, found.crafts) == (False, ("Dolany",), ("Sochař",))
    assert pairs(tmp_path / "b", *here, *seen(2, "pj-0002", "Dolong", "mi-0001", "1850")) == ()  # another time
    assert pairs(tmp_path / "c", *here, *seen(2, "pj-0002", "Dolong", "mi-0002", "1800")) == ()  # another village


def test_another_spelling_is_enough_until_somebody_decides(tmp_path: Path) -> None:
    hanes, hanesch = surname("pj-0004", "Haneš", ("hanes",)), surname("pj-0005", "Hanesch", ("hanesch",))
    (found,) = pairs(tmp_path / "a", hanes, hanesch)
    assert found.same_sound and found.places == () and "zatím bez společné obce" in found.as_text()
    assert pairs(tmp_path / "b", hanes, evolve(hanesch, note="jiný rod než pj-0004")) == ()


def test_find_and_write_say_so(cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path / "p", surname("pj-0004", "Haneš", ("hanes",)), TESAR)
    monkeypatch.chdir(tmp_path / "p")
    draft = {"kind": "surname", "key": "@nove", "data": {"name": "Hanesch", "stems": ["hanesch"]}}
    (tmp_path / "f.json").write_text(json.dumps({"drafts": [draft]}), encoding="utf-8")

    written = json.loads(cli(["write", str(tmp_path / "f.json")]).stdout)

    assert [r for r in written["reminders"] if "Haneš (pj-0004) a Hanesch" in r]
    with open_store(project) as store, store.read():
        (pair,) = find_persons(store, "Jan Hanešová", limit=None).similar
        assert {pair.first.id, pair.second.id} == {SurnameId("pj-0004"), SurnameId(written["created"]["@nove"])}
        assert find_persons(store, "Tesařík", limit=None).similar == ()
    out = cli(["--text", "surname", "similar", "pj-0004"]).stdout
    assert "Haneš (pj-0004) a Hanesch" in out
    assert json.loads(cli(["surname", "similar", "pj-0003"]).stdout)["pairs"]["items"] == []
    assert json.loads(cli(["surname", "similar", "os-0001"]).stdout)["error"] == "bad_id"
    assert json.loads(cli(["surname", "similar", "pj-0099"]).stdout)["error"] == "not_found"
