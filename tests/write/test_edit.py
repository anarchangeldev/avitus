"""Updates of existing entities and `rodokmen edit`, on invented data."""

import json
import multiprocessing
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier
from pathlib import Path
from typing import cast

import pytest
from pydantic import JsonValue
from typer.testing import CliRunner, Result

from rodokmen import clock
from rodokmen.cli import app
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import EventFact, Identification, Person
from rodokmen.model.enums import (
    Certainty,
    IdentificationState,
    LeadState,
    MediaKind,
    ReasoningKind,
    ReasoningState,
    SearchResult,
    Sex,
    SiteTextKey,
    Thoroughness,
)
from rodokmen.model.family import SiteText
from rodokmen.model.ids import (
    Agent,
    EntityId,
    FactId,
    IdentificationId,
    LeadId,
    MediaId,
    PersonId,
    ReasoningId,
    SearchId,
)
from rodokmen.model.kinds import Entity, EntityKind, decode_entity, encode_entity, kind_of
from rodokmen.model.lists import IdRedirect
from rodokmen.model.research import Lead, Reasoning, Search
from rodokmen.project import Project, load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.storage.store import Store, Transaction, id_hint
from rodokmen.write.edit import Update, apply_update
from rodokmen.write.media import media_facts
from tests.factories import (
    attr,
    birth,
    evidence_chain,
    identification,
    lead,
    person,
    persona,
    record,
    search,
    source,
)
from tests.project import make_project, open_store

NOW = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)
USER = Agent("user")


def update(project: Project, *updates: Update) -> Entity:
    """Apply the updates in one transaction and return the last entity as read back from its file."""
    with open_store(project) as store:
        with store.transaction() as tx:
            for u in updates:
                apply_update(tx, u, USER, NOW)
        last = updates[-1].id
        assert not isinstance(last, SiteTextKey)
        return store.get(last)


def refused(project: Project, u: Update) -> RodokmenError:
    """The error of an update that must leave every file as it was."""
    before = files(project)
    with pytest.raises(RodokmenError) as e:
        update(project, u)
    assert files(project) == before
    return e.value


def files(project: Project) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in (project.root / "data").rglob("*.json")}


def coverage(frames: str) -> JsonValue:
    return {"source": "zd-0001", "frames": frames, "thoroughness": "orientation"}


# --- apply_update ----------------------------------------------------------------------------------------------


def test_set_changes_the_field_and_the_time_only(tmp_path: Path) -> None:
    old = lead("st-0001")
    new = update(make_project(tmp_path, old), Update(id=LeadId("st-0001"), set={"state": "confirmed"}))
    assert new == evolve(old, state=LeadState.CONFIRMED, attribution=evolve(old.attribution, changed=NOW))
    assert new.attribution.by == Agent("claude")  # the author stays


def test_append_adds_coverage_at_the_end(tmp_path: Path) -> None:
    project = make_project(tmp_path, source("zd-0001"), search("hl-0001", with_evidence=True))
    new = update(project, Update(id=SearchId("hl-0001"), append={"coverage": (coverage("1-5"), coverage("6-9"))}))
    assert isinstance(new, Search)
    assert [c.frames for c in new.coverage] == [None, "1-5", "6-9"]
    assert new.coverage[0].thoroughness is Thoroughness.WITH_EVIDENCE


def test_append_to_a_set_field_sorts_and_drops_duplicates(tmp_path: Path) -> None:
    people = [person(f"os-000{n}") for n in (1, 2, 3)]
    project = make_project(tmp_path, *people, lead("st-0001", about=("os-0002",)))
    new = update(project, Update(id=LeadId("st-0001"), append={"about": ("os-0003", "os-0001", "os-0002")}))
    assert isinstance(new, Lead) and new.about == ("os-0001", "os-0002", "os-0003")


def test_unset_returns_the_default(tmp_path: Path) -> None:
    old = evolve(lead("st-0001"), priority=3, items=({"text": "položka"},))
    new = update(make_project(tmp_path, old), Update(id=LeadId("st-0001"), unset=("priority", "items")))
    assert isinstance(new, Lead) and new.priority is None and new.items == ()


def test_values_from_json_equal_the_file(tmp_path: Path) -> None:
    """The returned entity has typed values (enums, dates), the same as the reader of the file gets."""
    project = make_project(tmp_path, source("zd-0001"), search("hl-0001"))
    values: dict[str, JsonValue] = {"ended": "2026-03-04", "result": "not_found", "finding": "Nic."}
    with open_store(project) as store, store.transaction() as tx:
        new = apply_update(
            tx, Update(id=SearchId("hl-0001"), set=values, append={"coverage": (coverage("1"),)}), USER, NOW
        )
    assert isinstance(new, Search) and new.result is SearchResult.NOT_FOUND
    assert decode_entity(kind_of(new), encode_entity(new)) == new


