"""SQLite index of the entity files (typy.md 9.11): a rebuildable cache, refreshed incrementally by file stamp.

Each table's first column is the owner of the row; `apply` replaces the rows of one owner. Refresh never raises
on a broken data file: it records it in `invalid_file` and drops its rows. Only a file or folder that cannot even be
examined (a symlink loop, no rights to the folder) stops it with `storage_unreadable`.
"""

import contextlib
import hashlib
import os
import sqlite3
from collections.abc import Generator, Iterable
from pathlib import Path, PurePosixPath

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.kinds import Entity, decode_entity, entity_key
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.storage import rows
from rodokmen.storage.busy import is_busy, locked
from rodokmen.storage.layout import ID_REDIRECTS, OLD_URLS, iter_entity_files, parse_entity_path, stat_file
from rodokmen.storage.lists import decode_old_urls, decode_redirects

INDEX_PATH = ".rodokmen/index.sqlite"
SCHEMA_VERSION = 5

LIST_KIND = "list"
LISTS = (OLD_URLS, ID_REDIRECTS)
_MESSAGE_LIMIT = 300  # characters of an `invalid_file` message (pydantic lists every error of a file)

_SCHEMA = """
create table meta(key primary key, value);
create table file(path primary key, kind, key, mtime_ns, size, sha256);
create table invalid_file(path primary key, message);
create table entity(id, kind, path);
create table ref(src, dst, field);
create table redirect(old, new);
create table person(id, sex);
create table persona(id, record);
create table persona_name(persona, idx, kind, surname, surname_id, stem);
create table persona_relation(persona, target);
create table name(owner, owner_kind, given_norm, surname_norm, stem, fact);
create table record(id, source, kind, external_ref);
create table identification(id, persona, person, state);
create table fact(id, person, kind, name_kind, preferred, negated, single);
create table fact_evidence(fact, record, persona, search);
create table parent_child(id, parent, child, kind, preferred, certainty);
create table surname_stem(surname, stem);
create table search(id, result, with_evidence);
create index file_key on file(key);
create index entity_id on entity(id);
create index ref_src on ref(src);
create index ref_dst on ref(dst);
create index person_id on person(id);
create index persona_id on persona(id);
create index persona_name_persona on persona_name(persona);
create index persona_relation_persona on persona_relation(persona);
create index name_source on name(coalesce(fact, owner));
create index name_stem on name(stem);
create index name_surname_norm on name(surname_norm);
create index record_id on record(id);
create index record_source_ref on record(source, external_ref);
create index identification_id on identification(id);
create index identification_persona on identification(persona);
create index fact_id on fact(id);
create index fact_person on fact(person);
create index fact_evidence_fact on fact_evidence(fact);
create index parent_child_id on parent_child(id);
create index parent_child_parent on parent_child(parent);
create index parent_child_child on parent_child(child);
create index surname_stem_surname on surname_stem(surname);
create index surname_stem_stem on surname_stem(stem);
create index search_id on search(id);
create index redirect_old on redirect(old);
"""

# what says which entity file a row of each table came from: the first column (a test checks that none is missing);
# a person's name row comes from its fact file, not from the person
_OWNER: dict[str, str] = {
    "entity": "id",
    "ref": "src",
    "person": "id",
    "persona": "id",
    "persona_name": "persona",
    "persona_relation": "persona",
    "name": "coalesce(fact, owner)",
    "record": "id",
    "identification": "id",
    "fact": "id",
    "fact_evidence": "fact",
    "parent_child": "id",
    "surname_stem": "surname",
    "search": "id",
}


class RefreshResult(Frozen):
    scanned: int  # files present now
    changed: int  # files whose content changed and that decoded (rows replaced)
    removed: int  # files that disappeared
    invalid: int  # files currently broken (all of them, not only the ones read in this run)


def open_index(root: Path, timeout_s: float = 30.0) -> sqlite3.Connection:
    """Open the index; a missing, unreadable or foreign-version index is deleted and created again.

    The connection is in autocommit mode (`isolation_level=None`): transactions are explicit."""
    path = root / INDEX_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect(path, timeout_s)
    if _version(conn) == SCHEMA_VERSION:
        return conn
    conn.close()
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    conn = _connect(path, timeout_s)
    with transaction(conn):
        for stmt in _SCHEMA.split(";"):
            if stmt.strip():
                conn.execute(stmt)
        conn.execute("insert into meta(key, value) values ('schema_version', ?)", (str(SCHEMA_VERSION),))
    return conn


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection, *, exclusive: bool = False) -> Generator[None]:
    """`BEGIN IMMEDIATE` … `COMMIT`, rollback on error; inside an open transaction it just runs.

    `exclusive` waits at the start until every reader is done and keeps new ones out until the end. Without it a
    transaction that changed no row ends without waiting for readers (even an empty `COMMIT` would wait).

    A reader that outlasts the busy timeout raises `write_locked`; nothing is changed then."""
    if conn.in_transaction:
        yield
        return
    changes = conn.total_changes
    try:
        conn.execute("begin exclusive" if exclusive else "begin immediate")
        yield
        conn.execute("commit" if conn.total_changes != changes else "rollback")
    except BaseException as exc:
        if conn.in_transaction:  # also after a commit that failed on a lock
            conn.execute("rollback")
        if is_busy(exc):
            raise locked(
                "Index projektu je zamčený, jiný proces z něj čte nebo do něj zapisuje; nic se nezapsalo."
            ) from exc
        raise


