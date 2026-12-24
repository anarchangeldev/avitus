"""The text of a request for help with reading a record, about invented people."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import LifeStatus, RecordKind
from rodokmen.model.ids import RecordId
from rodokmen.model.sources import Record
from rodokmen.model.values import PlaceRef, SourceLocator, Transcript
from tests.factories import evidence_chain, name_fact, person
from tests.project import make_project

type Cli = Callable[[list[str]], Result]

DEAD, LIVING = "os-0001", "os-0002"


@pytest.fixture
def ask(cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., dict[str, object]]:
    dead, living = list(evidence_chain(DEAD)), list(evidence_chain(LIVING))
    old = evolve(
        dead[1],
        kind=RecordKind.BIRTH,
        date=parse_cs("3. 5. 1848"),
        place=PlaceRef(original="Testov"),
        locator=SourceLocator(frame="7", folio="12", entry="3"),
        url="https://example.org/7",
        transcript=Transcript(original="Johann, Sohn des Karl Testowsky (?) Weber in Testov […] Nro 5"),
    )
    named = name_fact("tv-000009", LIVING, preferred=True)
    named = evolve(named, value=evolve(named.value, name=evolve(named.value.name, given="Eva", surname="Testovská")))
    plain = {"date": None, "transcript": None, "url": None}
    make_project(
        tmp_path / "p",
        person(DEAD),
        evolve(person(LIVING), life=LifeStatus.LIVING),
        named,
        *(dead[0], old, *dead[2:]),
        *(living[0], evolve(living[1], date=parse_cs("1848")), *living[2:]),
        evolve(old, id=RecordId("ci-000090"), **plain),
        evolve(old, id=RecordId("ci-000091"), date=parse_cs("1990")),
        evolve(old, id=RecordId("ci-000092"), transcript=Transcript(original="Pro Evu Testovskou")),
        evolve(
            old,
            id=RecordId("ci-000093"),
            **plain | {"date": parse_cs("1848"), "place": None, "locator": SourceLocator(frame="7")},
        ),
    )
    monkeypatch.chdir(tmp_path / "p")

    def run(record: str, *more: str) -> dict[str, object]:
        return json.loads(cli(["record", "ask", record, *more]).stdout)

    return run


def _record_of(who: str) -> str:
    return next(str(e.id) for e in evidence_chain(who) if isinstance(e, Record))


def test_a_request_has_what_a_forum_wants(ask: Callable[..., dict[str, object]]) -> None:
    out = ask(_record_of(DEAD), "--language", "němčina")
    assert out["subject"] == "N Testov 1848, němčina"
    body = str(out["body"])
    assert "Kniha: Křtěnka Testov 1800–1820\n" in body and "Místo v knize: snímek 7, fol. 12, zápis 3\n" in body
    assert "Odkaz: https://example.org/7" in body and "Můj pokus o přečtení:\nJohann, Sohn" in body
    assert "- des Karl Testowsky (?) Weber in" in body and "- Testov […] Nro 5" in body
    assert out["missing"] == []


def test_it_says_what_is_missing(ask: Callable[..., dict[str, object]]) -> None:
    out = ask("ci-000093")
    assert out["subject"] == "N 1848" and "pokus" not in str(out["body"])
    assert [str(m).split()[0] for m in out["missing"]] == ["obec", "jazyk", "odkaz", "kde", "vlastní"]  # type: ignore[union-attr]


@pytest.mark.parametrize("record", [_record_of(LIVING), "ci-000090", "ci-000091", "ci-000092"])
def test_nothing_of_who_may_be_living(ask: Callable[..., dict[str, object]], record: str) -> None:
    assert ask(record)["error"] == "living"


def test_only_a_record(ask: Callable[..., dict[str, object]]) -> None:
    assert ask(DEAD)["error"] == "wrong_kind"