def test_second_update_in_a_transaction_builds_on_the_first(tmp_path: Path) -> None:
    project = make_project(tmp_path, source("zd-0001"), search("hl-0001"))
    first, second = (Update(id=SearchId("hl-0001"), append={"coverage": (coverage(f),)}) for f in ("1", "2"))
    new = update(project, first, second)
    assert isinstance(new, Search) and [c.frames for c in new.coverage] == ["1", "2"]


@pytest.mark.parametrize(
    ("changes", "field", "reason"),
    [
        ({"set": {"id": "st-0002"}}, "id", "měnit nejde"),
        ({"set": {"attribution": {"by": "user"}}}, "attribution", "měnit nejde"),
        ({"unset": ["attribution"]}, "attribution", "měnit nejde"),
        ({"set": {"stat": "new"}}, "stat", "neznámé pole"),
        ({"append": {"stat": ["new"]}}, "stat", "neznámé pole"),
        ({"unset": ["stat"]}, "stat", "neznámé pole"),
        ({"append": {"title": ["x"]}}, "title", "není seznam"),
        ({"append": {"justification": ["x"]}}, "justification", "není seznam"),
        ({"unset": ["title"]}, "title", "povinné pole"),
        ({"set": {"items": []}, "append": {"items": [{"text": "x"}]}}, "items", "víckrát"),
        ({}, "(celek)", "nic nemění"),
    ],
)
def test_bad_update_names_entity_field_and_reason(
    tmp_path: Path, changes: dict[str, JsonValue], field: str, reason: str
) -> None:
    project = make_project(tmp_path, lead("st-0001"))
    err = refused(project, Update.model_validate({"id": "st-0001", **changes}))
    assert err.code == "bad_update"
    assert err.message.startswith(f"st-0001: {field}: ") and reason in err.message


def test_all_problems_are_reported_at_once(tmp_path: Path) -> None:
    err = refused(make_project(tmp_path, lead("st-0001")), Update(id=LeadId("st-0001"), set={"x": 1}, unset=("title",)))
    assert "x: neznámé pole" in err.message and "title: povinné pole" in err.message


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"state": "nonsense"}, "state"),
        ({"title": None}, "title"),
        ({"title": "{os-1}"}, "title"),  # our own validator: a broken mark
        ({"items": [{"note": "bez textu"}]}, "items.0.text"),
    ],
)
def test_invalid_value_is_bad_update(tmp_path: Path, values: dict[str, JsonValue], field: str) -> None:
    err = refused(make_project(tmp_path, lead("st-0001")), Update(id=LeadId("st-0001"), set=values))
    assert err.code == "bad_update"
    assert err.message.startswith(f"st-0001: {field}: ")


def test_invalid_appended_value_is_named_as_sent(tmp_path: Path) -> None:
    """The position in the sent list, not in the list joined with the coverage the search already has."""
    project = make_project(tmp_path, source("zd-0001"), search("hl-0001", with_evidence=True))
    bad: JsonValue = {"source": "zd-0001", "thoroughness": "nonsense"}
    for values, position in (((bad,), 0), ((coverage("1"), bad), 1)):
        err = refused(project, Update(id=SearchId("hl-0001"), append={"coverage": values}))
        assert err.code == "bad_update"
        assert err.message.startswith(f"hl-0001: append.coverage.{position}.thoroughness: ")


@pytest.mark.parametrize(
    "changes",
    [
        {"set": {"title": "Stopa"}},
        {"append": {"about": ["os-0001"]}},  # a set field that has it already
        {"append": {"items": []}},
        {"unset": ["priority"]},
    ],
)
def test_update_that_changes_nothing_is_not_written(tmp_path: Path, changes: dict[str, JsonValue]) -> None:
    project = make_project(tmp_path, person("os-0001"), lead("st-0001", about=("os-0001",)))
    before = files(project)
    with open_store(project) as store:
        with store.transaction() as tx:
            e = apply_update(tx, Update.model_validate({"id": "st-0001", **changes}), USER, NOW)
        assert tx.result.written == ()
        assert e == store.get(LeadId("st-0001")) and e.attribution.changed is None
    assert files(project) == before


def test_other_time_zone_of_the_same_moment_is_a_change(tmp_path: Path) -> None:
    old = evolve(search("hl-0001"), started=NOW)
    new = update(make_project(tmp_path, old), Update(id=SearchId("hl-0001"), set={"started": "2026-03-04T13:00+01:00"}))
    assert new.attribution.changed == NOW and b"13:00:00+01:00" in encode_entity(new)


