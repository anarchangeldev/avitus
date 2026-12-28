"""`identify` and `prefer`: who a persona is and what is shown, over invented people."""

import json
import sys
import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from multiprocessing import get_context
from multiprocessing.synchronize import Barrier
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from rodokmen.cli import main
from rodokmen.commands.identify import run_identify
from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.matching import PROPOSE_MIN
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import (
    AttributeValue,
    EventValue,
    Identification,
    NameValue,
    ParentChild,
)
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    EvidenceKind,
    FactKind,
    IdentificationState,
    NameKind,
    ParentKind,
    PersonaRole,
    ReasoningKind,
    ReasoningState,
    Sex,
)
from rodokmen.model.ids import (
    Agent,
    FactId,
    IdentificationId,
    PersonaId,
    PersonId,
    ReasoningId,
    RelationshipId,
    SearchId,
    SurnameId,
)
from rodokmen.model.kinds import Entity, EntityKind, encode_entity, entity_key, kind_of
from rodokmen.model.lists import IdRedirect
from rodokmen.model.research import Reasoning
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import PersonaName, PersonName
from rodokmen.project import load_project
from rodokmen.queries.facts import conflicts
from rodokmen.research.current import set_current_search
from rodokmen.storage.layout import entity_path
from rodokmen.storage.store import Store
from rodokmen.write.conclusions import identify, prefer, propose_candidates, set_identification_state
from tests.factories import (
    attr,
    couple,
    evidence_chain,
    fact,
    identification,
    parent_child,
    person,
    record,
    search,
    source,
)
from tests.factories import surname as register
from tests.project import make_project, open_store

NOW = datetime(2026, 3, 4, 12, 0, tzinfo=ZoneInfo("Europe/Prague"))
LATER = NOW + timedelta(days=1)
BY = Agent("claude")
P = PersonId("os-0001")
Q = PersonId("os-0002")
PERSONA = PersonaId("vy-009001")
ZT = IdentificationId("zt-9001")

type Opener = Callable[..., Store]


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[Opener]:
    stores: list[Store] = []

    def build(*entities: Entity) -> Store:
        stores.append(Store.open(make_project(tmp_path, *entities)))
        return stores[-1]

    yield build
    for store in stores:
        store.close()


def loose(given: str = "Jan", surname: str = "Testovský") -> tuple[Entity, ...]:
    """A persona nobody is identified with."""
    name = PersonaName(original=f"{given} {surname}", given=given, surname=surname, surname_id=SurnameId("pj-0001"))
    base = record("ci-009001", "zd-0001")
    who = Persona(id=PERSONA, record=base.id, role=PersonaRole.CHILD, names=(name,), attribution=attr())
    return (register("pj-0001", "Testovský", ("testovsk",)), source("zd-0001"), base, who)


def people() -> tuple[Entity, ...]:
    return (person("os-0001"), person("os-0002"), *loose())


def pair(store: Store) -> list[Identification]:
    found = [e for e in store.iter(EntityKind.IDENTIFICATION) if isinstance(e, Identification)]
    return [i for i in found if i.persona == PERSONA]


def say(
    store: Store,
    state: IdentificationState,
    who: PersonId = P,
    reason: str | None = "shoda jména",
    certainty: Certainty = Certainty.PROBABLE,
) -> IdentificationId:
    return identify(store, PERSONA, who, state, certainty, reason, BY, NOW)


def test_new_identification(opened: Opener) -> None:
    store = opened(*people())
    created = say(store, IdentificationState.ACCEPTED, certainty=Certainty.DOCUMENTED)
    (found,) = pair(store)
    assert (found.id, found.person, found.state) == (created, P, IdentificationState.ACCEPTED)
    assert (found.certainty, found.reason, found.search) == (Certainty.DOCUMENTED, "shoda jména", None)
    assert (found.attribution.at, found.attribution.changed) == (NOW, None)


def test_proposed_becomes_accepted_then_rejected_in_place(opened: Opener) -> None:
    store = opened(*people())
    created = say(store, IdentificationState.PROPOSED)
    assert say(store, IdentificationState.ACCEPTED, reason=None) == created
    (accepted,) = pair(store)
    assert (accepted.state, accepted.reason, accepted.attribution.changed) == (
        IdentificationState.ACCEPTED,
        "shoda jména",
        NOW,
    )
    set_identification_state(store, created, IdentificationState.REJECTED, "jiné datum", BY, NOW)
    (rejected,) = pair(store)  # the record of the rejection stays (návrh 4.3)
    assert (rejected.id, rejected.state, rejected.reason) == (created, IdentificationState.REJECTED, "jiné datum")


