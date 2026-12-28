import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context
from multiprocessing.synchronize import Barrier
from pathlib import Path

import pytest

from rodokmen.cli_run import run_command
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Couple, ParentChild, Person
from rodokmen.model.enums import Certainty, Sex, SiteTextKey
from rodokmen.model.family import Note, SiteText
from rodokmen.model.ids import FactId, NoteId, PersonaId, PersonId, RecordId, RelationshipId
from rodokmen.model.kinds import Entity, EntityKind, encode_entity
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.model.refs import EvidenceRef
from rodokmen.output import Output
from rodokmen.project import Project, init_project, load_project
from rodokmen.storage import journal
from rodokmen.storage import store as store_module
from rodokmen.storage.index import INDEX_PATH
from rodokmen.storage.journal import JOURNAL
from rodokmen.storage.layout import ID_REDIRECTS, OLD_URLS
from rodokmen.storage.lock import LOCK_PATH, write_lock
from rodokmen.storage.store import Store, WriteResult
from tests.crash import crash_on_replace
from tests.factories import (
    attr,
    birth,
    evidence_chain,
    evidence_ref,
    name_fact,
    note,
    parent_child,
    person,
    surname,
    write_entity,
)
from tests.project import make_project, open_store
from tests.rights import can_be_denied


def project_of(root: Path) -> Project:
    return load_project(root)