def refresh(conn: sqlite3.Connection, root: Path) -> RefreshResult:
    """Bring the index up to date with the files under `root`, all writes in one transaction."""
    with transaction(conn):
        known: dict[str, tuple[int, int, str]] = {
            p: (m, s, h) for p, m, s, h in conn.execute("select path, mtime_ns, size, sha256 from file")
        }
        seen: set[str] = set()
        changed = 0
        for rel in (*iter_entity_files(root), *LISTS):
            st = stat_file(root, rel)
            if st is None:  # no list file, or vanished since the listing: handled as removed below
                continue
            seen.add(str(rel))
            old = known.get(str(rel))
            if old is not None and old[:2] == (st.st_mtime_ns, st.st_size):
                continue
            try:
                data = (root / rel).read_bytes()
            except OSError as exc:
                record_file(conn, rel, st, "")
                _set_invalid(conn, rel, f"soubor nejde přečíst: {exc.strerror or exc}")
                continue
            sha = hashlib.sha256(data).hexdigest()
            record_file(conn, rel, st, sha)
            if old is not None and old[2] == sha:
                continue
            if _load(conn, rel, data):
                changed += 1
        removed = 0
        for path in known.keys() - seen:
            rel = PurePosixPath(path)
            _drop(conn, rel)
            conn.execute("delete from file where path = ?", (path,))
            removed += 1
        (invalid,) = conn.execute("select count(*) from invalid_file").fetchone()
    return RefreshResult(scanned=len(seen), changed=changed, removed=removed, invalid=invalid)


def apply(conn: sqlite3.Connection, path: PurePosixPath, entity: Entity | None) -> None:
    """Replace the index rows of the entity file `path` (None = the file is gone or broken) and clear its
    `invalid_file` row. The file `path` itself is not read: it may be written or removed on disk before or after.

    Rows are owned by the key, and two files may share one (`vz` holds ParentChild and Couple; a duplicate is an
    integrity error, but the index must stay truthful): the rows of the other file with the same key are read
    from disk again, so they survive. Only that twin has to be on disk in its final state; one that does not
    decode loses its rows and goes to `invalid_file`."""
    parsed = parse_entity_path(path)
    if parsed is None:
        raise ValueError(f"{path} není cesta k souboru entity")
    key = parsed[1]
    if entity is not None and entity_key(entity) != key:
        raise ValueError(f"{path} nepatří entitě {entity_key(entity)}")
    twins = _twins(conn, key, path)
    for table, owner in _OWNER.items():
        conn.execute(f"delete from {table} where {owner} = ?", (key,))  # fixed table names
    conn.execute("delete from invalid_file where path = ?", (str(path),))
    if entity is not None:
        _insert(conn, path, entity)
    root = _root(conn)
    for twin in twins:
        twin_kind = parse_entity_path(twin)
        assert twin_kind is not None
        try:
            twin_entity = decode_entity(twin_kind[0], (root / twin).read_bytes())
            twin_rows = rows.rows_for(twin_entity, twin)
        except FileNotFoundError:  # removed on disk, the index will hear about it
            continue
        except Exception as exc:
            _record_invalid(conn, twin, _message(exc))
            # its old hash would make `refresh` skip the file once it is restored
            conn.execute("update file set mtime_ns = null, sha256 = '' where path = ?", (str(twin),))
            continue
        _insert_rows(conn, twin_rows)


def apply_list(conn: sqlite3.Connection, path: PurePosixPath, data: bytes | None) -> None:
    """Replace the rows of a list file (`OLD_URLS`, `ID_REDIRECTS`) from its new bytes (None = gone): its refs
    and, for redirects, the whole `redirect` table; clears its `invalid_file` row. Bad bytes raise ValueError."""
    if path not in LISTS:
        raise ValueError(f"{path} není soubor seznamu")
    _write_list(conn, path, _decode_list(path, data))


def forget_stamps(conn: sqlite3.Connection, paths: Iterable[PurePosixPath]) -> None:
    """Forget the (mtime, size) of these files, so the next `refresh` hashes them again (in its own transaction)."""
    with transaction(conn):
        conn.executemany("update file set mtime_ns = null where path = ?", [(str(p),) for p in paths])


def record_file(conn: sqlite3.Connection, path: PurePosixPath, stat: os.stat_result, sha256: str) -> None:
    """Remember the stamp and hash of a file (entity or list) the index now reflects."""
    parsed = parse_entity_path(path)
    kind, key = (parsed[0].value, parsed[1]) if parsed is not None else (LIST_KIND, path.stem)
    conn.execute(
        "insert or replace into file(path, kind, key, mtime_ns, size, sha256) values (?, ?, ?, ?, ?, ?)",
        (str(path), kind, key, stat.st_mtime_ns, stat.st_size, sha256),
    )