def test_new_identification_needs_a_reason(opened: Opener) -> None:
    store = opened(*people())
    with pytest.raises(RodokmenError) as err:
        say(store, IdentificationState.ACCEPTED, reason=None)
    assert err.value.code == "missing_reason"
    assert pair(store) == []


def test_bad_mark_in_the_reason(opened: Opener) -> None:
    store = opened(*people())
    with pytest.raises(RodokmenError) as err:
        say(store, IdentificationState.ACCEPTED, reason="viz {os-}")
    assert err.value.code == "invalid_draft"


@pytest.mark.parametrize("existing", [False, True])
def test_one_accepted_person_per_persona(opened: Opener, existing: bool) -> None:
    other = (identification("zt-9001", PERSONA, Q, IdentificationState.PROPOSED),) if existing else ()
    store = opened(*people(), identification("zt-9000", PERSONA, P), *other)
    with pytest.raises(RodokmenError) as err:
        say(store, IdentificationState.ACCEPTED, who=Q)
    assert err.value.code == "integrity"
    assert err.value.hint is not None and err.value.hint.startswith("nejdřív zamítni zt-9000")
    assert "fakty" in err.value.hint  # K12 would refuse the advised --reject while facts stand on the persona
    say(store, IdentificationState.PROPOSED, who=Q)  # only accepting is refused


def test_set_state_checks_k13_too(opened: Opener) -> None:
    proposal = identification("zt-9001", PERSONA, Q, IdentificationState.PROPOSED)
    store = opened(*people(), identification("zt-9000", PERSONA, P), proposal)
    with pytest.raises(RodokmenError) as err:
        set_identification_state(store, ZT, IdentificationState.ACCEPTED, None, BY, NOW)
    assert err.value.code == "integrity"


@pytest.mark.parametrize(("ended", "noted"), [(False, SearchId("hl-0001")), (True, None)])
def test_running_search_is_noted(opened: Opener, ended: bool, noted: SearchId | None) -> None:
    done = search("hl-0001")
    if ended:
        done = evolve(done, result="not_found")
    store = opened(*people(), done)
    set_current_search(store.root, done.id)
    say(store, IdentificationState.PROPOSED)
    assert pair(store)[0].search == noted


def test_two_sessions_make_one_identification(opened: Opener) -> None:
    store = opened(*people())
    project = store.root
    made: list[IdentificationId] = []

    def work() -> None:
        with open_store(load_project(project)) as own:
            made.append(say(own, IdentificationState.PROPOSED))

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(made) == 4 and len(set(made)) == 1 and len(pair(store)) == 1


def stored(store: Store, id: str = "zt-9001") -> bytes:
    return (store.root / "data" / "identification" / f"{id}.json").read_bytes()


def decided(state: IdentificationState, **changes: object) -> Identification:
    return evolve(identification("zt-9001", PERSONA, P, state), **changes)


def running(store: Store, id: str) -> None:
    with store.transaction() as tx:
        tx.put(search(id))
    set_current_search(store.root, SearchId(id))


@pytest.mark.parametrize(
    "state", [IdentificationState.PROPOSED, IdentificationState.ACCEPTED, IdentificationState.REJECTED]
)
@pytest.mark.parametrize("reason", [None, "  ", "shoda jména a místa", " shoda jména a místa\n"])
def test_unchanged_repeat_writes_nothing(opened: Opener, state: IdentificationState, reason: str | None) -> None:
    store = opened(*people(), decided(state))
    before = stored(store)
    running(store, "hl-0001")
    assert identify(store, PERSONA, P, state, Certainty.PROBABLE, reason, BY, LATER) == ZT
    assert set_identification_state(store, ZT, state, reason, BY, LATER) == ZT
    assert stored(store) == before