def test_broken_integrity_changes_no_file(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        person("os-0001"),
        *evidence_chain("os-0001"),
        birth("tv-000001", "os-0001", preferred=True),
        birth("tv-000002", "os-0001"),
    )
    assert refused(project, Update(id=FactId("tv-000002"), set={"preferred": True})).code == "integrity"


def test_missing_entity(tmp_path: Path) -> None:
    err = refused(make_project(tmp_path), Update(id=LeadId("st-0009"), set={"title": "x"}))
    assert err.code == "not_found" and "st-0009" in err.message


@pytest.mark.parametrize(("new", "said"), [(("os-0001",), "os-0001"), ((), "bez náhrady")])
def test_redirected_id_is_not_followed(tmp_path: Path, new: tuple[str, ...], said: str) -> None:
    project = make_project(tmp_path, person("os-0001"))
    targets = tuple(PersonId(n) for n in new)
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0002"), new=targets))
    err = refused(project, Update(id=PersonId("os-0002"), set={"sex": "F"}))
    assert err.code == "redirected_id" and "os-0002" in err.message and said in err.message


def test_a_second_merge_is_accepted_and_followed_to_the_end(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001", Sex.M), person("os-0002", Sex.M))
    with open_store(project) as store:
        with store.transaction() as tx:
            tx.add_redirect(IdRedirect(old=PersonId("os-0009"), new=(PersonId("os-0002"),)))
        with store.transaction() as tx:
            tx.delete(PersonId("os-0002"))
            tx.add_redirect(IdRedirect(old=PersonId("os-0002"), new=(PersonId("os-0001"),)))
        assert resolve_id(store, "os-0009").id == PersonId("os-0001")
    err = refused(project, Update(id=PersonId("os-0009"), set={"display_name": "x"}))
    assert err.code == "redirected_id" and "os-0001" in (err.hint or "")


def test_redirect_added_in_the_same_transaction_counts(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"))
    with open_store(project) as store, pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.delete(PersonId("os-0002"))
        tx.add_redirect(IdRedirect(old=PersonId("os-0002"), new=(PersonId("os-0001"),)))
        apply_update(tx, Update(id=PersonId("os-0002"), set={"sex": "F"}), USER, NOW)
    assert e.value.code == "redirected_id"


def test_redirect_targets_are_named_once(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0003"))
    old, first, second = PersonId("os-0002"), PersonId("os-0001"), PersonId("os-0003")
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=old, new=(first, second)))
        tx.add_redirect(IdRedirect(old=old, new=(first,)))
    err = refused(project, Update(id=old, set={"sex": "F"}))
    assert err.message == "os-0002 je přesměrované na os-0001, os-0003."


def test_existing_entity_wins_over_its_redirect(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"))
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0002"), new=(PersonId("os-0001"),)))
    new = update(project, Update(id=PersonId("os-0002"), set={"sex": "F"}))
    assert isinstance(new, Person) and new.id == "os-0002" and new.sex is Sex.F


# --- two processes (Review Focus 3) ----------------------------------------------------------------------------

_START_S = 60  # a loaded computer: how long the other process may take to start
_OVERLAP_S = 1.5  # how long a reader waits for the other one to read the same state


def _append_coverage(root: Path, frames: str, ready: Barrier, both_read: Barrier, done: "Queue[str]") -> None:
    """Append one coverage; after reading the search, wait until the other process has read it too.

    With the read under the write lock the other one cannot read: the wait times out and the update goes on.
    Were the read outside the lock, both would meet here holding the same old search and one coverage would be
    lost for sure."""
    read = Transaction.get

    def get_and_wait(self: Transaction, id: EntityId) -> Entity:
        e = read(self, id)
        try:
            both_read.wait(timeout=_OVERLAP_S)
        except threading.BrokenBarrierError:
            pass
        else:
            done.put("obě úpravy četly stejný stav")
        return e

    try:
        Transaction.get = get_and_wait
        store = Store.open(load_project(root), lock_timeout_s=_START_S)
        try:
            ready.wait(timeout=_START_S)
            with store.transaction() as tx:
                u = Update(id=SearchId("hl-0001"), append={"coverage": (coverage(frames),)})
                apply_update(tx, u, Agent("claude"), NOW)
        finally:
            store.close()
    except BaseException as exc:
        ready.abort()  # do not leave the other one waiting
        done.put(f"chyba: {exc!r}")
        raise
    done.put("ok")


def test_two_processes_lose_no_coverage(tmp_path: Path) -> None:
    project = make_project(tmp_path, source("zd-0001"), search("hl-0001"))
    ctx = multiprocessing.get_context("spawn")
    ready, both_read = ctx.Barrier(2), ctx.Barrier(2)
    done: Queue[str] = ctx.Queue()
    workers = [
        ctx.Process(target=_append_coverage, args=(project.root, frames, ready, both_read, done))
        for frames in ("1-5", "6-9")
    ]
    try:
        for w in workers:
            w.start()
        results = [done.get(timeout=2 * _START_S) for _ in workers]
        for w in workers:
            w.join(timeout=_START_S)
    finally:
        for w in workers:
            if w.is_alive():
                w.kill()
    assert results == ["ok", "ok"]
    with open_store(project) as store:
        assert {c.frames for c in store.get_as(Search, SearchId("hl-0001")).coverage} == {"1-5", "6-9"}


# --- rodokmen edit ---------------------------------------------------------------------------------------------


@pytest.fixture
def edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Result]:
    """`rodokmen edit …` in a project with the lead st-0001."""
    make_project(tmp_path, lead("st-0001"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(clock, "now", lambda: NOW)

    def run(*args: str, stdin: str = "") -> Result:
        return CliRunner().invoke(app, args, input=stdin)

    return run


def _lead(root: Path) -> Lead:
    with open_store(load_project(root)) as store:
        return store.get_as(Lead, LeadId("st-0001"))


def _intro(root: Path) -> SiteText | None:
    with open_store(load_project(root)) as store:
        return store.site_text(SiteTextKey.INTRO)


def test_edit_writes_a_text_of_the_website(edit: Callable[..., Result], tmp_path: Path) -> None:
    assert edit("edit", "intro", stdin='{"set": {"title": "Odkud jsme"}}').exit_code == 0  # the first one
    r = edit("edit", "intro", stdin='{"append": {"paragraphs": ["Z Dolan."]}}')
    assert r.exit_code == 0 and json.loads(r.stdout)["written"] == ["data/site_text/intro.json"]
    text = _intro(tmp_path)
    assert text is not None and (text.title, text.paragraphs) == ("Odkud jsme", ("Z Dolan.",))
    assert text.attribution.changed == NOW


def test_replace_changes_one_piece_of_a_text(edit: Callable[..., Result], tmp_path: Path) -> None:
    title = _lead(tmp_path).title
    r = edit("edit", "st-0001", stdin=json.dumps({"replace": {"title": [{"old": title[:3], "new": "Nový"}]}}))
    assert r.exit_code == 0, r.output
    assert _lead(tmp_path).title == "Nový" + title[3:]


def test_replace_looks_in_all_paragraphs(edit: Callable[..., Result], tmp_path: Path) -> None:
    paragraphs = ["Z Dolan přišli v roce 1801.", "V Lhotce žil Jan a v Lhotce zemřel."]
    assert edit("edit", "intro", stdin=json.dumps({"set": {"paragraphs": paragraphs}})).exit_code == 0

    def change(old: str) -> Result:
        return edit("edit", "intro", stdin=json.dumps({"replace": {"paragraphs": [{"old": old, "new": "X"}]}}))

    assert change("žil Jan").exit_code == 0
    for old, said in (("Lhotce", "2×"), ("Nikde", "není"), ("", "old"), ("v Lhotce", None)):
        r = change(old)
        assert (r.exit_code == 0) is (said is None), r.output
        assert said is None or said in r.output
    text = _intro(tmp_path)
    assert text is not None and text.paragraphs == (paragraphs[0], "V Lhotce X a X zemřel.")


def test_replace_keeps_the_rules_of_the_other_changes(edit: Callable[..., Result], tmp_path: Path) -> None:
    piece: JsonValue = [{"old": "a", "new": "b"}]
    changes: tuple[JsonValue, ...] = (
        {"set": {"title": "x"}, "replace": {"title": piece}},
        {"replace": {"id": piece}},
        {"replace": {"neznam": piece}},
        {"replace": {"title": []}},
    )
    for change in changes:
        assert "bad_update" in edit("edit", "st-0001", stdin=json.dumps(change)).output


def test_replace_in_a_finding_names_a_new_entity(edit: Callable[..., Result], tmp_path: Path) -> None:
    title = _lead(tmp_path).title
    finding = {
        "drafts": [{"kind": "person", "key": "@jan", "data": {"sex": "M", "life": "deceased"}}],
        "updates": [
            {"id": "st-0001", "set": {"description": "Viz Jan."}},
            {"id": "st-0001", "replace": {"description": [{"old": "Jan", "new": "{@jan}"}]}},
        ],
    }
    r = edit("write", stdin=json.dumps(finding))
    assert r.exit_code == 0, r.output
    lead = _lead(tmp_path)
    assert lead.title == title and lead.description == f"Viz {{{json.loads(r.stdout)['created']['@jan']}}}."


def test_the_key_of_a_website_text_stays(edit: Callable[..., Result], tmp_path: Path) -> None:
    r = edit("edit", "intro", stdin='{"set": {"key": "footer"}}')
    assert r.exit_code != 0 and "bad_update" in r.output
    assert _intro(tmp_path) is None


def test_a_website_text_is_no_draft(edit: Callable[..., Result]) -> None:
    r = edit("write", stdin='{"drafts": [{"kind": "site_text", "data": {"key": "intro"}}]}')
    assert "invalid_draft" in r.output and "rodokmen edit intro" in r.output


@pytest.mark.parametrize("source_args", [(), ("-",)])
def test_edit_reads_stdin(edit: Callable[..., Result], tmp_path: Path, source_args: tuple[str, ...]) -> None:
    r = edit("edit", "st-0001", *source_args, "--by", "user", stdin='{"set": {"title": "Nový název"}}')
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {"id": "st-0001", "written": ["data/lead/st-0001.json"], "note": None}
    changed = _lead(tmp_path)
    assert changed.title == "Nový název" and changed.attribution.changed == NOW


def test_edit_reads_a_file(edit: Callable[..., Result], tmp_path: Path) -> None:
    (tmp_path / "zmena.json").write_text('{"set": {"priority": 2}}', encoding="utf-8")
    r = edit("--text", "edit", "st-0001", "zmena.json")
    assert r.exit_code == 0 and r.stdout == "Upraveno st-0001: data/lead/st-0001.json\n"
    assert _lead(tmp_path).priority == 2


def test_edit_says_when_nothing_changed(edit: Callable[..., Result]) -> None:
    same = '{"set": {"title": "Stopa"}}'
    assert json.loads(edit("edit", "st-0001", stdin=same).stdout) == {"id": "st-0001", "written": [], "note": None}
    assert edit("--text", "edit", "st-0001", stdin=same).stdout == "st-0001 beze změny, nic se nezapsalo\n"


@pytest.mark.parametrize(
    ("args", "stdin", "code", "said"),
    [
        (("st-0001",), '{"set": ', "bad_update", "st-0001: "),
        (("st-0001",), "[]", "bad_update", "st-0001: "),
        (("st-0001",), '{"set": {"title": "a", "title": "b"}}', "bad_update", "'title'"),
        (("st-0001",), '{"set": {"title": "a"}, "set": {"priority": 1}}', "bad_update", "'set'"),
        (("st-0001",), '{"set": {"title": "a\\ud800"}}', "bad_update", "set.title"),
        (("os-12",), "{}", "bad_id", "os-12"),
        (("st-0001",), '{"sett": {}}', "bad_update", "sett"),
        (("st-0001",), '{"append": {"items": "x"}}', "bad_update", "append.items"),
        (("st-0001",), '{"id": "st-0002", "set": {"title": "x"}}', "bad_update", "id: patří do příkazu"),
        (("stopa",), "{}", "bad_id", "stopa"),
        (("st-0001", "chybi.json"), "", "input_unreadable", "chybi.json"),
    ],
)
def test_edit_errors(edit: Callable[..., Result], args: tuple[str, ...], stdin: str, code: str, said: str) -> None:
    r = edit("edit", *args, stdin=stdin)
    assert r.exit_code == 2
    err = json.loads(r.stdout)
    assert err["error"] == code and said in err["message"]


def test_edit_refuses_another_author(edit: Callable[..., Result]) -> None:
    assert edit("edit", "st-0001", "--by", "conversion", stdin="{}").exit_code == 2


@pytest.mark.parametrize(("id", "cls"), [("os-12", PersonId), ("st-1", LeadId)])
def test_edit_bad_id_says_where_ids_of_the_kind_are(edit: Callable[..., Result], id: str, cls: type[EntityId]) -> None:
    assert json.loads(edit("edit", id, stdin="{}").stdout)["hint"] == id_hint(cls)


# --- what an update must not go around ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", [{"set": {"state": "rejected"}}, {"unset": ["state"]}])
def test_the_state_of_an_identification_belongs_to_identify(tmp_path: Path, change: JsonValue) -> None:
    project = make_project(tmp_path, person("os-0001"), *evidence_chain("os-0001"))
    with open_store(project) as store:
        (zt,) = [str(i.id) for i in store.iter(EntityKind.IDENTIFICATION) if isinstance(i, Identification)]
    err = refused(project, Update.model_validate({"id": zt, **cast(dict[str, JsonValue], change)}))
    assert err.code == "already_identified"
    assert err.hint and f"rodokmen identify {zt} --accept|--reject" in err.hint
    changed = update(project, Update(id=IdentificationId(zt), set={"certainty": "documented"}))
    assert isinstance(changed, Identification) and changed.certainty is Certainty.DOCUMENTED


@pytest.mark.parametrize(
    "change", [{"set": {"person": "os-0002"}}, {"set": {"persona": "vy-000099"}}, {"unset": ["person"]}]
)
def test_another_pair_is_another_identification(tmp_path: Path, change: JsonValue) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"), *evidence_chain("os-0001"))
    with open_store(project) as store:
        (zt,) = [str(i.id) for i in store.iter(EntityKind.IDENTIFICATION) if isinstance(i, Identification)]
    err = refused(project, Update.model_validate({"id": zt, **cast(dict[str, JsonValue], change)}))
    assert err.code == "already_identified"
    assert err.hint and f"rodokmen identify {zt} --reject" in err.hint and "rodokmen identify VY OS" in err.hint


@pytest.fixture
def pictured(tmp_path: Path) -> Project:
    """so-000001 is a file on the disk; other files lie around it."""
    root = tmp_path / "media"
    project = make_project(root)
    for rel in ("vyzkum/1.jpg", "vyzkum/2.jpg", "soukrome/3.jpg"):
        (root / rel).parent.mkdir(exist_ok=True)
        (root / rel).write_bytes(rel.encode())
    facts = media_facts(root, Path("vyzkum/1.jpg"))
    media = MediaFile(id=MediaId("so-000001"), kind=MediaKind.SCAN, attribution=attr(), **facts.model_dump())
    with open_store(project) as store, store.transaction() as tx:
        tx.put(media)
    return project


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"sha256": "0" * 64}, "media_mismatch"),
        ({"size": 1}, "media_mismatch"),
        ({"path": "vyzkum/2.jpg"}, "media_mismatch"),
        ({"path": "vyzkum/neni.jpg"}, "bad_path"),
        ({"path": "soukrome/3.jpg"}, "bad_path"),
        ({"path": "Soukrome/3.jpg"}, "bad_path"),
    ],
)
def test_an_updated_media_record_has_to_fit_the_file(
    pictured: Project, change: dict[str, JsonValue], code: str
) -> None:
    assert refused(pictured, Update(id=MediaId("so-000001"), set=change)).code == code


