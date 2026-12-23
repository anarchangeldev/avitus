"""The hint of a missing ID names a command whose output really shows IDs of that kind."""

from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.errors import FIND_HINT, RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import EventValue
from rodokmen.model.enums import FactKind, MediaKind, PathMode, PathState, RepositoryKind
from rodokmen.model.ids import (
    EntityId,
    FactId,
    IdentificationId,
    LeadId,
    MediaId,
    MisreadingId,
    NoteId,
    PersonaId,
    PersonId,
    PlaceId,
    ReasoningId,
    RecordId,
    RelationshipId,
    RepositoryId,
    RequestId,
    SearchId,
    SourceId,
    SurnameId,
)
from rodokmen.model.research import ResearchPath
from rodokmen.model.sources import Repository
from rodokmen.model.values import PlaceRef
from rodokmen.project import load_project
from rodokmen.storage.store import id_hint
from tests.factories import (
    attr,
    evidence_ref,
    fact,
    identification,
    lead,
    name_fact,
    note,
    parent_child,
    person,
    persona,
    place,
    record,
    search,
    source,
    surname,
)
from tests.project import make_project, open_store

P, CHILD = "os-0001", "os-0002"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    paths = (ResearchPath(text="Projít matriku", mode=PathMode.ONLINE, state=PathState.OPEN),)
    proof = evidence_ref(P)
    born = EventValue(place=PlaceRef(place=PlaceId("mi-0001"), original="Testov"))
    make_project(
        tmp_path,
        person(P),
        person(CHILD),
        place("mi-0001"),
        surname("pj-0001", "Testovský", ("testovsk",)),
        Repository(id=RepositoryId("ar-0001"), kind=RepositoryKind.ARCHIVE, name="Archiv Testov", attribution=attr()),
        evolve(source("zd-0001"), repository=RepositoryId("ar-0001")),
        MediaFile(
            id=MediaId("so-000001"),
            kind=MediaKind.SCAN,
            path="media/scan.jpg",
            sha256="0" * 64,
            size=1,
            mime="image/jpeg",
            attribution=attr(),
        ),
        evolve(record(str(proof.record), "zd-0001"), media=(MediaId("so-000001"),)),
        persona(str(proof.persona), str(proof.record), surname="Testovský", surname_id="pj-0001"),
        identification("zt-0001", str(proof.persona), P),
        name_fact("tv-000001", P),
        fact(FactKind.BIRTH, "tv-000002", P, value=born),
        parent_child("vz-000001", P, CHILD, preferred=True, evidence=(proof,)),
        evolve(note("po-0001", "Poznámka"), about=(PersonId(P),)),
        evolve(lead("st-0001", about=(P,)), paths=paths),
        search("hl-0001", with_evidence=True),
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


# the ID that is looked for, the command of the hint (with an ID the reader has), how the hint names it
SHOWN: list[tuple[type[EntityId], str, tuple[str, ...], str]] = [
    (FactId, "tv-000002", ("person", "show", P), "rodokmen person show os-…"),
    (RelationshipId, "vz-000001", ("person", "show", CHILD), "rodokmen person show os-…"),
    (PersonaId, "vy-000001", ("person", "show", P), "rodokmen person show os-…"),
    (RecordId, "ci-000001", ("person", "show", P), "rodokmen person show os-…"),
    (NoteId, "po-0001", ("person", "show", P), "rodokmen person show os-…"),
    (LeadId, "st-0001", ("next", "--detail"), "rodokmen next --detail"),
    (LeadId, "st-0001", ("person", "show", P), "rodokmen person show os-…"),
    (SearchId, "hl-0001", ("search", "covered", "--source", "zd-0001"), "rodokmen search covered --source zd-…"),
    (SearchId, "hl-0001", ("status",), "rodokmen status"),
    (SourceId, "zd-0001", ("show", "ci-000001"), "rodokmen show ci-…"),
    (IdentificationId, "zt-0001", ("show", "vy-000001"), "rodokmen show vy-…"),
    (PlaceId, "mi-0001", ("show", "tv-000002"), "rodokmen show tv-…"),
    (SurnameId, "pj-0001", ("show", "vy-000001"), "rodokmen show vy-…"),
    (MediaId, "so-000001", ("show", "ci-000001"), "rodokmen show ci-…"),
    (RepositoryId, "ar-0001", ("show", "zd-0001"), "rodokmen show zd-…"),
]


@pytest.mark.parametrize(("cls", "wanted", "command", "named"), SHOWN, ids=lambda v: str(v)[:30])
def test_the_named_command_shows_such_ids(
    cli: Callable[[list[str]], Result],
    root: Path,
    cls: type[EntityId],
    wanted: str,
    command: tuple[str, ...],
    named: str,
) -> None:
    assert named in id_hint(cls)
    out = cli(["--text", *command])
    assert out.exit_code == 0 and wanted in out.stdout


def test_only_valid_reasonings_are_said_to_be_on_the_card() -> None:
    hint = id_hint(ReasoningId)
    assert "platných úvah" in hint and "rodokmen person show os-…" in hint
    assert "nahrazené a odvolané tam nejsou" in hint
    assert "úvah" not in id_hint(FactId)


def test_deleting_what_is_not_there_says_where_to_look(root: Path) -> None:
    with open_store(load_project(root)) as store, pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.delete(PersonId("os-0099"))
    assert e.value.hint == id_hint(PersonId)


def test_hints_of_a_person_and_of_a_kind_no_command_lists() -> None:
    assert id_hint(PersonId) == FIND_HINT
    for cls in (MisreadingId, RequestId):
        assert "rodokmen" not in id_hint(cls)


def test_not_found_of_the_store_uses_the_hint(root: Path) -> None:
    with open_store(load_project(root)) as store, pytest.raises(RodokmenError) as e:
        store.get(SourceId("zd-0099"))
    assert (e.value.code, e.value.hint) == ("not_found", id_hint(SourceId))
