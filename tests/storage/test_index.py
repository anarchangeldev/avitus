import os
import sqlite3
import time
from pathlib import Path, PurePosixPath

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Couple, NameFact, NameValue
from rodokmen.model.enums import Certainty, PersonaRelKind, Sex
from rodokmen.model.ids import PersonaId, PersonId, ReasoningId, RecordId, RelationshipId, SurnameId
from rodokmen.model.kinds import Entity, encode_entity, entity_key, kind_of
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona
from rodokmen.model.values import PersonaName, PersonaRelation, PersonName
from rodokmen.project import init_project
from rodokmen.storage.index import (
    INDEX_PATH,
    SCHEMA_VERSION,
    apply,
    apply_list,
    open_index,
    record_file,
    refresh,
    transaction,
)
from rodokmen.storage.layout import ID_REDIRECTS, OLD_URLS, entity_path
from rodokmen.storage.lists import encode_old_urls, encode_redirects
from rodokmen.storage.rows import ENTITY_TABLES
from tests.factories import (
    attr,
    birth,
    index_of,
    name_fact,
    note,
    parent_child,
    person,
    persona,
    sample_database,
    sample_entities,
    surname,
    write_entity,
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    init_project(tmp_path, "Test")
    write_entity(tmp_path, person("os-0001"))
    write_entity(tmp_path, person("os-0002", sex=Sex.F))
    write_entity(tmp_path, note("po-0001", "o {os-0001}"))
    return tmp_path


def _all(conn: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(r) for r in conn.execute(sql).fetchall()]


def _bump(path: Path) -> None:
    """Force a different mtime even on coarse file systems."""
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def test_open_index_creates_file_and_pragmas(project: Path) -> None:
    conn = open_index(project)
    assert (project / INDEX_PATH).is_file()
    assert conn.execute("pragma busy_timeout").fetchone() == (30000,)
    assert conn.execute("pragma foreign_keys").fetchone() == (0,)
    assert conn.execute("select value from meta where key = 'schema_version'").fetchone() == (str(SCHEMA_VERSION),)


def test_refresh_is_incremental(project: Path) -> None:
    conn = open_index(project)
    first = refresh(conn, project)
    assert (first.scanned, first.changed, first.removed, first.invalid) == (3, 3, 0, 0)
    assert refresh(conn, project).changed == 0
    write_entity(project, person("os-0001", sex=Sex.F))
    _bump(project / "data/person/os-0001.json")
    r = refresh(conn, project)
    assert r.changed == 1
    assert _all(conn, "select sex from person where id = 'os-0001'") == [("F",)]
    assert _all(conn, "select count(*) from person") == [(2,)]


def test_touch_without_content_change_is_not_a_change(project: Path) -> None:
    conn = open_index(project)
    refresh(conn, project)
    _bump(project / "data/person/os-0001.json")
    assert refresh(conn, project).changed == 0
    # the new stat is remembered: the next refresh does not even read the file
    mtime = (project / "data/person/os-0001.json").stat().st_mtime_ns
    assert _all(conn, "select mtime_ns from file where path = 'data/person/os-0001.json'") == [(mtime,)]


def test_index_rows_and_refs(project: Path) -> None:
    conn = index_of(project)
    assert _all(conn, "select id, kind, path from entity order by id") == [
        ("os-0001", "person", "data/person/os-0001.json"),
        ("os-0002", "person", "data/person/os-0002.json"),
        ("po-0001", "note", "data/note/po-0001.json"),
    ]
    assert _all(conn, "select src, dst, field from ref") == [("po-0001", "os-0001", "mark")]
    assert _all(conn, "select kind, key from file where path = 'data/note/po-0001.json'") == [("note", "po-0001")]


def test_refresh_survives_bad_files(project: Path) -> None:
    (project / "data/person/os-0009.json").write_text('{"id": "os-0009", "sexx": "M"}')
    (project / "data/person/os-0010.json").write_bytes(encode_entity(person("os-0011")))
    (project / "data/person/os-0012.json").write_bytes(b"\xff\xfe not json")
    (project / "data/person/os-0013.json").mkdir()  # a directory where a file should be
    conn = open_index(project)
    r = refresh(conn, project)
    assert r.invalid == 4
    assert r.changed == 3
    bad = {str(path): str(msg) for path, msg in _all(conn, "select path, message from invalid_file")}
    assert set(bad) == {
        "data/person/os-0009.json",
        "data/person/os-0010.json",
        "data/person/os-0012.json",
        "data/person/os-0013.json",
    }
    assert "os-0011" in bad["data/person/os-0010.json"]
    assert _all(conn, "select count(*) from entity") == [(3,)]
    # still invalid on the next run, nothing re-read
    r2 = refresh(conn, project)
    assert (r2.changed, r2.invalid) == (0, 4)


def test_file_that_turns_bad_loses_its_rows_and_recovers(project: Path) -> None:
    conn = index_of(project)
    path = project / "data/note/po-0001.json"
    path.write_text("{")
    _bump(path)
    assert refresh(conn, project).invalid == 1
    assert _all(conn, "select count(*) from ref") == [(0,)]
    assert _all(conn, "select count(*) from entity where id = 'po-0001'") == [(0,)]
    write_entity(project, note("po-0001", "o {os-0002}"))
    _bump(path)
    r = refresh(conn, project)
    assert (r.changed, r.invalid) == (1, 0)
    assert _all(conn, "select dst from ref") == [("os-0002",)]
    assert _all(conn, "select count(*) from invalid_file") == [(0,)]


def test_wrong_folder_is_invalid(project: Path) -> None:
    (project / "data/note/os-0003.json").write_bytes(encode_entity(person("os-0003")))
    conn = open_index(project)
    assert refresh(conn, project).invalid == 1


def test_removed_file_drops_rows(project: Path) -> None:
    conn = index_of(project)
    (project / "data/note/po-0001.json").unlink()
    r = refresh(conn, project)
    assert (r.removed, r.changed) == (1, 0)
    assert _all(conn, "select count(*) from ref") == [(0,)]
    assert _all(conn, "select id from entity order by id") == [("os-0001",), ("os-0002",)]
    assert _all(conn, "select count(*) from file") == [(2,)]


def test_removed_invalid_file_drops_invalid_row(project: Path) -> None:
    bad = project / "data/person/os-0009.json"
    bad.write_text("{")
    conn = index_of(project)
    bad.unlink()
    r = refresh(conn, project)
    assert (r.removed, r.invalid) == (1, 0)


def test_schema_version_change_rebuilds(project: Path) -> None:
    conn = index_of(project)
    conn.execute("update meta set value = '0' where key = 'schema_version'")
    conn.close()
    conn = open_index(project)
    assert _all(conn, "select count(*) from entity") == [(0,)]
    assert _all(conn, "select count(*) from file") == [(0,)]
    assert refresh(conn, project).changed == 3


def test_corrupt_index_file_is_rebuilt(project: Path) -> None:
    (project / INDEX_PATH).parent.mkdir(exist_ok=True)
    (project / INDEX_PATH).write_bytes(b"this is not sqlite" * 100)
    conn = open_index(project)
    assert refresh(conn, project).changed == 3


def test_lists_are_indexed(project: Path) -> None:
    (project / OLD_URLS).write_bytes(encode_old_urls((OldUrl(path="/osoby/jan", person=PersonId("os-0001")),)))
    (project / ID_REDIRECTS).write_bytes(
        encode_redirects(
            (
                IdRedirect(old=PersonId("os-0005"), new=(PersonId("os-0001"), PersonId("os-0002"))),
                IdRedirect(old=PersonId("os-0006"), new=(), reasoning=ReasoningId("uv-0001")),
            )
        )
    )
    conn = index_of(project)
    assert _all(conn, "select old, new from redirect order by old, new") == [
        ("os-0005", "os-0001"),
        ("os-0005", "os-0002"),
        ("os-0006", None),
    ]
    assert set(_all(conn, "select src, dst, field from ref where src like 'data/%'")) == {
        ("data/old_urls.json", "os-0001", "0.person"),
        ("data/id_redirects.json", "os-0001", "0.new.0"),
        ("data/id_redirects.json", "os-0002", "0.new.1"),
        ("data/id_redirects.json", "uv-0001", "1.reasoning"),
    }
    (project / ID_REDIRECTS).write_text("[{")
    _bump(project / ID_REDIRECTS)
    r = refresh(conn, project)
    assert r.invalid == 1
    assert _all(conn, "select count(*) from redirect") == [(0,)]
    (project / ID_REDIRECTS).unlink()
    (project / OLD_URLS).unlink()
    r = refresh(conn, project)
    assert (r.removed, r.invalid) == (2, 0)
    assert _all(conn, "select count(*) from ref where src like 'data/%'") == [(0,)]


def test_shared_vz_series_keeps_the_other_file_rows(project: Path) -> None:
    """ParentChild and Couple share the vz series; deleting one duplicate must not wipe the other's rows."""
    couple = Couple(
        id=RelationshipId("vz-000001"),
        partners=(PersonId("os-0001"), PersonId("os-0002")),
        certainty=Certainty.PROBABLE,
        evidence=(EvidenceRef(record=RecordId("ci-000001")),),
        attribution=attr(),
    )
    write_entity(project, couple)
    write_entity(project, parent_child("vz-000001", "os-0001", "os-0002", evidence=couple.evidence))
    conn = index_of(project)
    assert _all(conn, "select count(*) from entity where id = 'vz-000001'") == [(2,)]
    (project / "data/couple/vz-000001.json").unlink()
    refresh(conn, project)
    assert _all(conn, "select path from entity where id = 'vz-000001'") == [("data/parent_child/vz-000001.json",)]
    assert _all(conn, "select count(*) from parent_child") == [(1,)]
    assert set(_all(conn, "select dst, field from ref where src = 'vz-000001'")) == {
        ("os-0001", "parent"),
        ("os-0002", "child"),
        ("ci-000001", "evidence.0.record"),
    }


def test_all_sample_entities_index(tmp_path: Path) -> None:
    init_project(tmp_path, "T")
    conn = index_of(tmp_path, *sample_entities().values())
    assert _all(conn, "select count(*) from entity") == [(len(sample_entities()),)]
    assert _all(conn, "select count(*) from invalid_file") == [(0,)]
    assert _all(conn, "select surname, stem from surname_stem") == [("pj-0001", "testovsk")]


def test_refresh_is_one_transaction(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure in the middle of a refresh leaves the index as it was."""
    import rodokmen.storage.index as index

    conn = index_of(project)
    write_entity(project, surname("pj-0001", "Procházka", ("prochazk",)))
    write_entity(project, note("po-0002", "x"))
    calls = 0
    real = index.apply

    def failing(c: sqlite3.Connection, path: PurePosixPath, e: Entity | None) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("crash")
        real(c, path, e)

    monkeypatch.setattr(index, "apply", failing)
    with pytest.raises(RuntimeError):
        refresh(conn, project)
    assert _all(conn, "select count(*) from entity") == [(3,)]
    assert _all(conn, "select count(*) from file") == [(3,)]
    monkeypatch.setattr(index, "apply", real)
    assert refresh(conn, project).changed == 2


def test_refresh_survives_any_exception_from_validators(project: Path) -> None:
    """A huge year once made `date()` raise OverflowError, which escaped refresh."""
    import json

    write_entity(project, birth("tv-000001", "os-0001"))
    path = project / "data/fact/tv-000001.json"
    data = json.loads(path.read_text())
    data["value"] = {"date": {"original": "x", "start": {"year": 10**20}}}
    path.write_text(json.dumps(data))
    conn = open_index(project)
    r = refresh(conn, project)
    assert (r.changed, r.invalid) == (3, 1)


def test_refresh_survives_exception_while_building_rows(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import rodokmen.storage.rows as rows_module

    def boom(e: Entity, path: PurePosixPath) -> rows_module.IndexRows:
        raise OverflowError("boom")

    monkeypatch.setattr(rows_module, "rows_for", boom)
    r = refresh(open_index(project), project)
    assert (r.changed, r.invalid) == (0, 3)


def test_apply_clears_stale_invalid_row(project: Path) -> None:
    """The write path (apply + record_file) overwrites a broken file: its invalid_file row must go."""
    bad = project / "data/person/os-0009.json"
    bad.write_text("{")
    conn = index_of(project)
    write_entity(project, person("os-0009"))
    rel = PurePosixPath("data/person/os-0009.json")
    with transaction(conn):
        apply(conn, rel, person("os-0009"))
        record_file(conn, rel, bad.stat(), "x")
    assert _all(conn, "select count(*) from invalid_file") == [(0,)]
    assert refresh(conn, project).invalid == 0
    # deleting a broken file through the write path clears it as well
    bad2 = project / "data/person/os-0010.json"
    bad2.write_text("{")
    refresh(conn, project)
    bad2.unlink()
    apply(conn, PurePosixPath("data/person/os-0010.json"), None)
    assert _all(conn, "select count(*) from invalid_file") == [(0,)]


def _twins(project: Path) -> tuple[Couple, PurePosixPath, PurePosixPath]:
    couple = Couple(
        id=RelationshipId("vz-000001"),
        partners=(PersonId("os-0001"), PersonId("os-0002")),
        certainty=Certainty.PROBABLE,
        evidence=(EvidenceRef(record=RecordId("ci-000001")),),
        attribution=attr(),
    )
    return couple, PurePosixPath("data/couple/vz-000001.json"), PurePosixPath("data/parent_child/vz-000001.json")


def test_apply_keeps_rows_of_the_twin_file(project: Path) -> None:
    couple, couple_path, pc_path = _twins(project)
    conn = index_of(project, couple, parent_child("vz-000001", "os-0001", "os-0002"))
    apply(conn, pc_path, parent_child("vz-000001", "os-0001", "os-0003"))
    assert set(_all(conn, "select path from entity where id = 'vz-000001'")) == {(str(couple_path),), (str(pc_path),)}
    assert _all(conn, "select child from parent_child") == [("os-0003",)]
    assert ("os-0002", "partners.1") in _all(conn, "select dst, field from ref where src = 'vz-000001'")
    # delete one twin through apply: the other keeps all its rows
    (project / couple_path).unlink()
    apply(conn, couple_path, None)
    assert _all(conn, "select path from entity where id = 'vz-000001'") == [(str(pc_path),)]
    assert _all(conn, "select count(*) from parent_child") == [(1,)]
    assert ("os-0002", "partners.1") not in _all(conn, "select dst, field from ref where src = 'vz-000001'")
    assert ("os-0001", "parent") in _all(conn, "select dst, field from ref where src = 'vz-000001'")
    # and the other direction: delete the parent_child twin while the couple exists
    write_entity(project, couple)
    refresh(conn, project)
    (project / pc_path).unlink()
    apply(conn, pc_path, None)
    assert _all(conn, "select path from entity where id = 'vz-000001'") == [(str(couple_path),)]
    assert _all(conn, "select count(*) from parent_child") == [(0,)]


def test_apply_list_updates_redirects_and_refs(project: Path) -> None:
    conn = index_of(project)
    data = encode_redirects((IdRedirect(old=PersonId("os-0005"), new=(PersonId("os-0001"),)),))
    with transaction(conn):
        apply_list(conn, ID_REDIRECTS, data)
    assert _all(conn, "select old, new from redirect") == [("os-0005", "os-0001")]
    assert _all(conn, "select dst, field from ref where src = 'data/id_redirects.json'") == [("os-0001", "0.new.0")]
    apply_list(conn, OLD_URLS, encode_old_urls((OldUrl(path="/x", person=PersonId("os-0002")),)))
    assert _all(conn, "select dst from ref where src = 'data/old_urls.json'") == [("os-0002",)]
    apply_list(conn, ID_REDIRECTS, None)
    assert _all(conn, "select count(*) from redirect") == [(0,)]
    with pytest.raises(ValueError):
        apply_list(conn, PurePosixPath("data/person/os-0001.json"), None)


def test_schema_indexes_the_lookup_columns(project: Path) -> None:
    """`apply` looks twins up by `file.key`; the integrity rules join on these columns."""
    conn = open_index(project)
    indexed = {
        (table, col)
        for (table,) in conn.execute("select name from sqlite_master where type = 'table'")
        for (name,) in conn.execute("select name from sqlite_master where type = 'index' and tbl_name = ?", (table,))
        for (_, _, col) in conn.execute(f"pragma index_info({name})")
    }
    expected = {
        ("file", "key"),
        ("entity", "id"),
        ("ref", "dst"),
        ("parent_child", "parent"),
        ("parent_child", "child"),
        ("identification", "persona"),
        ("fact", "person"),
        ("fact_evidence", "fact"),
        ("surname_stem", "stem"),
    }
    assert expected <= indexed
    plan = " ".join(str(r[3]) for r in conn.execute("explain query plan select path from file where key = 'os-0001'"))
    assert "file_key" in plan


def test_full_refresh_is_not_quadratic(tmp_path: Path) -> None:
    """Coarse smoke test: 1500 persons in a parent chain (~3000 files) index well under the bound."""
    init_project(tmp_path, "Test")
    n = 1500
    for i in range(1, n + 1):
        write_entity(tmp_path, person(f"os-{i:04d}"))
        if i > 1:
            write_entity(tmp_path, parent_child(f"vz-{i:06d}", f"os-{i - 1:04d}", f"os-{i:04d}", preferred=True))
    conn = open_index(tmp_path)
    started = time.perf_counter()
    result = refresh(conn, tmp_path)
    elapsed = time.perf_counter() - started
    assert result.changed == 2 * n - 1
    assert elapsed < 5.0, f"full refresh took {elapsed:.1f} s"


def _named_fact(given: str | None = "Jan", surname: str | None = "Dvořáček") -> NameFact:
    return evolve(name_fact("tv-000001", "os-0001"), value=NameValue(name=PersonName(given=given, surname=surname)))


def _latin_persona() -> Persona:
    name = PersonaName(
        original="Joannes Dvoracek", given="Joannes", surname="Dvoracek", surname_id=SurnameId("pj-0001")
    )
    return evolve(persona("vy-000001", "ci-000001"), names=(name,))


_NAMES = "select owner, owner_kind, given_norm, surname_norm, stem, fact from name order by owner"


def test_names_of_persons_and_personas(project: Path) -> None:
    conn = index_of(project, _named_fact(), _latin_persona())
    assert _all(conn, _NAMES) == [
        ("os-0001", "person", "jan", "dvoracek", "dvorack", "tv-000001"),
        ("vy-000001", "persona", "joannes", "dvoracek", "dvorack", None),
    ]


def test_name_without_surname(project: Path) -> None:
    conn = index_of(project, _named_fact(surname=None))
    assert _all(conn, _NAMES) == [("os-0001", "person", "jan", None, None, "tv-000001")]


def test_name_rows_follow_their_entity_file(project: Path) -> None:
    """A person's name rows come from the fact file: rewriting the person keeps them."""
    fact, latin = _named_fact(), _latin_persona()
    conn = index_of(project, fact, latin)
    fact_path = PurePosixPath("data/fact/tv-000001.json")
    persona_path = PurePosixPath("data/persona/vy-000001.json")
    apply(conn, PurePosixPath("data/person/os-0001.json"), person("os-0001", sex=Sex.F))
    assert len(_all(conn, _NAMES)) == 2
    apply(conn, fact_path, _named_fact(given="Josef"))
    apply(conn, persona_path, evolve(latin, names=latin.names * 2))
    assert _all(conn, "select owner, given_norm from name order by owner") == [
        ("os-0001", "josef"),
        ("vy-000001", "joannes"),
        ("vy-000001", "joannes"),
    ]
    (project / fact_path).unlink()
    apply(conn, fact_path, None)
    assert _all(conn, "select distinct owner from name") == [("vy-000001",)]
    (project / persona_path).unlink()
    refresh(conn, project)
    assert _all(conn, _NAMES) == []


def test_name_lookups_use_indexes(project: Path) -> None:
    conn = open_index(project)
    for where, index in (
        ("stem = 'x'", "name_stem"),
        ("surname_norm = 'x'", "name_surname_norm"),
        ("coalesce(fact, owner) = 'x'", "name_source"),  # how `apply` deletes the rows of one file
    ):
        plan = " ".join(str(r[3]) for r in conn.execute(f"explain query plan select 1 from name where {where}"))
        assert index in plan


def test_apply_clears_every_entity_table(tmp_path: Path) -> None:
    """A table without an owner column would keep the rows of a deleted entity."""
    init_project(tmp_path, "T")
    relative = PersonaRelation(kind=PersonaRelKind.SPOUSE_OF, to=PersonaId("vy-000901"))
    entities = (
        *sample_database(),
        persona("vy-000901", "ci-000901"),
        persona("vy-000902", "ci-000901", relations=(relative,)),
    )
    conn = index_of(tmp_path, *entities)
    filled = {table for table in ENTITY_TABLES if _all(conn, f"select 1 from {table} limit 1")}
    assert filled == set(ENTITY_TABLES)
    for e in entities:
        path = entity_path(kind_of(e), entity_key(e))
        (tmp_path / path).unlink(missing_ok=True)
        apply(conn, path, None)
    assert {table: _all(conn, f"select * from {table}") for table in ENTITY_TABLES} == {t: [] for t in ENTITY_TABLES}


@pytest.mark.parametrize("rel", ["data/person/os-0009.json", "data/old_urls.json"])
def test_refresh_reports_a_file_that_cannot_be_examined(project: Path, rel: str) -> None:
    """A symlink loop is neither a missing nor a broken file."""
    conn = index_of(project)
    (project / rel).unlink(missing_ok=True)
    (project / rel).symlink_to(project / rel)
    with pytest.raises(RodokmenError) as e:
        refresh(conn, project)
    assert e.value.code == "storage_unreadable"
    assert rel in e.value.message
    assert _all(conn, "select count(*) from entity") == [(3,)]  # nothing dropped


def test_invalid_file_message_is_shortened(project: Path) -> None:
    """Pydantic lists every error of the file."""
    fields = ", ".join(f'"unknown_{i}": {i}' for i in range(40))
    (project / "data/person/os-0009.json").write_text("{" + fields + "}")
    conn = index_of(project)
    [(message,)] = _all(conn, "select message from invalid_file")
    assert isinstance(message, str)
    assert len(message) == 301
    assert message.endswith("…")


def test_apply_on_index_in_memory(project: Path) -> None:
    """The project root comes from the path of the index file."""
    conn = sqlite3.connect(":memory:")
    index_of(project).backup(conn)
    with pytest.raises(RodokmenError) as e:
        apply(conn, PurePosixPath("data/person/os-0001.json"), person("os-0001"))
    assert e.value.code == "internal"


def test_apply_reports_an_undecodable_twin_at_once(project: Path) -> None:
    """Not only at the next refresh; the twin comes back once it is restored."""
    couple, couple_path, pc_path = _twins(project)
    conn = index_of(project, couple, parent_child("vz-000001", "os-0001", "os-0002"))
    good = (project / couple_path).read_bytes()
    (project / couple_path).write_text("{")
    apply(conn, pc_path, parent_child("vz-000001", "os-0001", "os-0002"))
    assert _all(conn, "select path from invalid_file") == [(str(couple_path),)]
    assert _all(conn, "select path from entity where id = 'vz-000001'") == [(str(pc_path),)]
    (project / couple_path).write_bytes(good)
    assert refresh(conn, project).invalid == 0
    assert set(_all(conn, "select path from entity where id = 'vz-000001'")) == {(str(couple_path),), (str(pc_path),)}


def test_apply_ignores_a_twin_that_is_gone(project: Path) -> None:
    couple, couple_path, pc_path = _twins(project)
    conn = index_of(project, couple, parent_child("vz-000001", "os-0001", "os-0002"))
    (project / couple_path).unlink()
    apply(conn, pc_path, parent_child("vz-000001", "os-0001", "os-0002"))
    assert _all(conn, "select count(*) from invalid_file") == [(0,)]


def test_transaction_that_cannot_commit_is_rolled_back(project: Path) -> None:
    """A reader outlasts the busy timeout: the connection stays usable and holds no lock."""
    conn, reader = index_of(project), open_index(project)
    conn.execute("pragma busy_timeout = 50")
    reader.execute("begin")
    reader.execute("select 1 from meta").fetchone()
    for exclusive in (False, True):  # fails at the commit, at the begin
        with pytest.raises(RodokmenError) as e, transaction(conn, exclusive=exclusive):
            conn.execute("delete from person")
        assert e.value.code == "write_locked"
        assert e.value.hint is not None
        assert not conn.in_transaction
    reader.execute("rollback")
    assert _all(conn, "select count(*) from person") == [(2,)]
    with transaction(conn):
        conn.execute("delete from person")
    assert _all(reader, "select count(*) from person") == [(0,)]