def test_a_path_cannot_be_changed_by_a_piece_either(pictured: Project) -> None:
    change: JsonValue = {"id": "so-000001", "replace": {"path": [{"old": "1.jpg", "new": "2.jpg"}]}}
    assert refused(pictured, Update.model_validate(change)).code == "media_mismatch"


def test_a_media_record_moves_to_another_file_with_its_facts(pictured: Project) -> None:
    facts = media_facts(pictured.root, Path("vyzkum/2.jpg")).model_dump(mode="json")
    changed = update(pictured, Update(id=MediaId("so-000001"), set=facts))
    assert isinstance(changed, MediaFile) and changed.path == "vyzkum/2.jpg"


@pytest.mark.parametrize(("off", "kept"), [("publish", "publish_to_server"), ("publish_to_server", "publish")])
def test_one_publishing_flag_of_a_private_file_can_be_switched_off(pictured: Project, off: str, kept: str) -> None:
    old = MediaFile(
        id=MediaId("so-000002"),
        kind=MediaKind.SCAN,
        attribution=attr(),
        publish=True,
        publish_to_server=True,
        path="soukrome/3.jpg",
        sha256="0" * 64,
        size=1,
        mime="image/jpeg",
    )
    with open_store(pictured) as store, store.transaction() as tx:
        tx.put(old)  # past the gate: it would not let such a record in
    changed = update(pictured, Update(id=old.id, set={off: False}))
    assert isinstance(changed, MediaFile)
    assert not getattr(changed, off) and getattr(changed, kept)