def _connect(path: Path, timeout_s: float) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, timeout=timeout_s)
    conn.execute(f"pragma busy_timeout = {int(timeout_s * 1000)}")
    conn.execute("pragma foreign_keys = off")
    return conn


def _version(conn: sqlite3.Connection) -> int | None:
    try:
        row = conn.execute("select value from meta where key = 'schema_version'").fetchone()
    except sqlite3.DatabaseError as exc:  # no table, or not an SQLite file at all
        if is_busy(exc):  # a whole index another process holds: it must not be deleted
            raise
        return None
    try:
        return int(row[0]) if row is not None else None
    except (TypeError, ValueError):
        return None


def _load(conn: sqlite3.Connection, rel: PurePosixPath, data: bytes) -> bool:
    """Decode and index one changed file; a broken one loses its rows and goes to `invalid_file`.

    Anything raised while decoding or building rows marks the file broken (validators of a hand-edited file can
    raise more than ValueError); errors of the index itself (sqlite3) propagate."""
    if rel in LISTS:
        try:
            items = _decode_list(rel, data)
        except Exception as exc:
            _set_invalid(conn, rel, _message(exc))
            return False
        _write_list(conn, rel, items)
        return True
    parsed = parse_entity_path(rel)
    assert parsed is not None
    kind, key = parsed
    try:
        entity = decode_entity(kind, data)
        if entity_key(entity) != key:
            raise ValueError(f"klíč v souboru je {entity_key(entity)}, jméno souboru říká {key}")
        rows.rows_for(entity, rel)
    except Exception as exc:
        _set_invalid(conn, rel, _message(exc))
        return False
    apply(conn, rel, entity)
    return True


def _message(exc: Exception) -> str:
    return str(exc) or type(exc).__name__


type _ListItems = tuple[OldUrl, ...] | tuple[IdRedirect, ...]


def _decode_list(rel: PurePosixPath, data: bytes | None) -> _ListItems:
    if data is None:
        return ()
    return decode_redirects(data) if rel == ID_REDIRECTS else decode_old_urls(data)


def _write_list(conn: sqlite3.Connection, rel: PurePosixPath, items: _ListItems) -> None:
    if rel == ID_REDIRECTS:
        conn.execute("delete from redirect")
        redirects = tuple(i for i in items if isinstance(i, IdRedirect))
        conn.executemany("insert into redirect values (?, ?)", rows.redirect_rows(redirects))
    conn.execute("delete from ref where src = ?", (str(rel),))
    conn.executemany("insert into ref values (?, ?, ?)", [(str(rel), dst, f) for dst, f in rows.list_refs(items)])
    conn.execute("delete from invalid_file where path = ?", (str(rel),))


def _drop(conn: sqlite3.Connection, rel: PurePosixPath) -> None:
    """Drop the rows of a file and its `invalid_file` row."""
    if rel in LISTS:
        _write_list(conn, rel, ())
    else:
        apply(conn, rel, None)


def _set_invalid(conn: sqlite3.Connection, rel: PurePosixPath, message: str) -> None:
    _drop(conn, rel)
    _record_invalid(conn, rel, message)


def _record_invalid(conn: sqlite3.Connection, rel: PurePosixPath, message: str) -> None:
    if len(message) > _MESSAGE_LIMIT:
        message = message[:_MESSAGE_LIMIT] + "…"
    conn.execute("insert or replace into invalid_file(path, message) values (?, ?)", (str(rel), message))


def _twins(conn: sqlite3.Connection, key: str, path: PurePosixPath) -> list[PurePosixPath]:
    """Other indexed, valid entity files with the same key."""
    found = conn.execute(
        """select path from entity where id = :key and path != :path
           union
           select path from file where key = :key and kind != :list and path != :path
             and path not in (select path from invalid_file)
           order by path""",
        {"key": key, "path": str(path), "list": LIST_KIND},
    )
    return [PurePosixPath(p) for (p,) in found]


def _root(conn: sqlite3.Connection) -> Path:
    """Project root, derived from the location of the index file (`root / INDEX_PATH`)."""
    for _, name, file in conn.execute("pragma database_list"):
        if name == "main" and file:  # empty for a database in memory
            return Path(file).parents[len(PurePosixPath(INDEX_PATH).parts) - 1]
    raise RodokmenError(
        "internal", "Index není v souboru, nejde z něj poznat kořen projektu.", "otevři ho `open_index`"
    )


def _insert(conn: sqlite3.Connection, rel: PurePosixPath, entity: Entity) -> None:
    _insert_rows(conn, rows.rows_for(entity, rel))


def _insert_rows(conn: sqlite3.Connection, index_rows: rows.IndexRows) -> None:
    for table, table_rows in index_rows.tables():
        if table_rows:
            marks = ", ".join("?" * len(table_rows[0]))
            conn.executemany(f"insert into {table} values ({marks})", table_rows)