@pytest.mark.parametrize(
    ("state", "certainty", "reason", "expected"),
    [
        (IdentificationState.PROPOSED, Certainty.DOCUMENTED, None, "hl-0001"),
        (IdentificationState.PROPOSED, Certainty.PROBABLE, "nový důvod", "hl-0001"),
        (IdentificationState.ACCEPTED, Certainty.PROBABLE, None, "hl-0002"),
    ],
)
def test_search_changes_with_the_state_only(
    opened: Opener, state: IdentificationState, certainty: Certainty, reason: str | None, expected: str
) -> None:
    store = opened(*people(), search("hl-0001"), decided(IdentificationState.PROPOSED, search="hl-0001"))
    running(store, "hl-0002")
    identify(store, PERSONA, P, state, certainty, reason, BY, LATER)
    (found,) = pair(store)
    assert (found.search, found.attribution.changed) == (SearchId(expected), LATER)


def test_a_change_fills_an_empty_search(opened: Opener) -> None:
    store = opened(*people(), decided(IdentificationState.PROPOSED))
    running(store, "hl-0001")
    identify(store, PERSONA, P, IdentificationState.PROPOSED, Certainty.DOCUMENTED, None, BY, LATER)
    assert pair(store)[0].search == SearchId("hl-0001")


def test_a_rejection_is_reopened_only_with_a_new_reason(opened: Opener) -> None:
    store = opened(*people(), decided(IdentificationState.REJECTED))
    with pytest.raises(RodokmenError) as err:
        say(store, IdentificationState.PROPOSED, reason=None)
    assert err.value.code == "missing_reason"
    say(store, IdentificationState.PROPOSED, reason="nový pramen")
    (found,) = pair(store)
    assert (found.state, found.reason) == (IdentificationState.PROPOSED, "nový pramen")


def test_an_accepted_one_is_not_turned_back_into_a_proposal(opened: Opener) -> None:
    store = opened(*people(), decided(IdentificationState.ACCEPTED))
    before = stored(store)
    calls: tuple[Callable[[], object], ...] = (
        lambda: say(store, IdentificationState.PROPOSED, reason="znovu"),
        lambda: set_identification_state(store, ZT, IdentificationState.PROPOSED, None, BY, LATER),
    )
    for call in calls:
        with pytest.raises(RodokmenError) as err:
            call()
        assert err.value.code == "already_decided"
        assert "přijaté" in err.value.message
        assert err.value.hint == "rodokmen identify zt-9001 --accept|--reject"
    assert stored(store) == before


def test_a_second_accepted_record_of_the_pair_is_refused(opened: Opener) -> None:
    """Such a pair comes only from a merge of two branches: the gate does not write it."""
    store = opened(*people(), identification("zt-9000", PERSONA, P))
    second = decided(IdentificationState.PROPOSED)
    path = store.root / entity_path(kind_of(second), entity_key(second))
    path.write_bytes(encode_entity(second))
    store = Store.open(load_project(store.root))
    with pytest.raises(RodokmenError) as err:
        set_identification_state(store, ZT, IdentificationState.ACCEPTED, None, BY, NOW)
    assert err.value.code == "integrity"


def test_blank_reason_is_missing_and_a_reason_is_stripped(opened: Opener) -> None:
    store = opened(*people())
    with pytest.raises(RodokmenError) as err:
        say(store, IdentificationState.ACCEPTED, reason="   ")
    assert err.value.code == "missing_reason"
    say(store, IdentificationState.ACCEPTED, reason="  zápis \n")
    assert pair(store)[0].reason == "zápis"


def test_unknown_and_merged_ids_point_the_way(opened: Opener) -> None:
    store = opened(*people())
    with store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0099"), new=(P,)))
    hints: list[str] = []
    for who in (PersonId("os-0098"), PersonId("os-0099")):
        with pytest.raises(RodokmenError) as err:
            say(store, IdentificationState.PROPOSED, who=who)
        assert err.value.code == "not_found" and err.value.hint is not None
        hints.append(err.value.hint)
    assert "rodokmen person find" in hints[0] and "os-0001" in hints[1]


def _accept(root: Path, who: str, barrier: Barrier) -> None:
    with open_store(load_project(root)) as store:
        barrier.wait(10)
        try:
            say(store, IdentificationState.ACCEPTED, who=PersonId(who))
        except RodokmenError as err:
            sys.exit(3 if err.code == "integrity" else 4)