def test_a_private_file_stored_earlier_cannot_be_published(pictured: Project) -> None:
    old = MediaFile(
        id=MediaId("so-000002"),
        kind=MediaKind.SCAN,
        attribution=attr(),
        publish=True,
        path="soukrome/3.jpg",
        sha256="0" * 64,
        size=1,
        mime="image/jpeg",
    )
    with open_store(pictured) as store, store.transaction() as tx:
        tx.put(old)
    for field in ("publish", "publish_to_server"):
        assert refused(pictured, Update(id=old.id, set={field: True, "caption": "x"})).code == "bad_path"
    hidden = update(pictured, Update(id=old.id, set={"publish": False}))
    assert isinstance(hidden, MediaFile) and not hidden.publish


# --- preferred and what does not hold --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "changes"),
    [
        ({"certainty": Certainty.DISPROVED}, {"preferred": True}),
        ({"negated": True}, {"preferred": True}),
        ({"preferred": True}, {"certainty": "disproved"}),
        ({"preferred": True}, {"negated": True}),
    ],
)
def test_a_fact_that_does_not_hold_cannot_be_preferred(
    tmp_path: Path, before: dict[str, object], changes: dict[str, JsonValue]
) -> None:
    fact = evolve(birth("tv-000001", "os-0001"), **before)
    project = make_project(tmp_path, person("os-0001", Sex.M), *evidence_chain("os-0001"), fact)
    err = refused(project, Update(id=FactId("tv-000001"), set=changes))
    assert err.code == "not_preferable" and "tv-000001" in err.message and "preferred" in (err.hint or "")


