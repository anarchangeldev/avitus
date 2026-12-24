"""rodokmen record merge: one record of an entry in a register instead of two (invented people)."""

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventFact, Identification
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Certainty, IdentificationState, PersonaRole
from rodokmen.model.ids import FactId, IdentificationId, PersonaId, RecordId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, PersonaName, Record, SourceLocator
from rodokmen.model.values import PlaceRef, Transcript
from rodokmen.project import load_project
from tests.factories import attr, birth, identification, note, person, persona, record, source, surname
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]

KEEP, DROP = "ci-000001", "ci-000002"


_SURNAMES = {
    "Testovský": surname("pj-0001", "Testovský", ("testovsk",)),
    "Testovsky": surname("pj-0001", "Testovský", ("testovsk",)),
    "Zkušební": surname("pj-0002", "Zkušební", ("zkusebni",)),
    "Jinovský": surname("pj-0003", "Jinovský", ("jinovsk",)),
}


def _entry(id: str, **changes: object) -> Record:
    return evolve(record(id, "zd-0001"), locator=SourceLocator(page="12"), **changes)


def _day(original: str) -> GenDate:
    return GenDate(original=original, start=PartialDate(year=1850, month=3, day=1))


def _in(id: str, record: str, role: PersonaRole, given: str, surname: str) -> Persona:
    name = PersonaName(original=f"{given} {surname}", given=given, surname=surname, surname_id=_SURNAMES[surname].id)
    return evolve(persona(id, record), role=role, names=(name,))


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    make_project(
        tmp_path / "p",
        source("zd-0001"),
        *{s.id: s for s in _SURNAMES.values()}.values(),
        person("os-0001"),
        person("os-0002"),
        _entry(KEEP),
        _entry(DROP, title="Křest", summary=f"Tentýž zápis jako {{{KEEP}}}."),
        _entry("ci-000003"),
        evolve(_entry("ci-000004"), locator=SourceLocator(page="13")),
        _entry("ci-000005"),
        _in("vy-000001", KEEP, PersonaRole.CHILD, "Jan", "Testovský"),
        _in("vy-000002", KEEP, PersonaRole.GODPARENT, "Karel", "Zkušební"),
        _in("vy-000011", DROP, PersonaRole.CHILD, "Johann", "Testovsky"),
        _in("vy-000012", DROP, PersonaRole.GODPARENT, "Petr", "Zkušební"),
        _in("vy-000021", "ci-000003", PersonaRole.CHILD, "Matěj", "Jinovský"),
        _in("vy-000051", "ci-000005", PersonaRole.CHILD, "Jan", "Testovský"),
        identification("zt-0001", "vy-000001", "os-0001"),
        evolve(identification("zt-0002", "vy-000011", "os-0001"), certainty=Certainty.DOCUMENTED, reason="snímek"),
        identification("zt-0003", "vy-000051", "os-0001", IdentificationState.REJECTED),
        birth("tv-000001", "os-0001", evidence=(_ref(KEEP, "vy-000001"), _ref(DROP, "vy-000011"))),
        birth("tv-000002", "os-0001", evidence=(_ref(DROP, "vy-000011"),)),
        note("po-0001", f"Viz {{{DROP}}}."),
        note("po-0002", f"Zápisy {{{KEEP}}} a {{ci-000005}}."),
    )
    monkeypatch.chdir(tmp_path / "p")
    return tmp_path / "p"


def _ref(record: str, persona: str) -> EvidenceRef:
    return EvidenceRef(record=RecordId(record), persona=PersonaId(persona))