def test_two_processes_accept_one_persona_for_two_persons(opened: Opener) -> None:
    store = opened(*people())
    ctx = get_context("spawn")
    barrier = ctx.Barrier(2)
    procs = [ctx.Process(target=_accept, args=(store.root, who, barrier)) for who in (P, Q)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    assert sorted(p.exitcode or 0 for p in procs) == [0, 3]
    assert [i.state for i in pair(store)] == [IdentificationState.ACCEPTED]


# --- prefer ----------------------------------------------------------------------------------------------------


def born(id: str, year: int, preferred: bool = False, negated: bool = False) -> Entity:
    value = EventValue(date=parse_cs(str(year)))
    return fact(FactKind.BIRTH, id, "os-0001", value=value, preferred=preferred, negated=negated)


def known() -> tuple[Entity, ...]:
    return (person("os-0001"), *evidence_chain("os-0001"))


def flags(store: Store, *ids: str) -> list[bool]:
    return [
        bool(
            store.conn.execute(
                "select preferred from fact where id = ? union all select preferred from parent_child where id = ?",
                (i, i),
            ).fetchone()[0]
        )
        for i in ids
    ]


def test_prefer_decides_a_conflict(opened: Opener) -> None:
    store = opened(*known(), born("tv-000001", 1801, True), born("tv-000002", 1802), born("tv-000003", 1803))
    assert conflicts(store, P)[0].preferred == FactId("tv-000001")
    changed = prefer(store, FactId("tv-000002"), BY, NOW)
    assert changed == (FactId("tv-000001"), FactId("tv-000002"))
    assert flags(store, "tv-000001", "tv-000002", "tv-000003") == [False, True, False]
    assert conflicts(store, P)[0].preferred == FactId("tv-000002")
    assert prefer(store, FactId("tv-000002"), BY, NOW) == ()


def test_prefer_keeps_others_of_a_multiple_kind(opened: Opener) -> None:
    jobs = [
        fact(FactKind.OCCUPATION, "tv-000001", "os-0001", value=AttributeValue(text="mlynář"), preferred=True),
        fact(FactKind.OCCUPATION, "tv-000002", "os-0001", value=AttributeValue(text="kovář")),
    ]
    store = opened(*known(), *jobs)
    assert prefer(store, FactId("tv-000002"), BY, NOW) == (FactId("tv-000002"),)
    assert flags(store, "tv-000001", "tv-000002") == [True, True]


def test_prefer_name_within_its_name_kind(opened: Opener) -> None:
    def name(id: str, surname: str, kind: NameKind, preferred: bool) -> Entity:
        value = NameValue(name=PersonName(kind=kind, given="Jan", surname=surname))
        return fact(FactKind.NAME, id, "os-0001", value=value, preferred=preferred)

    store = opened(
        *known(),
        name("tv-000001", "Novák", NameKind.BIRTH, True),
        name("tv-000002", "Nowak", NameKind.BIRTH, False),
        name("tv-000003", "Dvořáček", NameKind.MARRIED, True),
    )
    prefer(store, FactId("tv-000002"), BY, NOW)
    assert flags(store, "tv-000001", "tv-000002", "tv-000003") == [False, True, True]


def family() -> tuple[Entity, ...]:
    return (
        person("os-0001"),
        *evidence_chain("os-0001"),
        person("os-0002"),
        person("os-0003"),
        person("os-0004", Sex.F),
        person("os-0005"),
        parent_child("vz-000001", "os-0002", "os-0001", preferred=True),
        parent_child("vz-000002", "os-0003", "os-0001"),
        parent_child("vz-000003", "os-0004", "os-0001", preferred=True),
        parent_child("vz-000004", "os-0005", "os-0001", kind=ParentKind.ADOPTIVE, preferred=True),
    )


def test_prefer_parent_within_sex_and_biological(opened: Opener) -> None:
    store = opened(*family())
    changed = prefer(store, RelationshipId("vz-000002"), BY, NOW)
    assert changed == (RelationshipId("vz-000001"), RelationshipId("vz-000002"))
    assert flags(store, "vz-000001", "vz-000002", "vz-000003", "vz-000004") == [False, True, True, True]
    link = store.get_as(ParentChild, RelationshipId("vz-000002"))
    assert link.attribution.changed == NOW


@pytest.mark.parametrize(
    "bad",
    [
        born("tv-000002", 1802, negated=True),
        fact(FactKind.BIRTH, "tv-000002", "os-0001", certainty=Certainty.DISPROVED),
        parent_child("vz-000001", "os-0002", "os-0001", certainty=Certainty.DISPROVED),
    ],
)
def test_prefer_refuses_what_does_not_hold(opened: Opener, bad: Entity) -> None:
    store = opened(*known(), person("os-0002"), bad)
    key = entity_key(bad)
    with pytest.raises(RodokmenError) as err:
        prefer(store, FactId(key) if key.startswith("tv") else RelationshipId(key), BY, NOW)
    assert err.value.code == "not_preferable"


def test_prefer_refuses_a_couple(opened: Opener) -> None:
    store = opened(*known(), person("os-0002", Sex.F), couple("vz-000009", "os-0001", "os-0002"))
    with pytest.raises(RodokmenError) as err:
        prefer(store, RelationshipId("vz-000009"), BY, NOW)
    assert err.value.code == "wrong_kind"


# --- candidates --propose ----------------------------------------------------------------------------------------


def bearer(id: str, given: str) -> tuple[Entity, ...]:
    value = NameValue(name=PersonName(given=given, surname="Testovský"))
    name = fact(FactKind.NAME, f"tv-{PersonId(id).number:06d}", id, value=value, preferred=True)
    born = fact(
        FactKind.BIRTH,
        f"tv-{PersonId(id).number + 100:06d}",
        id,
        value=EventValue(date=parse_cs("1800")),
        preferred=True,
    )
    return (person(id), *evidence_chain(id), name, born)


def child_born_1800() -> tuple[Entity, ...]:
    return tuple(evolve(e, date=parse_cs("1800")) if isinstance(e, Record) else e for e in loose())


def test_propose_writes_strong_candidates_once(opened: Opener) -> None:
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan"), *bearer("os-0002", "Josef"))
    result = propose_candidates(store, PERSONA, BY, NOW)
    candidates, proposed = result.candidates, result.proposed
    assert [(c.person.id, c.score >= PROPOSE_MIN) for c in candidates] == [(P, True), (Q, False)]
    (only,) = pair(store)
    assert proposed == (only.id,)
    assert (only.person, only.state, only.certainty) == (P, IdentificationState.PROPOSED, Certainty.PROBABLE)
    assert only.reason == "kandidát: " + ", ".join(candidates[0].reasons)
    assert propose_candidates(store, PERSONA, BY, NOW).proposed == ()
    assert len(pair(store)) == 1


def test_propose_leaves_a_rejected_pair_alone(opened: Opener) -> None:
    no = identification("zt-9001", PERSONA, P, IdentificationState.REJECTED)
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan"), no)
    before = stored(store)
    assert propose_candidates(store, PERSONA, BY, NOW).proposed == ()
    assert [i.id for i in pair(store)] == [ZT] and stored(store) == before


def test_propose_skips_an_identified_persona(opened: Opener) -> None:
    yes = identification("zt-9001", PERSONA, Q)
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan"), person("os-0002"), yes)
    result = propose_candidates(store, PERSONA, BY, NOW)
    assert (result.already_accepted, result.proposed) == (Q, ())
    assert [c.person.id for c in result.candidates] == [P] and len(pair(store)) == 1


# --- the commands -------------------------------------------------------------------------------------------------


def run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], root: Path, *argv: str) -> tuple[int, str]:
    monkeypatch.chdir(root)
    with pytest.raises(SystemExit) as exit_:
        main(list(argv))
    code = exit_.value.code
    assert isinstance(code, int)
    return code, capsys.readouterr().out