def test_disproving_a_preferred_fact_takes_the_mark_away_in_the_same_update(tmp_path: Path) -> None:
    project = make_project(
        tmp_path, person("os-0001", Sex.M), *evidence_chain("os-0001"), birth("tv-000001", "os-0001", preferred=True)
    )
    new = update(project, Update(id=FactId("tv-000001"), set={"certainty": "disproved", "preferred": False}))
    assert isinstance(new, EventFact) and (new.certainty, new.preferred) == (Certainty.DISPROVED, False)


def test_an_old_preferred_and_disproved_fact_can_still_be_edited(tmp_path: Path) -> None:
    fact = evolve(birth("tv-000001", "os-0001", preferred=True), certainty=Certainty.DISPROVED)
    project = make_project(tmp_path, person("os-0001", Sex.M), *evidence_chain("os-0001"), fact)
    new = update(project, Update(id=FactId("tv-000001"), set={"description": "poznámka"}))
    assert isinstance(new, EventFact) and new.description == "poznámka"


# --- the reason of an identification ---------------------------------------------------------------------------


def identified(tmp_path: Path, state: IdentificationState, reasoning: str | None = None) -> Project:
    old = identification("zt-0001", "vy-000001", "os-0001", state=state)
    if reasoning is not None:
        old = evolve(old, reasoning=reasoning)
    es = (person("os-0001", Sex.M), *evidence_chain("os-0001", 2), source("zd-0001"), record("ci-000001", "zd-0001"))
    why = Reasoning(
        id=ReasoningId("uv-0001"),
        kind=ReasoningKind.IDENTIFICATION,
        state=ReasoningState.VALID,
        text="Úvaha",
        attribution=attr(),
    )
    return make_project(tmp_path, *es, persona("vy-000001", "ci-000001"), why, old)