def test_one_record_with_everything(cli: Cli, root: Path) -> None:
    r = cli(["record", "merge", KEEP, DROP])

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert (out["kept"], out["removed"]) == (KEEP, DROP)
    assert (out["joined"], out["moved"]) == ({"vy-000011": "vy-000001"}, ["vy-000012"])
    assert out["lost"] == {"vy-000011": {"names": ["Johann Testovsky"]}}
    assert {"tv-000001", "tv-000002", "po-0001"} <= set(out["references"])
    with open_store(load_project(root)) as store, store.read():
        kept = store.get(RecordId(KEEP))
        assert isinstance(kept, Record)
        assert (kept.title, kept.summary) == ("Křest", None)  # it would name itself
        for fact in ("tv-000001", "tv-000002"):
            found = store.get(FactId(fact))
            assert isinstance(found, EventFact)
            assert found.evidence == (_ref(KEEP, "vy-000001"),)
        moved = store.get(PersonaId("vy-000012"))
        assert isinstance(moved, Persona) and moved.record == KEEP
        who = store.get(IdentificationId("zt-0001"))
        assert isinstance(who, Identification)
        assert (who.persona, who.certainty, who.reason) == ("vy-000001", Certainty.DOCUMENTED, "snímek")
    assert not (root / f"data/record/{DROP}.json").exists()
    for old in (DROP, "vy-000011", "zt-0002"):
        assert json.loads(cli(["show", old]).stdout)["redirected_from"] == old
    assert cli(["check", "--integrity"]).exit_code == 0


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ([KEEP, KEEP], "usage"),
        ([KEEP, "ci-000003"], "personas_differ"),  # another child
        ([KEEP, "ci-000004"], "not_same"),  # another page
        ([DROP, "ci-000005"], "identifications_differ"),  # one says it is them, the other that it is not
        ([KEEP, "ci-000005"], "names_both"),
        ([KEEP, "ci-000009"], "not_found"),
        ([KEEP, "os-0001"], "bad_id"),
    ],
)
def test_refused_and_nothing_changes(cli: Cli, root: Path, args: list[str], code: str) -> None:
    before = {p: p.read_bytes() for p in (root / "data").rglob("*.json")}
    r = cli(["record", "merge", *args])
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, code)
    assert {p: p.read_bytes() for p in (root / "data").rglob("*.json")} == before


def test_personas_of_two_known_people_never_join(cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_project(
        tmp_path / "q",
        source("zd-0001"),
        *{s.id: s for s in _SURNAMES.values()}.values(),
        person("os-0001"),
        person("os-0002"),
        _entry(KEEP),
        _entry(DROP),
        _in("vy-000001", KEEP, PersonaRole.WITNESS, "Jan", "Testovský"),
        _in("vy-000002", DROP, PersonaRole.WITNESS, "Jan", "Testovský"),
        identification("zt-0001", "vy-000001", "os-0001"),
        identification("zt-0002", "vy-000002", "os-0002"),
    )
    monkeypatch.chdir(tmp_path / "q")

    out = json.loads(cli(["record", "merge", KEEP, DROP]).stdout)

    assert (out["joined"], out["moved"]) == ({}, ["vy-000002"])


def test_as_text(cli: Cli, root: Path) -> None:
    assert f"{DROP} je sloučené do {KEEP}" in cli(["--text", "record", "merge", KEEP, DROP]).stdout


def test_the_reading_goes_with_its_text(cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read = {"transcript": Transcript(original="Joannes"), "read_by": attr(), "verified": True}
    make_project(
        tmp_path / "q",
        source("zd-0001"),
        _entry(KEEP, note="u okna", date=_day("1. března 1850")),
        _entry(DROP, note="u dveří", date=_day("1850-03-01"), **read),
    )
    monkeypatch.chdir(tmp_path / "q")

    out = json.loads(cli(["record", "merge", KEEP, DROP]).stdout)

    assert out["lost"] == {DROP: {"note": "u dveří"}}
    with open_store(load_project(tmp_path / "q")) as store, store.read():
        kept = store.get(RecordId(KEEP))
        assert isinstance(kept, Record)
        assert (kept.transcript, kept.read_by, kept.verified) == tuple(read.values())


@pytest.mark.parametrize(
    ("dropped", "doubted"), [({"title": "Křest"}, False), ({"place": PlaceRef(original="Dolany")}, True)]
)
def test_a_checked_record_stays_checked(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dropped: dict[str, object], doubted: bool
) -> None:
    read = evolve(attr(), at=date(2026, 1, 5))
    checked = _entry(KEEP, transcript=Transcript(original="Joannes"), read_by=read, verified=True)
    make_project(tmp_path / "q", source("zd-0001"), checked, _entry(DROP, **dropped))
    monkeypatch.chdir(tmp_path / "q")

    assert cli(["record", "merge", KEEP, DROP]).exit_code == 0

    warnings = json.loads(cli(["check"]).stdout)["warnings"]
    assert ("verified_changed" in json.dumps(warnings)) is doubted