def test_cli_identify_and_decide(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = opened(*people())
    with store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0099"), new=(P,)))
    cli = (monkeypatch, capsys, store.root)
    code, out = run(*cli, "identify", PERSONA, "os-0099", "--propose", "--reason", "shoda", "--by", "user")
    first = json.loads(out)
    assert (code, first["person"], first["state"], first["redirected_from"]) == (0, P, "proposed", "os-0099")
    assert pair(store)[0].attribution.by == Agent("user")
    code, out = run(*cli, "--text", "identify", first["id"], "--accept")
    assert code == 0 and "přijaté" in out and pair(store)[0].state is IdentificationState.ACCEPTED
    code, out = run(*cli, "identify", first["id"], "--reject", "--reason", "omyl")
    assert json.loads(out)["state"] == "rejected" and pair(store)[0].reason == "omyl"
    code, out = run(*cli, "identify", PERSONA, Q, "--certainty", "documented", "--reason", "zápis")
    assert (json.loads(out)["state"], json.loads(out)["certainty"]) == ("accepted", "documented")


@pytest.mark.parametrize(
    "argv",
    [
        ("identify", "zt-9001"),
        ("identify", "zt-9001", "--propose"),
        ("identify", "zt-9001", "--accept", "--certainty", "documented"),
        ("identify", "zt-9001", "os-0001", "--accept"),
        ("identify", "vy-009001", "os-0001", "--propose", "--reject"),
        ("identify", "vy-009001"),
    ],
)
def test_cli_identify_usage(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: tuple[str, ...]
) -> None:
    store = opened(*people(), identification("zt-9001", PERSONA, P, IdentificationState.PROPOSED))
    code, out = run(monkeypatch, capsys, store.root, *argv)
    assert (code, json.loads(out)["error"]) == (2, "usage")


def test_cli_prefer_and_propose(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan"))
    cli = (monkeypatch, capsys, store.root)
    code, out = run(*cli, "persona", "candidates", PERSONA, "--propose")
    assert code == 0 and len(json.loads(out)["proposed"]) == 1
    code, out = run(*cli, "prefer", "tv-000101")
    assert (code, json.loads(out)["changed"]) == (0, [])
    code, out = run(*cli, "--text", "prefer", "tv-000101")
    assert "už byl preferovaný" in out


def test_cli_keeps_the_stored_certainty(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sure = decided(IdentificationState.PROPOSED, certainty=Certainty.DOCUMENTED)
    store = opened(*people(), sure)
    cli = (monkeypatch, capsys, store.root)
    code, out = run(*cli, "identify", PERSONA, P)
    assert (code, json.loads(out)["state"], json.loads(out)["certainty"]) == (0, "accepted", "documented")
    code, out = run(*cli, "identify", PERSONA, Q, "--propose", "--reason", "shoda")
    assert (code, json.loads(out)["certainty"]) == (0, "probable")


def test_cli_reports_every_redirect(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = opened(*people(), decided(IdentificationState.PROPOSED))
    with store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonaId("vy-009099"), new=(PERSONA,)))
        tx.add_redirect(IdRedirect(old=IdentificationId("zt-9099"), new=(ZT,)))
    cli = (monkeypatch, capsys, store.root)
    code, out = run(*cli, "identify", "vy-009099", P)
    assert (code, json.loads(out)["persona_redirected_from"]) == (0, "vy-009099")
    code, out = run(*cli, "--text", "identify", "zt-9099", "--reject", "--reason", "omyl")
    assert code == 0 and "zt-9099 je dnes zt-9001" in out


def test_cli_propose_says_why_nothing_was_proposed(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    yes = identification("zt-9001", PERSONA, Q)
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan"), person("os-0002"), yes)
    cli = (monkeypatch, capsys, store.root)
    code, out = run(*cli, "persona", "candidates", PERSONA, "--propose")
    assert (code, json.loads(out)["already_accepted"], json.loads(out)["proposed"]) == (0, "os-0002", [])
    code, out = run(*cli, "--text", "persona", "candidates", PERSONA, "--propose")
    assert "Nic nenavrženo" in out and "os-0002" in out


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (("identify", "os-0001", "os-0002"), "wrong_kind"),
        (("identify", "vy-009001", "vy-009001"), "wrong_kind"),
        (("identify", "os-0001", "--accept"), "wrong_kind"),
        (("identify", "vy-009001", "os-0098"), "not_found"),
        (("identify", "vy-000098", "os-0001"), "not_found"),
        (("identify", "zt-0098", "--accept"), "not_found"),
        (("prefer", "tv-000098"), "not_found"),
        (("prefer", "os-0001"), "wrong_kind"),
    ],
)
def test_cli_wrong_and_unknown_ids(
    opened: Opener,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: tuple[str, ...],
    error: str,
) -> None:
    store = opened(*people())
    code, out = run(monkeypatch, capsys, store.root, *argv)
    found = json.loads(out)
    assert (code, found["error"]) == (2, error)
    assert "zkontroluj ID" not in found["hint"]


# --- turning a decision around -----------------------------------------------------------------------------------

ACCEPTED, REJECTED = IdentificationState.ACCEPTED, IdentificationState.REJECTED
FLIPS = [(REJECTED, ACCEPTED, "zamítnuté"), (ACCEPTED, REJECTED, "přijaté")]


@pytest.mark.parametrize(("old", "new", "called"), FLIPS)
@pytest.mark.parametrize("reason", [None, "  ", "shoda jména a místa"])  # the last one is the old reason
def test_a_flip_needs_a_new_reason(
    opened: Opener, old: IdentificationState, new: IdentificationState, called: str, reason: str | None
) -> None:
    store = opened(*people(), decided(old))
    before = stored(store)
    calls: tuple[Callable[[], object], ...] = (
        lambda: identify(store, PERSONA, P, new, Certainty.PROBABLE, reason, BY, LATER),
        lambda: set_identification_state(store, ZT, new, reason, BY, LATER),
    )
    for call in calls:
        with pytest.raises(RodokmenError) as err:
            call()
        assert err.value.code == "missing_reason"
        assert called in err.value.message and "shoda jména a místa" in err.value.message
    assert stored(store) == before


@pytest.mark.parametrize(("old", "new", "called"), FLIPS)
def test_a_flip_with_a_new_reason(
    opened: Opener, old: IdentificationState, new: IdentificationState, called: str
) -> None:
    store = opened(*people(), decided(old))
    set_identification_state(store, ZT, new, "nový pramen", BY, LATER)
    (found,) = pair(store)
    assert (found.state, found.reason) == (new, "nový pramen")


@pytest.mark.parametrize("new", [ACCEPTED, REJECTED])
def test_a_proposal_is_decided_without_a_reason(opened: Opener, new: IdentificationState) -> None:
    store = opened(*people(), decided(IdentificationState.PROPOSED))
    set_identification_state(store, ZT, new, None, BY, LATER)
    (found,) = pair(store)
    assert (found.state, found.reason) == (new, "shoda jména a místa")


@pytest.mark.parametrize("extra", [(), ("--reason", "nový pramen")])
def test_cli_plain_form_does_not_accept_a_rejected_pair(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], extra: tuple[str, ...]
) -> None:
    store = opened(*people(), decided(REJECTED))
    before = stored(store)
    code, out = run(monkeypatch, capsys, store.root, "identify", PERSONA, P, *extra)
    found = json.loads(out)
    assert (code, found["error"]) == (2, "already_decided")
    assert "shoda jména a místa" in found["message"]
    assert found["hint"] == 'rodokmen identify vy-009001 os-0001 --accept --reason "…"'
    assert stored(store) == before