ZT = IdentificationId("zt-0001")


@pytest.mark.parametrize("state", list(IdentificationState))
def test_a_blank_reason_is_refused(tmp_path: Path, state: IdentificationState) -> None:
    err = refused(identified(tmp_path, state), Update(id=ZT, set={"reason": "  \n"}))
    assert err.code == "missing_reason" and "zt-0001" in err.message


def test_a_rejection_keeps_its_reason_even_with_a_reasoning(tmp_path: Path) -> None:
    project = identified(tmp_path, IdentificationState.REJECTED, "uv-0001")
    assert refused(project, Update(id=ZT, unset=("reason",))).code == "missing_reason"


def test_an_accepted_one_may_stand_on_its_reasoning_alone(tmp_path: Path) -> None:
    project = identified(tmp_path, IdentificationState.ACCEPTED, "uv-0001")
    new = update(project, Update(id=ZT, unset=("reason",)))
    assert isinstance(new, Identification) and new.reason is None


# --- the reasoning of an attribution ---------------------------------------------------------------------------


def with_reasoning(tmp_path: Path) -> Project:
    why = Reasoning(
        id=ReasoningId("uv-0001"),
        kind=ReasoningKind.DECISION,
        state=ReasoningState.VALID,
        text="Úvaha",
        attribution=attr(),
    )
    return make_project(tmp_path, why, lead("st-0001"))


def test_the_reasoning_of_an_attribution_can_be_set_and_cleared(tmp_path: Path) -> None:
    project = with_reasoning(tmp_path)
    old = lead("st-0001")
    new = update(project, Update(id=LeadId("st-0001"), set={"attribution": {"reasoning": "uv-0001"}}))
    assert new.attribution == evolve(old.attribution, reasoning="uv-0001", changed=NOW)
    new = update(project, Update(id=LeadId("st-0001"), set={"attribution": {"reasoning": None}}))
    assert new.attribution == evolve(old.attribution, changed=NOW)


@pytest.mark.parametrize("value", [{"reasoning": "uv-0001", "by": "user"}, {"at": "2026-01-01"}, {}, "uv-0001", None])
def test_the_rest_of_an_attribution_stays(tmp_path: Path, value: JsonValue) -> None:
    err = refused(with_reasoning(tmp_path), Update(id=LeadId("st-0001"), set={"attribution": value}))
    assert err.code == "bad_update" and "reasoning" in err.message