@pytest.fixture
def store_root(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    init_project(root, "Test")
    return root


@pytest.fixture
def store(store_root: Path) -> Iterator[Store]:
    s = Store.open(project_of(store_root))
    yield s
    s.close()


def seed(root: Path) -> None:
    for e in (person("os-0001"), person("os-0002"), person("os-0003")):
        write_entity(root, e)


def three_changes() -> tuple[Person, ...]:
    return (person("os-0001", Sex.F), person("os-0002", Sex.F), person("os-0003", Sex.U))


def _tmps(root: Path) -> list[Path]:
    return sorted((root / "data").rglob(".*.tmp"))


def test_transaction_writes_all_or_nothing(store: Store) -> None:
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.put(person("os-0001"))
        tx.put(name_fact("tv-000001", "os-0001"))  # evidence on a record that does not exist -> missing_ref
    assert e.value.code == "integrity"
    assert "ci-000001" in e.value.message
    assert e.value.hint is not None
    assert not (store.root / "data/person/os-0001.json").exists()
    assert store.conn.execute("select count(*) from entity").fetchone() == (0,)
    assert store.integrity() == ()


def test_exception_inside_block_writes_nothing(store: Store) -> None:
    with pytest.raises(KeyError), store.transaction() as tx:
        tx.put(person("os-0001"))
        raise KeyError("boom")
    assert not (store.root / "data/person/os-0001.json").exists()


def test_new_ids_in_transaction(store: Store) -> None:
    with store.transaction() as tx:
        pid = tx.new_id(PersonId)
        tx.put(person(pid))
    assert store.get_as(Person, pid).id == pid
    assert tx.result == WriteResult(written=(f"data/person/{pid}.json",), deleted=())
    with store.transaction() as tx:
        assert tx.new_id(PersonId) != pid


def test_put_existing_id_without_new_id(store: Store) -> None:
    """The conversion of plan 3 writes today's IDs."""
    with store.transaction() as tx:
        tx.put(person("os-0042"))
    assert store.get(PersonId("os-0042")) == person("os-0042")
    with store.transaction() as tx:
        assert tx.new_id(PersonId) == PersonId("os-0043")


def test_written_file_is_canonical_and_indexed(store: Store) -> None:
    with store.transaction() as tx:
        tx.put(person("os-0001"))
    path = store.root / "data/person/os-0001.json"
    assert path.read_bytes() == encode_entity(person("os-0001"))
    st = path.stat()
    row = store.conn.execute("select mtime_ns, size from file where path = 'data/person/os-0001.json'").fetchone()
    assert row == (st.st_mtime_ns, st.st_size)
    assert not (store.root / JOURNAL).exists()


def test_reads(store: Store) -> None:
    text = SiteText(key=SiteTextKey.INTRO, title="Úvod", attribution=attr())
    with store.transaction() as tx:
        tx.put(person("os-0002"))
        tx.put(person("os-0001"))
        tx.put(text)
        tx.add_redirect(IdRedirect(old=PersonId("os-0009"), new=(PersonId("os-0001"),)))
        tx.add_old_url(OldUrl(path="/osoba/9", person=PersonId("os-0002")))
    assert tx.result.written == (
        "data/id_redirects.json",
        "data/old_urls.json",
        "data/person/os-0001.json",
        "data/person/os-0002.json",
        "data/site_text/intro.json",
    )
    assert [e.id for e in store.iter(EntityKind.PERSON) if isinstance(e, Person)] == ["os-0001", "os-0002"]
    assert store.site_text(SiteTextKey.INTRO) == text
    assert store.site_text(SiteTextKey.FOOTER) is None
    assert store.redirects() == (IdRedirect(old=PersonId("os-0009"), new=(PersonId("os-0001"),)),)
    assert store.old_urls() == (OldUrl(path="/osoba/9", person=PersonId("os-0002")),)
    with store.transaction() as tx:
        tx.add_old_url(OldUrl(path="/osoba/10", person=PersonId("os-0001")))
    assert len(store.old_urls()) == 2


def test_get_errors(store: Store) -> None:
    with pytest.raises(RodokmenError) as e:
        store.get(PersonId("os-0001"))
    assert e.value.code == "not_found"
    with store.transaction() as tx:
        tx.put(note("po-0001", "text"))
    with pytest.raises(RodokmenError) as e:
        store.get_as(Person, note("po-0001", "x").id)
    assert e.value.code == "wrong_kind"


def test_delete(store: Store) -> None:
    with store.transaction() as tx:
        tx.put(person("os-0001"))
        tx.put(SiteText(key=SiteTextKey.FOOTER, attribution=attr()))
    with store.transaction() as tx:
        tx.delete(PersonId("os-0001"))
        tx.delete(SiteTextKey.FOOTER)
    assert tx.result == WriteResult(written=(), deleted=("data/person/os-0001.json", "data/site_text/footer.json"))
    assert not (store.root / "data/person/os-0001.json").exists()
    assert store.site_text(SiteTextKey.FOOTER) is None
    assert store.conn.execute("select count(*) from file").fetchone() == (0,)
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.delete(PersonId("os-0001"))
    assert e.value.code == "not_found"


def test_delete_referenced_entity_is_integrity_error(store: Store) -> None:
    with store.transaction() as tx:
        tx.put(person("os-0001"))
        tx.put(note("po-0001", "o {os-0001}"))
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.delete(PersonId("os-0001"))
    assert e.value.code == "integrity"
    assert (store.root / "data/person/os-0001.json").exists()


def test_put_then_delete_in_one_transaction_writes_nothing(store: Store) -> None:
    with store.transaction() as tx:
        tx.put(person("os-0001"))
        tx.delete(PersonId("os-0001"))
    assert tx.result == WriteResult(written=(), deleted=())
    assert not (store.root / "data/person/os-0001.json").exists()


def test_switch_twin_kind_in_one_transaction(store: Store) -> None:
    """A `vz` key that is a ParentChild becomes a Couple: delete + put of the same key, other folder."""
    with store.transaction() as tx:
        for e in (person("os-0001"), person("os-0002", Sex.F), *evidence_chain("os-0001")):
            tx.put(e)
        tx.put(parent_child("vz-000001", "os-0001", "os-0002", preferred=True, evidence=(evidence_ref("os-0001"),)))
    couple = Couple(
        id=RelationshipId("vz-000001"),
        partners=(PersonId("os-0001"), PersonId("os-0002")),
        certainty=Certainty.PROBABLE,
        evidence=(EvidenceRef(record=RecordId("ci-000001"), persona=PersonaId("vy-000001")),),
        attribution=attr(),
    )
    with store.transaction() as tx:
        tx.delete(RelationshipId("vz-000001"))
        tx.put(couple)
    assert store.get(RelationshipId("vz-000001")) == couple
    assert store.integrity() == ()
    assert store.conn.execute("select count(*) from parent_child").fetchone() == (0,)


@pytest.mark.parametrize("crash_after", [0, 1, 2])  # renames done before the crash
def test_crash_mid_commit_rolls_forward(store_root: Path, monkeypatch: pytest.MonkeyPatch, crash_after: int) -> None:
    seed(store_root)
    s = Store.open(project_of(store_root))
    crash_on_replace(monkeypatch, after=crash_after)
    with pytest.raises(SystemExit), s.transaction() as tx:
        for e in three_changes():
            tx.put(e)
    monkeypatch.undo()
    s.close()
    assert (store_root / JOURNAL).exists()
    s = Store.open(project_of(store_root))  # recover
    assert all(s.get(e.id) == e for e in three_changes())
    assert not (store_root / JOURNAL).exists()
    assert _tmps(store_root) == []
    assert s.conn.execute("select count(*) from person where sex = 'M'").fetchone() == (0,)
    s.close()


def test_crash_before_journal_leaves_old_state(store_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed(store_root)
    s = Store.open(project_of(store_root))
    real = os.fsync
    calls = 0

    def fsync(fd: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:  # while writing the second temporary file
            raise SystemExit("crash")
        real(fd)

    monkeypatch.setattr(journal.os, "fsync", fsync)
    with pytest.raises(SystemExit), s.transaction() as tx:
        for e in three_changes():
            tx.put(e)
    monkeypatch.undo()
    s.close()
    s = Store.open(project_of(store_root))
    assert all(s.get(PersonId(f"os-000{i}")) == person(f"os-000{i}") for i in (1, 2, 3))
    assert not (store_root / JOURNAL).exists()
    assert _tmps(store_root) == []
    s.close()


def test_open_removes_orphan_tmp(store_root: Path) -> None:
    seed(store_root)
    (store_root / "data/person/.os-0001.json.tmp").write_bytes(b"half")
    Store.open(project_of(store_root)).close()
    assert _tmps(store_root) == []
    assert (store_root / LOCK_PATH).exists()


def test_concurrent_writer_times_out(store_root: Path) -> None:
    lock = store_root / LOCK_PATH
    holder = "import sys,time\nfrom rodokmen.locks import lock\nf=open(sys.argv[1],'a')\nlock(f.fileno())\n"
    holder += "print('ok',flush=True)\ntime.sleep(2)\n"
    s = Store.open(project_of(store_root), lock_timeout_s=0.2)
    proc = subprocess.Popen([sys.executable, "-c", holder, str(lock)], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "ok"
        with pytest.raises(RodokmenError) as e, s.transaction() as tx:
            tx.put(person("os-0001"))
        assert e.value.code == "write_locked"
        assert not (store_root / "data/person/os-0001.json").exists()
    finally:
        proc.kill()
        proc.wait()
        s.close()


def _family(store: Store) -> None:
    """Child os-0003 with a preferred father os-0001 (M) and a preferred mother os-0002 (F)."""
    with store.transaction() as tx:
        for e in (
            person("os-0001"),
            person("os-0002", Sex.F),
            person("os-0003"),
            *evidence_chain("os-0003"),
            parent_child("vz-000001", "os-0001", "os-0003", preferred=True),
            parent_child("vz-000002", "os-0002", "os-0003", preferred=True),
        ):
            tx.put(e)
    assert store.integrity() == ()


def test_rule_triggered_by_other_entity(store: Store) -> None:
    _family(store)
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.put(person("os-0002", Sex.M))  # two preferred biological fathers of os-0003
    assert e.value.code == "integrity"
    assert "vz-000001" in e.value.message and "vz-000002" in e.value.message
    assert store.get_as(Person, PersonId("os-0002")).sex == Sex.F


def test_broken_db_blocks_unrelated_write_allows_fix(store_root: Path) -> None:
    for e in (person("os-0001"), *evidence_chain("os-0001")):
        write_entity(store_root, e)
    write_entity(store_root, birth("tv-000001", "os-0001", preferred=True))  # by hand: two preferred births
    write_entity(store_root, birth("tv-000002", "os-0001", preferred=True))
    s = Store.open(project_of(store_root))
    assert [v.rule for v in s.integrity()] == ["preferred_fact"]
    with pytest.raises(RodokmenError) as e, s.transaction() as tx:
        tx.put(person("os-0009"))
    assert e.value.code == "integrity"
    assert "tv-000001" in e.value.message
    assert not (store_root / "data/person/os-0009.json").exists()
    with s.transaction() as tx:
        tx.put(evolve(birth("tv-000002", "os-0001", preferred=True), preferred=False))
    assert s.integrity() == ()
    s.close()


def test_partial_repair_passes(store_root: Path) -> None:
    """Three preferred births = three pairs; un-preferring one leaves one pair: fewer violations, accepted."""
    for e in (person("os-0001"), *evidence_chain("os-0001")):
        write_entity(store_root, e)
    for i in (1, 2, 3):
        write_entity(store_root, birth(f"tv-00000{i}", "os-0001", preferred=True))
    s = Store.open(project_of(store_root))
    assert len(s.integrity()) == 3
    with s.transaction() as tx:
        tx.put(birth("tv-000003", "os-0001"))
    assert len(s.integrity()) == 1
    s.close()


def test_open_runs_recover_and_refresh(store_root: Path) -> None:
    seed(store_root)
    s = Store.open(project_of(store_root))
    entities: list[Entity] = list(s.iter(EntityKind.PERSON))
    assert len(entities) == 3
    s.close()


def _couple(id: str) -> Couple:
    return Couple(
        id=RelationshipId(id),
        partners=(PersonId("os-0001"), PersonId("os-0002")),
        certainty=Certainty.PROBABLE,
        evidence=(EvidenceRef(record=RecordId("ci-000001"), persona=PersonaId("vy-000001")),),
        attribution=attr(),
    )


def _couple_base(store: Store) -> None:
    with store.transaction() as tx:
        for e in (person("os-0001"), person("os-0002", Sex.F), *evidence_chain("os-0001")):
            tx.put(e)


@pytest.mark.parametrize("couple_first", [True, False])
def test_two_pending_twins_rejected(store: Store, couple_first: bool) -> None:
    _couple_base(store)
    pair: list[Entity] = [_couple("vz-000001"), parent_child("vz-000001", "os-0001", "os-0002", preferred=True)]
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        for x in pair if couple_first else reversed(pair):
            tx.put(x)
    assert e.value.code == "integrity"
    assert "duplicate_id" in e.value.message and "vz-000001" in e.value.message
    assert not (store.root / "data/couple/vz-000001.json").exists()
    assert not (store.root / "data/parent_child/vz-000001.json").exists()
    assert store.integrity() == ()


def test_twin_of_existing_file_rejected(store: Store) -> None:
    _couple_base(store)
    with store.transaction() as tx:
        tx.put(_couple("vz-000001"))
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.put(parent_child("vz-000001", "os-0001", "os-0002", preferred=True))
    assert e.value.code == "integrity"
    assert "duplicate_id" in e.value.message
    assert not (store.root / "data/parent_child/vz-000001.json").exists()
    assert store.get(RelationshipId("vz-000001")) == _couple("vz-000001")


def test_crash_before_index_commit_with_same_stamp(store_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Files renamed, SQLite never committed, and the new files keep the old (mtime, size) – as on a file system
    with coarse mtime. The journal survives until the index commits, so the next open re-reads them."""
    seed(store_root)
    s = Store.open(project_of(store_root))
    stamps = {p: (store_root / p).stat() for p in ("data/person/os-0001.json", "data/person/os-0002.json")}

    def crash(*args: object) -> None:
        raise SystemExit("crash")

    monkeypatch.setattr(store_module, "record_file", crash)
    with pytest.raises(SystemExit), s.transaction() as tx:
        tx.put(person("os-0001", Sex.F))  # same size as sex M
        tx.delete(PersonId("os-0003"))
    monkeypatch.undo()
    s.close()
    for p, st in stamps.items():
        os.utime(store_root / p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert (store_root / "data/person/os-0001.json").stat().st_size == stamps["data/person/os-0001.json"].st_size
    assert (store_root / JOURNAL).exists()
    s = Store.open(project_of(store_root))
    assert s.conn.execute("select id, sex from person order by id").fetchall() == [("os-0001", "F"), ("os-0002", "M")]
    assert not (store_root / JOURNAL).exists()
    s.close()


def test_new_id_skips_ids_put_in_the_same_transaction(store: Store) -> None:
    with store.transaction() as tx:
        tx.put(person("os-0001"))
    with store.transaction() as tx:
        tx.put(person("os-0002", Sex.F))  # explicit ID above the counter, still pending
        pid = tx.new_id(PersonId)
        tx.put(person(pid))
    assert pid == PersonId("os-0003")
    assert store.get_as(Person, PersonId("os-0002")).sex == Sex.F
    assert store.get_as(Person, pid).sex == Sex.M


def test_index_floor_read_once_per_transaction(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = store_module.index_floor

    def counting(conn: object) -> object:
        calls.append(1)
        return real(store.conn)

    monkeypatch.setattr(store_module, "index_floor", counting)
    with store.transaction() as tx:
        ids = [tx.new_id(PersonId) for _ in range(3)]
        for i in ids:
            tx.put(person(i))
    assert len(calls) == 1
    assert len(set(ids)) == 3


def test_get_unreadable_file_is_invalid_file(store_root: Path) -> None:
    if not can_be_denied():
        pytest.skip("this user reads any file")
    seed(store_root)
    s = Store.open(project_of(store_root))
    target = store_root / "data/person/os-0001.json"
    target.chmod(0)
    try:
        with pytest.raises(RodokmenError) as e:
            s.get(PersonId("os-0001"))
    finally:
        target.chmod(0o644)
        s.close()
    assert e.value.code == "invalid_file"
    assert "data/person/os-0001.json" in e.value.message


def test_recover_invalidates_stamps_before_clearing_journal(store_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A crash right after the journal is cleared must not leave a stale stamp that hides the new content."""
    seed(store_root)
    s = Store.open(project_of(store_root))

    def crash(*args: object) -> None:
        raise SystemExit("crash")

    monkeypatch.setattr(store_module, "record_file", crash)
    with pytest.raises(SystemExit), s.transaction() as tx:
        tx.put(person("os-0001", Sex.F))
    monkeypatch.undo()
    s.close()
    assert (store_root / JOURNAL).exists()
    monkeypatch.setattr(journal, "clear_journal", crash)
    with pytest.raises(SystemExit):
        Store.open(project_of(store_root))
    monkeypatch.undo()
    conn = sqlite3.connect(store_root / INDEX_PATH)
    try:
        (stamp,) = conn.execute("select mtime_ns from file where path = 'data/person/os-0001.json'").fetchone()
    finally:
        conn.close()
    assert stamp is None


@pytest.mark.parametrize("read", ["redirects", "old_urls"])
def test_broken_list_file_is_invalid_file(store: Store, read: str) -> None:
    rel = ID_REDIRECTS if read == "redirects" else OLD_URLS
    (store.root / rel).parent.mkdir(parents=True, exist_ok=True)
    (store.root / rel).write_text('[{"broken": 1}]')
    with pytest.raises(RodokmenError) as e:
        getattr(store, read)()
    assert e.value.code == "invalid_file"
    assert str(rel) in e.value.message


def test_raise_counter_moves_next_allocation(store: Store) -> None:
    store.raise_counter("tv", 40)
    store.raise_counter("tv", 5)
    assert store.allocate(FactId) == FactId("tv-000041")


# --- Transaction.get and the lock over the whole block ---


def test_transaction_get_sees_its_own_changes(store: Store) -> None:
    with store.transaction() as tx:
        tx.put(person("os-0001"))
        tx.put(person("os-0002"))
    with store.transaction() as tx:
        assert tx.get(PersonId("os-0001")) == person("os-0001")  # from the disk
        tx.put(person("os-0001", Sex.F))
        assert tx.get(PersonId("os-0001")) == person("os-0001", Sex.F)
        assert store.get(PersonId("os-0001")) == person("os-0001")  # nothing is written yet
        tx.put(person("os-0003"))
        assert tx.get(PersonId("os-0003")) == person("os-0003")
        for id in ("os-0002", "os-0003"):  # one on the disk, one only pending
            tx.delete(PersonId(id))
            with pytest.raises(RodokmenError) as e:
                tx.get(PersonId(id))
            assert e.value.code == "not_found"
        tx.put(person("os-0002", Sex.U))
        assert tx.get(PersonId("os-0002")) == person("os-0002", Sex.U)
    assert store.get(PersonId("os-0002")) == person("os-0002", Sex.U)


def test_transaction_get_after_switching_the_twin_kind(store: Store) -> None:
    _couple_base(store)
    with store.transaction() as tx:
        tx.put(parent_child("vz-000001", "os-0001", "os-0002", preferred=True, evidence=(evidence_ref("os-0001"),)))
    with store.transaction() as tx:
        tx.delete(RelationshipId("vz-000001"))
        tx.put(_couple("vz-000001"))
        assert tx.get(RelationshipId("vz-000001")) == _couple("vz-000001")


def _append_to_note(root: Path, text: str, barrier: Barrier) -> None:
    """Read, change and write one note; the first process inside the block gives the other time to interfere."""
    with open_store(load_project(root)) as s:
        barrier.wait(10)
        with s.transaction() as tx:
            old = tx.get(NoteId("po-0001"))
            assert isinstance(old, Note)
            time.sleep(0.2)
            tx.put(evolve(old, text=f"{old.text} {text}"))


def test_two_processes_change_one_entity(store_root: Path) -> None:
    """Neither change is lost: what `get` returns stays current until the transaction is written."""
    with open_store(project_of(store_root)) as s, s.transaction() as tx:
        tx.put(note("po-0001", "start"))
    ctx = get_context("spawn")
    barrier = ctx.Barrier(2)
    procs = [ctx.Process(target=_append_to_note, args=(store_root, word, barrier)) for word in ("first", "second")]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    assert [p.exitcode for p in procs] == [0, 0]
    with open_store(project_of(store_root)) as s:
        assert sorted(s.get_as(Note, NoteId("po-0001")).text.split()) == ["first", "second", "start"]


def test_lock_is_released_after_a_failed_block(store_root: Path) -> None:
    with open_store(project_of(store_root)) as s:
        with pytest.raises(KeyError), s.transaction():
            raise KeyError("boom")
        with write_lock(store_root, 0):
            pass


# --- twins already on the disk ---


def _twins_on_disk(root: Path) -> ParentChild:
    link = parent_child("vz-000001", "os-0001", "os-0002", preferred=True, evidence=(evidence_ref("os-0001"),))
    for e in (person("os-0001"), person("os-0002", Sex.F), *evidence_chain("os-0001"), _couple("vz-000001"), link):
        write_entity(root, e)
    return link


def test_removing_one_of_two_twins_on_disk_passes(store_root: Path) -> None:
    _twins_on_disk(store_root)
    with open_store(project_of(store_root)) as s:
        assert [v.rule for v in s.integrity()] == ["duplicate_id"]
        with s.transaction() as tx:
            tx.delete(RelationshipId("vz-000001"))
            tx.put(_couple("vz-000001"))
        assert tx.result.deleted == ("data/parent_child/vz-000001.json",)
        assert s.integrity() == ()


def test_changing_one_of_two_twins_on_disk_is_up_to_the_gate(store_root: Path) -> None:
    """Plan 2 decision 5: a write that removes another violation passes, one that removes none does not."""
    link = _twins_on_disk(store_root)
    write_entity(store_root, evolve(link, preferred=False))  # a lone parent must be preferred
    with open_store(project_of(store_root)) as s:
        assert [v.rule for v in s.integrity()] == ["duplicate_id", "parent_candidates"]
        with s.transaction() as tx:
            tx.put(link)
        assert [v.rule for v in s.integrity()] == ["duplicate_id"]
        with pytest.raises(RodokmenError) as e, s.transaction() as tx:
            tx.put(link)
        assert e.value.code == "integrity"
        with pytest.raises(RodokmenError) as e, s.transaction() as tx:  # the index could not follow both
            tx.put(link)
            tx.put(_couple("vz-000001"))
        assert "duplicate_id" in e.value.message


# --- one state for a query of more steps ---


def test_read_shares_one_state_with_a_concurrent_write(store_root: Path) -> None:
    """A write that starts during `read` waits: neither the index nor the files change under the reader."""
    with open_store(project_of(store_root)) as s, s.transaction() as tx:
        tx.put(person("os-0001"))
        tx.put(note("po-0001", "o {os-0001}"))

    def write() -> None:
        with open_store(project_of(store_root)) as s, s.transaction() as tx:
            tx.delete(NoteId("po-0001"))
            tx.put(person("os-0001", Sex.F))

    with open_store(project_of(store_root)) as reader, ThreadPoolExecutor(1) as pool:
        with reader.read():
            writing = pool.submit(write)
            with pytest.raises(TimeoutError):
                writing.result(timeout=0.5)
            assert reader.conn.execute("select sex from person").fetchall() == [("M",)]
            assert reader.get_as(Person, PersonId("os-0001")).sex == Sex.M
            assert reader.conn.execute("select id from entity where kind = 'note'").fetchall() == [("po-0001",)]
            assert reader.get(NoteId("po-0001")) == note("po-0001", "o {os-0001}")
        writing.result(timeout=10)
        with reader.read():
            assert reader.conn.execute("select sex from person").fetchall() == [("F",)]
            assert reader.get_as(Person, PersonId("os-0001")).sex == Sex.F
            assert reader.conn.execute("select id from entity where kind = 'note'").fetchall() == []


def _flip_sex(root: Path, barrier: Barrier) -> None:
    """Both persons always change together."""
    with open_store(load_project(root)) as s:
        barrier.wait(10)
        for i in range(15):
            with s.transaction() as tx:
                for id in ("os-0001", "os-0002"):
                    tx.put(person(id, Sex.F if i % 2 == 0 else Sex.M))


def test_read_never_sees_half_of_a_write_of_another_process(store_root: Path) -> None:
    with open_store(project_of(store_root)) as s, s.transaction() as tx:
        tx.put(person("os-0001"))
        tx.put(person("os-0002"))
    ctx = get_context("spawn")
    barrier = ctx.Barrier(2)
    writer = ctx.Process(target=_flip_sex, args=(store_root, barrier))
    writer.start()
    seen: set[frozenset[str]] = set()
    with open_store(project_of(store_root)) as s:
        barrier.wait(10)
        while writer.is_alive():
            with s.read():
                rows = [str(r[0]) for id in ("os-0001", "os-0002") for r in s.conn.execute(_SEX, (id,))]
                files = [s.get_as(Person, PersonId(id)).sex.value for id in ("os-0001", "os-0002")]
            seen.add(frozenset((*rows, *files)))
            time.sleep(0.002)  # let the writer in
    writer.join(10)
    assert writer.exitcode == 0
    assert seen <= {frozenset("M"), frozenset("F")}


_SEX = "select sex from person where id = ?"


def test_read_ends_with_the_block_and_may_nest(store: Store) -> None:
    with pytest.raises(KeyError), store.read():
        with store.read():
            pass
        assert store.conn.in_transaction
        raise KeyError("boom")
    assert not store.conn.in_transaction


def test_open_does_not_wait_for_a_reader(store_root: Path) -> None:
    """Nothing to refresh, nothing to commit: two reading commands run side by side."""
    seed(store_root)
    with open_store(project_of(store_root)) as reader, reader.read(), ThreadPoolExecutor(1) as pool:
        pool.submit(lambda: Store.open(project_of(store_root)).close()).result(timeout=5)


def test_transaction_inside_read_is_refused(store: Store) -> None:
    """It would wait for its own reader."""
    with store.read(), pytest.raises(RuntimeError), store.transaction() as tx:
        tx.put(person("os-0001"))
    assert not (store.root / "data/person/os-0001.json").exists()


def _fail(*args: object) -> None:
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("failing", ["record_file", "clear_journal", "replace"])
def test_failure_after_the_commit_point_is_unfinished(
    store_root: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """The journal is there, so the next open finishes the write: the error must not ask for another one."""
    seed(store_root)
    s = Store.open(project_of(store_root))
    if failing == "replace":
        real = os.replace

        def replace(src: Path, dst: Path) -> None:
            if not str(dst).endswith(JOURNAL):
                _fail()
            real(src, dst)

        monkeypatch.setattr(journal.os, "replace", replace)
    else:
        monkeypatch.setattr(store_module, failing, _fail)
    with pytest.raises(RodokmenError) as e, s.transaction() as tx:
        for changed in three_changes():
            tx.put(changed)
    monkeypatch.undo()
    s.close()
    assert e.value.code == "write_unfinished" and "No space left" in e.value.message
    assert e.value.hint and "neposílej" in e.value.hint
    assert len(tx.result.written) == 3
    assert (store_root / JOURNAL).exists()
    s = Store.open(project_of(store_root))
    assert all(s.get(c.id) == c for c in three_changes())
    assert s.conn.execute("select count(*) from person where sex = 'M'").fetchone() == (0,)
    assert not (store_root / JOURNAL).exists()
    s.close()


def test_failed_sync_after_the_journal_is_gone_is_unfinished_too(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    def clear(root: Path) -> None:
        (root / JOURNAL).unlink()
        _fail()

    monkeypatch.setattr(store_module, "clear_journal", clear)
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.put(person("os-0001"))
    assert e.value.code == "write_unfinished"
    assert store.get(PersonId("os-0001")) == person("os-0001")


def test_failed_index_commit_does_not_claim_that_nothing_was_written(
    store_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = Store.open(project_of(store_root))
    real = store_module.transaction

    @contextlib.contextmanager
    def failing_commit(conn: sqlite3.Connection, *, exclusive: bool = False) -> Generator[None]:
        with real(conn, exclusive=exclusive):
            yield
        raise RodokmenError("write_locked", "nic se nezapsalo") from sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store_module, "transaction", failing_commit)
    with pytest.raises(RodokmenError) as e, s.transaction() as tx:
        tx.put(person("os-0001"))
    s.close()
    assert e.value.code == "write_unfinished"
    assert "database is locked" in e.value.message and "nic se nezapsalo" not in e.value.message


@pytest.mark.parametrize("name", ["os-0002", "journal.json"])  # a temporary file of the data, or of the journal
def test_failure_before_the_commit_point_writes_nothing(
    store_root: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    seed(store_root)
    s = Store.open(project_of(store_root))
    real = Path.open

    def open_file(self: Path, mode: str = "r") -> object:
        if name in self.name and "w" in mode:
            _fail()
        return real(self, mode)

    monkeypatch.setattr(Path, "open", open_file)
    with pytest.raises(OSError, match="No space left"), s.transaction() as tx:
        for changed in three_changes():
            tx.put(changed)
    monkeypatch.undo()
    s.close()
    with pytest.raises(RuntimeError):
        _ = tx.result
    s = Store.open(project_of(store_root))
    assert all(s.get(PersonId(f"os-000{i}")) == person(f"os-000{i}") for i in (1, 2, 3))
    assert _tmps(store_root) == []
    s.close()


@pytest.mark.parametrize("edited_by_hand", [False, True])  # True: already the refresh before the block has to write
def test_write_gives_up_on_a_long_reader(store_root: Path, edited_by_hand: bool) -> None:
    seed(store_root)
    with open_store(project_of(store_root)) as reader, open_store(project_of(store_root)) as writer:
        writer.conn.execute("pragma busy_timeout = 50")
        with reader.read():
            if edited_by_hand:
                write_entity(store_root, note("po-0001", "text"))
            with pytest.raises(RodokmenError) as e, writer.transaction() as tx:
                tx.put(person("os-0001", Sex.F))
            assert e.value.code == "write_locked"
            assert reader.get(PersonId("os-0001")) == person("os-0001")
        assert not (store_root / JOURNAL).exists()
        with writer.transaction() as tx:
            tx.put(person("os-0001", Sex.F))
        assert reader.get(PersonId("os-0001")) == person("os-0001", Sex.F)


def test_removing_one_of_two_shared_stems_passes(store_root: Path) -> None:
    """Each shared stem is a violation of its own, so the gate sees the repair."""
    write_entity(store_root, surname("pj-0001", "Novák", ("novacek", "novak")))
    write_entity(store_root, surname("pj-0002", "Nováček", ("novacek", "novak")))
    with open_store(project_of(store_root)) as s:
        assert len(s.integrity()) == 2
        with s.transaction() as tx:
            tx.put(surname("pj-0002", "Nováček", ("novacek",)))
        assert [v.stem for v in s.integrity()] == ["novacek"]


def test_block_of_ids_takes_the_counter_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, person("os-0042"))
    with open_store(project) as store:
        calls: list[int] = []
        allocate = store.allocate

        def counted(cls: type[PersonId], floor: Callable[[str], int] | None = None, block: int = 1) -> PersonId:
            calls.append(block)
            return allocate(cls, floor, block)

        monkeypatch.setattr(store, "allocate", counted)
        with store.transaction() as tx:
            first = tx.new_id(PersonId, block=3)
            tx.put(person("os-0044"))  # an explicit ID inside the block is not handed out again
            rest = [tx.new_id(PersonId), tx.new_id(PersonId)]
        assert (first, rest) == ("os-0043", ["os-0045", "os-0046"])
        assert calls == [3, 1]
    with open_store(project) as store:
        assert store.allocate(PersonId) == PersonId("os-0047")


def test_store_goes_on_after_a_failed_commit_of_the_index(store: Store) -> None:
    def no_commit(action: int, name: str | None, *_: str | None) -> int:
        return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT" else sqlite3.SQLITE_OK

    store.conn.set_authorizer(no_commit)
    with pytest.raises(RodokmenError) as e, store.transaction() as tx:
        tx.put(person("os-0001"))
    assert e.value.code == "write_unfinished"
    store.conn.set_authorizer(None)
    with store.transaction() as tx:
        tx.put(person("os-0002"))
    assert store.conn.execute("select id from person order by id").fetchall() == [("os-0001",), ("os-0002",)]


@contextlib.contextmanager
def _index_held(root: Path) -> Generator[None]:
    """Another process in the middle of a commit: nobody can read the index."""
    other = sqlite3.connect(root / INDEX_PATH, isolation_level=None)
    other.execute("begin exclusive")
    try:
        yield
    finally:
        other.close()


def _read_in_block(s: Store) -> None:
    with s.read():
        pass


@pytest.mark.parametrize("read", [_read_in_block, Store.integrity, Store.data_version])
def test_read_of_a_locked_index_is_write_locked(store_root: Path, read: Callable[[Store], object]) -> None:
    seed(store_root)
    with contextlib.closing(Store.open(project_of(store_root), lock_timeout_s=0.1)) as s, _index_held(store_root):
        started = time.monotonic()
        with pytest.raises(RodokmenError) as e:
            read(s)
        assert time.monotonic() - started < 5
    assert e.value.code == "write_locked" and e.value.hint and "zkus to za chvíli" in e.value.hint


def test_open_of_a_locked_index_keeps_it(store_root: Path) -> None:
    """A lock is not a broken index: it must not be deleted and built again."""
    seed(store_root)
    Store.open(project_of(store_root)).close()
    before = (store_root / INDEX_PATH).stat().st_ino
    with _index_held(store_root), pytest.raises(RodokmenError) as e:
        Store.open(project_of(store_root), lock_timeout_s=0.1)
    assert e.value.code == "write_locked"
    assert (store_root / INDEX_PATH).stat().st_ino == before


def test_locked_index_in_a_command_is_write_locked(store_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A query that reads past `Store.read` ends the same way."""
    seed(store_root)

    def query() -> Output:
        with contextlib.closing(Store.open(project_of(store_root), lock_timeout_s=0.1)) as s, _index_held(store_root):
            s.conn.execute("select count(*) from person")
        raise AssertionError("čekal jsem zamčený index")

    assert run_command(query, text=False) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "write_locked"


def test_other_database_errors_are_not_masked(store: Store) -> None:
    with pytest.raises(sqlite3.OperationalError, match="no such table"), store.read():
        store.conn.execute("select 1 from no_such_table")