@pytest.mark.parametrize("first", [("zt-9001",), ("vy-009001", "os-0001")])
def test_cli_shows_what_a_flip_replaced(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], first: tuple[str, ...]
) -> None:
    store = opened(*people(), decided(REJECTED))
    cli = (monkeypatch, capsys, store.root)
    code, out = run(*cli, "identify", *first, "--accept", "--reason", "nový pramen")
    found = json.loads(out)
    assert (code, found["state"]) == (0, "accepted")
    assert (found["previous_state"], found["previous_reason"]) == ("rejected", "shoda jména a místa")
    code, out = run(*cli, "identify", *first, "--accept")  # a repeat replaces nothing
    assert (json.loads(out)["previous_state"], json.loads(out)["previous_reason"]) == (None, None)
    code, out = run(*cli, "--text", "identify", *first, "--reject", "--reason", "omyl")
    assert code == 0 and "Dříve přijaté: „nový pramen“" in out


# --- what `persona candidates` says about existing identifications ------------------------------------------------


def candidates(cli: tuple[pytest.MonkeyPatch, pytest.CaptureFixture[str], Path], *argv: str) -> dict[str, Any]:
    code, out = run(*cli, "persona", "candidates", PERSONA, *argv)
    assert code == 0
    return json.loads(out)