@pytest.mark.parametrize(("id", "code"), [("uv-0009", "not_found"), ("os-0001", "bad_update")])
def test_the_reasoning_has_to_exist(tmp_path: Path, id: str, code: str) -> None:
    project = with_reasoning(tmp_path)
    assert refused(project, Update(id=LeadId("st-0001"), set={"attribution": {"reasoning": id}})).code == code


# --- one item of a list ----------------------------------------------------------------------------------------


def with_paths(tmp_path: Path) -> Project:
    paths = tuple({"text": text, "mode": "online", "state": "open", "note": "pozn."} for text in ("První", "Druhá"))
    return make_project(tmp_path, evolve(lead("st-0001"), paths=paths))


def one(index: int = 1, text: str = "Druhá", **change: object) -> Update:
    item = {"field": "paths", "index": index, "expect": {"text": text}, **(change or {"set": {"state": "done"}})}
    return Update.model_validate({"id": "st-0001", "change_items": [item]})


def paths_of(entity: Entity) -> list[tuple[str, str, str | None]]:
    assert isinstance(entity, Lead)
    return [(p.text, p.state.value, p.note) for p in entity.paths]


def test_one_item_changes_and_the_others_stay(tmp_path: Path) -> None:
    project = with_paths(tmp_path)
    new = update(project, one(set={"state": "done"}, unset=["note"]))
    assert paths_of(new) == [("První", "open", "pozn."), ("Druhá", "done", None)]
    assert new.attribution.changed == NOW


def test_two_sessions_change_two_paths_and_neither_is_lost(tmp_path: Path) -> None:
    project = with_paths(tmp_path)
    update(project, one(0, "První"))
    new = update(project, one(1, "Druhá"))
    assert [state for _, state, _ in paths_of(new)] == ["done", "done"]


@pytest.mark.parametrize("change", [one(0, "Druhá"), one(1, "První")])
def test_another_item_than_expected_is_not_changed(tmp_path: Path, change: Update) -> None:
    err = refused(with_paths(tmp_path), change)
    assert err.code == "changed_since" and "paths." in err.message and "show st-0001" in (err.hint or "")


@pytest.mark.parametrize(
    ("item", "said"),
    [
        ({"index": 2}, "paths.2"),
        ({"field": "title"}, "title"),
        ({"field": "nic"}, "nic"),
        ({"expect": {"txt": "Druhá"}}, "txt"),
        ({"set": {"state": "nevím"}}, "paths.1.state"),
        ({"set": {"stat": "done"}}, "paths.1.stat"),
        ({"set": {}, "unset": ["text"]}, "paths.1.text"),
        ({"set": {}, "unset": ["nic"]}, "nic"),
        ({"set": {}}, "paths.1"),
    ],
)
def test_a_wrong_item_change(tmp_path: Path, item: dict[str, object], said: str) -> None:
    sent = {"field": "paths", "index": 1, "expect": {"text": "Druhá"}, "set": {"state": "done"}} | item
    err = refused(with_paths(tmp_path), Update.model_validate({"id": "st-0001", "change_items": [sent]}))
    assert err.code == "bad_update" and said in err.message


def test_an_item_and_the_whole_list_at_once_are_refused(tmp_path: Path) -> None:
    project = with_paths(tmp_path)
    assert "paths" in refused(project, evolve(one(), set={"paths": []})).message
    change = evolve(one(), change_items=(*one().change_items, *one().change_items))
    assert "víckrát" in refused(project, change).message


def test_one_item_changes_and_another_is_added_at_once(tmp_path: Path) -> None:
    more = {"text": "Třetí", "mode": "online", "state": "open"}
    new = update(with_paths(tmp_path), evolve(one(), append={"paths": [more]}))
    assert paths_of(new) == [("První", "open", "pozn."), ("Druhá", "done", "pozn."), ("Třetí", "open", None)]


def test_a_wrong_item_added_beside_a_change_is_named_as_sent(tmp_path: Path) -> None:
    err = refused(with_paths(tmp_path), evolve(one(), append={"paths": [{"text": "Třetí", "mode": "nevím"}]}))
    assert "append.paths.0.mode" in err.message


def test_expect_changed(tmp_path: Path) -> None:
    project = with_paths(tmp_path)
    first = evolve(one(0, "První"), expect_changed="never")
    changed = update(project, first).attribution.changed
    assert changed is not None
    late = evolve(one(), expect_changed="never")
    err = refused(project, late)
    assert err.code == "changed_since" and changed.isoformat() in err.message
    assert refused(project, evolve(one(), expect_changed="2020-01-01")).code == "changed_since"
    assert paths_of(update(project, evolve(one(), expect_changed=changed.isoformat())))[1][1] == "done"