@pytest.mark.parametrize("state", list(IdentificationState))
def test_cli_candidates_list_what_is_known(
    opened: Opener,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state: IdentificationState,
) -> None:
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan"), decided(state))
    cli = (monkeypatch, capsys, store.root)
    out = candidates(cli)
    (known,) = out["identifications"]["items"]
    assert (known["id"], known["person"]["id"], known["state"]) == (ZT, P, state.value)
    assert out["already_accepted"] == (P if state is ACCEPTED else None)
    assert out["not_proposed"] is None  # nobody asked for proposals
    text = run(*cli, "--text", "persona", "candidates", PERSONA)[1]
    assert f"{ZT} {P}" in text and label(state) in text and "nenavrženo" not in text


@pytest.mark.parametrize(
    ("known", "said"),
    [
        (IdentificationState.PROPOSED, "už navržené"),
        (IdentificationState.REJECTED, "zamítnuté"),
        (IdentificationState.ACCEPTED, "už je přijatá u os-0001"),
        (None, f"aspoň {PROPOSE_MIN} bodů"),
    ],
)
def test_cli_propose_says_why_not(
    opened: Opener,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    known: IdentificationState | None,
    said: str,
) -> None:
    others = [decided(known)] if known else []
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan" if known else "Josef"), *others)
    cli = (monkeypatch, capsys, store.root)
    out = candidates(cli, "--propose")
    assert out["proposed"] == [] and said in out["not_proposed"] and (known is None or P in out["not_proposed"])
    text = run(*cli, "--text", "persona", "candidates", PERSONA, "--propose")[1]
    assert f"Nic nenavrženo: {out['not_proposed']}" in text


def test_cli_proposals_need_no_excuse(
    opened: Opener, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = opened(*child_born_1800(), *bearer("os-0001", "Jan"))
    out = candidates((monkeypatch, capsys, store.root), "--propose")
    assert len(out["proposed"]) == 1 and out["not_proposed"] is None


@pytest.mark.parametrize("command", ["identify", "prefer"])
def test_help_says_when_by_does_not_apply(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main([command, "--help"])
    assert "autor zůstává" in " ".join(capsys.readouterr().out.replace("│", " ").split())


def test_running_search_under_its_old_id_is_noted(opened: Opener) -> None:
    store = opened(*people(), search("hl-0001"))
    with store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=SearchId("hl-0099"), new=(SearchId("hl-0001"),)))
    set_current_search(store.root, SearchId("hl-0099"))
    say(store, IdentificationState.PROPOSED)
    assert pair(store)[0].search == "hl-0001"


# --- what a turned decision leaves behind ----------------------------------------------------------------------


def argued(state: IdentificationState) -> tuple[Entity, ...]:
    """An identification decided with a reasoning and a kind of evidence."""
    why = Reasoning(
        id=ReasoningId("uv-0001"),
        kind=ReasoningKind.IDENTIFICATION,
        state=ReasoningState.VALID,
        text="Úvaha",
        attribution=attr(),
    )
    return (why, decided(state, reasoning="uv-0001", evidence_kind=EvidenceKind.DIRECT))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (IdentificationState.ACCEPTED, IdentificationState.REJECTED),
        (IdentificationState.REJECTED, IdentificationState.ACCEPTED),
    ],
)
def test_a_turned_decision_drops_the_old_reasoning_and_says_so(
    opened: Opener, old: IdentificationState, new: IdentificationState
) -> None:
    store = opened(*people(), *argued(old))
    out = run_identify(store.root, "zt-9001", None, (new,), None, "jiné datum", "claude")
    (found,) = pair(store)
    assert (found.state, found.reasoning, found.evidence_kind) == (new, None, None)
    assert (out.previous_reasoning, out.previous_evidence_kind) == ("uv-0001", EvidenceKind.DIRECT)
    assert "uv-0001" in out.as_text() and "rodokmen edit zt-9001" in out.as_text()


def test_a_turned_decision_drops_the_reasoning_of_its_attribution(opened: Opener) -> None:
    """`superseded_basis` reads it too."""
    why, old = argued(IdentificationState.ACCEPTED)
    old = evolve(old, reasoning=None, attribution=evolve(attr(), reasoning="uv-0001"))
    store = opened(*people(), why, old)
    out = run_identify(store.root, "zt-9001", None, (IdentificationState.REJECTED,), None, "jiné datum", "claude")
    (found,) = pair(store)
    assert found.attribution.reasoning is None
    assert out.previous_reasoning == "uv-0001"


def test_accepting_a_proposal_keeps_its_reasoning(opened: Opener) -> None:
    store = opened(*people(), *argued(IdentificationState.PROPOSED))
    out = run_identify(store.root, "zt-9001", None, (IdentificationState.ACCEPTED,), None, None, "claude")
    (found,) = pair(store)
    assert (found.reasoning, found.evidence_kind) == ("uv-0001", EvidenceKind.DIRECT)
    assert out.previous_reasoning is None and "uv-0001" not in out.as_text()
