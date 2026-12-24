"""The data of a project: reads, and write transactions guarded by the integrity rules (návrh 5, typy.md 9.1,
9.10, 9.11).

A write runs under the write lock from the start of its block to the end: finish an interrupted commit
(`recover`), bring the index up to date, collect the changes of the block, take `before = check_integrity`, apply
the changes to the index inside one SQLite transaction, take `after`, and pass only when the write adds no violation
and, on a database that is already broken, removes at least one (plan 2 decision 5). Then the files are committed
through the journal and their stamps recorded; the SQLite transaction commits last and the journal is deleted after
it. Any failure rolls the index back; a crash after the journal is written (also after the files, before the SQLite
commit) is finished by the next `Store.open`, which re-hashes the files the journal names. An error after that point
is raised as `write_unfinished`: the data are stored, so the write must not be repeated.
"""

import contextlib
import hashlib
import sqlite3
from collections import deque
from collections.abc import Callable, Generator, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Self, cast

from rodokmen.errors import FIND_HINT, RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.config import ProjectConfig
from rodokmen.model.enums import SiteTextKey
from rodokmen.model.family import SiteText
from rodokmen.model.ids import (
    ID_CLASSES,
    EntityId,
    FactId,
    IdentificationId,
    LeadId,
    MediaId,
    NoteId,
    PersonaId,
    PersonId,
    PlaceId,
    ReasoningId,
    RecordId,
    RelationshipId,
    RepositoryId,
    SearchId,
    SourceId,
    SurnameId,
    parse_id,
)
from rodokmen.model.kinds import (
    Entity,
    EntityKind,
    decode_entity,
    encode_entity,
    entity_key,
    kind_of,
    kinds_for_prefix,
)
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.project import Project
from rodokmen.rules.integrity import HINT, Violation, check_integrity
from rodokmen.storage.busy import busy_as_locked
from rodokmen.storage.ids import IdAllocator, id_state_dir, index_floor, numbered
from rodokmen.storage.index import (
    apply,
    apply_list,
    forget_stamps,
    open_index,
    record_file,
    refresh,
    transaction,
)
from rodokmen.storage.journal import JOURNAL, clear_journal, commit_files, recover
from rodokmen.storage.layout import DATA_DIR, ID_REDIRECTS, OLD_URLS, entity_path, id_key, parse_entity_path
from rodokmen.storage.lists import decode_old_urls, decode_redirects, encode_old_urls, encode_redirects
from rodokmen.storage.lock import write_lock

WRITE_UNFINISHED = "write_unfinished"  # error code: the data are stored although the write raised
_FIX_FIRST = "nejdřív oprav porušení z `rodokmen check --integrity`; projde jen zápis, který je ubírá"
_FIX_WRITE = "uprav zápis tak, aby pravidla platila; nic se nezapsalo"
_CARD = f"rodokmen person show os-… --detail (osobu najde {FIND_HINT})"
_ON_CARD = f"ID faktů, vztahů, person, zápisů a poznámek u osoby vypíše {_CARD}"
# by the kind of the ID: a command whose output really shows such IDs
_ID_HINTS: dict[type[EntityId], str] = {
    PersonId: FIND_HINT,
    FactId: _ON_CARD,
    RelationshipId: f"vztah k rodiči má karta dítěte, pár karta partnera: {_CARD}",
    PersonaId: _ON_CARD,
    RecordId: _ON_CARD,
    NoteId: _ON_CARD,
    ReasoningId: f"ID platných úvah u osoby vypíše {_CARD}; nahrazené a odvolané tam nejsou",
    LeadId: f"stopy vypíše rodokmen next --detail (ty s otevřenou cestou), stopy o osobě {_CARD}",
    SearchId: "hledání vypíše rodokmen search covered --source zd-… (prošlý pramen) a rodokmen status (běžící)",
    SourceId: "ID pramene zápisu ukáže rodokmen show ci-…",
    IdentificationId: "ztotožnění persony ukáže rodokmen show vy-… (mezi tím, co na ni odkazuje)",
    PlaceId: "ID místa ukáže rodokmen show tv-… nebo ci-… (v datech faktu a zápisu)",
    SurnameId: "ID příjmení ukáže rodokmen show vy-… u jména persony (surname_id)",
    MediaId: "ID souborů zápisu ukáže rodokmen show ci-… (media)",
    RepositoryId: "ID úložiště pramene ukáže rodokmen show zd-… (repository)",
}
_NO_COMMAND = "takové ID v databázi není; ověř, odkud ho máš"


def id_hint(cls: type[EntityId]) -> str:
    """Where to find an ID of this kind, said after one that was wrong or missing."""
    return _ID_HINTS.get(cls, _NO_COMMAND)


def id_hint_for(text: str) -> str | None:
    """`id_hint` of the kind the text looks like, by its prefix; None without a known one."""
    cls = ID_CLASSES.get(text[:2])
    return None if cls is None else id_hint(cls)


def missing_id(id: EntityId, hint: str | None = None) -> RodokmenError:
    """The error of an ID that is not in the database."""
    return RodokmenError("not_found", f"{id} v databázi není.", hint=hint or id_hint(type(id)))


class WriteResult(Frozen):
    written: tuple[str, ...] = ()  # relative paths, sorted
    deleted: tuple[str, ...] = ()


type _Changes = Mapping[PurePosixPath, Entity | None]  # the entity to write to the file, None = delete the file


@dataclass
class _Pending:
    """What a transaction has collected; shared by `Transaction` (fills it) and `Store` (writes it)."""

    changes: dict[PurePosixPath, Entity | None] = field(default_factory=dict[PurePosixPath, Entity | None])
    redirects: list[IdRedirect] = field(default_factory=list[IdRedirect])
    old_urls: list[OldUrl] = field(default_factory=list[OldUrl])
    # the lists as a renumber rewrote them; None = as on the disk (else they are only appended to)
    all_redirects: tuple[IdRedirect, ...] | None = None
    all_old_urls: tuple[OldUrl, ...] | None = None
    result: WriteResult | None = None


class Transaction:
    """Collects changes; nothing touches the disk until the `with` block of `Store.transaction` ends.

    The write lock is held for the whole block, so what `get` returns is still current when the changes are
    written: read, change and `put` an entity in one block and no other process's change of it is lost."""

    def __init__(self, store: "Store", pending: _Pending) -> None:
        self._store = store
        self._pending = pending
        self._index_floor: Callable[[str], int] | None = None
        self._held: dict[str, int] = {}  # highest number per prefix it put, handed out or reserved
        self._reserved: dict[str, deque[int]] = {}  # taken from the counter, not handed out yet

    @property
    def root(self) -> Path:
        return self._store.root

    def new_id[I: EntityId](self, cls: type[I], block: int = 1) -> I:
        """A fresh ID; it is used up even when the transaction fails (the counter only grows). Who is going to need
        more of them says how many in `block`: they are taken from the counter at once, the next calls hand them out.

        When it is taken from the counter, it is above every ID in the index and every ID this transaction holds: the
        explicit puts (the conversion writes existing IDs) and the IDs handed out or reserved before. The index is
        scanned once per transaction. An ID from the reserve is not compared with the puts made since: who puts IDs
        of its own does not ask for a block."""
        reserved = self._reserved.setdefault(cls.prefix, deque())
        if reserved:
            return numbered(cls, reserved.popleft())
        if self._index_floor is None:
            self._index_floor = self._store.index_floor()
        index = self._index_floor
        id = self._store.allocate(cls, lambda prefix: max(index(prefix), self._held.get(prefix, 0)), block)
        reserved.extend(range(id.number + 1, id.number + block))
        self._held[cls.prefix] = id.number + block - 1
        return id

    def get(self, id: EntityId) -> Entity:
        """The entity as this transaction leaves it so far: what it `put`, else the file on the disk. An entity it
        deleted, or one that does not exist, raises `not_found`."""
        return _get(self._store.root, id, self._pending.changes)

    def site_text(self, key: SiteTextKey) -> SiteText | None:
        """The text as this transaction leaves it so far; None when the project has none."""
        rel = entity_path(EntityKind.SITE_TEXT, key.value)
        if rel not in self._pending.changes:
            return self._store.site_text(key)
        e = self._pending.changes[rel]
        assert e is None or isinstance(e, SiteText)
        return e

    def entities(self) -> tuple[Entity, ...]:
        """What it has `put` and not deleted since."""
        return tuple(e for e in self._pending.changes.values() if e is not None)

    def put(self, e: Entity) -> None:
        """Create or replace an entity; any ID is allowed (the conversion writes existing ones)."""
        self._pending.changes[entity_path(kind_of(e), entity_key(e))] = e
        self._hold(entity_key(e))

    def _hold(self, key: str) -> None:
        try:
            i = parse_id(key)
        except ValueError:  # a site text key
            return
        self._held[i.prefix] = max(self._held.get(i.prefix, 0), i.number)
        if i.number in (reserved := self._reserved.get(i.prefix, ())):
            self._reserved[i.prefix] = deque(n for n in reserved if n != i.number)

    def delete(self, key: EntityId | SiteTextKey) -> None:
        """Delete the files of an ID (both `vz` twins if the database has them) or of a site text; `not_found` when
        there is none, neither on the disk nor put by this transaction."""
        changes = self._pending.changes
        found = False
        for rel in _candidates(key):
            if (self._store.root / rel).exists():
                changes[rel] = None
            elif changes.pop(rel, None) is None:  # else created and deleted in this transaction
                continue
            found = True
        if not found:
            hint = id_hint(type(key) if isinstance(key, EntityId) else EntityId)
            raise RodokmenError("not_found", f"{key} v databázi není, nemám co smazat.", hint)

    def add_redirect(self, r: IdRedirect) -> None:
        self._pending.redirects.append(r)

    def redirects(self) -> tuple[IdRedirect, ...]:
        """The redirects as this transaction leaves them so far: those on the disk and the added ones."""
        old = self._pending.all_redirects
        return (*(self._store.redirects() if old is None else old), *self._pending.redirects)

    def add_old_url(self, u: OldUrl) -> None:
        self._pending.old_urls.append(u)

    def old_urls(self) -> tuple[OldUrl, ...]:
        """The old URLs as this transaction leaves them so far, like `redirects`."""
        old = self._pending.all_old_urls
        return (*(self._store.old_urls() if old is None else old), *self._pending.old_urls)

    def rewrite_lists(self, redirects: tuple[IdRedirect, ...], old_urls: tuple[OldUrl, ...]) -> None:
        """Replace both lists, with what this transaction added (`redirects`, `old_urls`); only for a change of an ID
        they name, else they only grow."""
        self._pending.all_redirects, self._pending.all_old_urls = redirects, old_urls
        self._pending.redirects.clear()
        self._pending.old_urls.clear()

    @property
    def result(self) -> WriteResult:
        """The files written and deleted; known only after the block, also when it ended with `write_unfinished`."""
        if self._pending.result is None:
            raise RuntimeError("transakce ještě není zapsaná")
        return self._pending.result


class Store:
    """The data of one project.

    Reads take no write lock. `open` finishes an interrupted commit and refreshes the index under the lock, so a
    store starts from a whole state; later writes of other processes show up as they come. A single read is always
    whole (a file is replaced atomically, a query sees committed rows only), but two reads may fall on both sides
    of a write. A query composed of more reads therefore runs inside `read()`: it sees the state before a
    concurrent write, or after it, never a mix of the two."""

    def __init__(self, project: Project, conn: sqlite3.Connection, lock_timeout_s: float) -> None:
        self._project = project
        self._conn = conn
        self._lock_timeout_s = lock_timeout_s
        self._id_dir: Path | None = None

    @classmethod
    def open(cls, project: Project, *, lock_timeout_s: float = 30.0) -> "Store":
        """Open the index; under the write lock finish an interrupted commit and refresh the index."""
        with write_lock(project.root, lock_timeout_s):  # also around `open_index`: it may replace the index file
            with busy_as_locked():
                conn = open_index(project.root, lock_timeout_s)
            try:
                _recover(conn, project.root)
            except BaseException:
                conn.close()
                raise
        return cls(project, conn, lock_timeout_s)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @property
    def root(self) -> Path:
        return self._project.root

    @property
    def config(self) -> ProjectConfig:
        return self._project.config

    @property
    def conn(self) -> sqlite3.Connection:
        """The index, for read-only queries."""
        return self._conn

    # --- reads -------------------------------------------------------------------------------------------------

    @contextlib.contextmanager
    def read(self) -> Generator[None]:
        """One state for all reads in the block, of the index and of the files (one SQLite transaction).

        The block holds the shared lock of the index and a commit needs the exclusive one before it touches the
        first file: a writer waits for the block to end, so keep it short and never write inside it. May nest.
        (Not covered: files changed by hand, and the rest of a crashed commit finished by another process.)"""
        if self._conn.in_transaction:
            yield
            return
        with busy_as_locked():
            self._conn.execute("begin deferred")
            try:
                self._conn.execute("select 1 from meta").fetchone()  # the first read takes the lock, not `begin`
                yield
            finally:
                self._conn.execute("rollback")  # nothing was written

    def data_version(self) -> tuple[int, int]:
        """Differs from an earlier one whenever the index has changed since, by this connection or another one.
        Files changed past the index show only after the next transaction has started."""
        with busy_as_locked():
            (others,) = self._conn.execute("pragma data_version").fetchone()  # grows with commits of other connections
        return int(others), self._conn.total_changes

    def get(self, id: EntityId) -> Entity:
        return _get(self.root, id, {})

    def get_as[E: Entity](self, cls: type[E], id: EntityId) -> E:
        e = self.get(id)
        if not isinstance(e, cls):
            wanted = cast(type[EntityId], cls.model_fields["id"].annotation)
            message = f"{id} je {type(e).__name__}, ne {cls.__name__}."
            raise RodokmenError("wrong_kind", message, hint=id_hint(wanted))
        return e

    def site_text(self, key: SiteTextKey) -> SiteText | None:
        rel = entity_path(EntityKind.SITE_TEXT, key.value)
        if not (self.root / rel).exists():
            return None
        e = _read(self.root, rel)
        assert isinstance(e, SiteText)
        return e

    def iter(self, kind: EntityKind) -> Iterator[Entity]:
        """Entities of one kind, IDs in numeric order."""
        folder = self.root / DATA_DIR / kind.value
        if not folder.is_dir():
            return
        rels = (PurePosixPath(DATA_DIR, kind.value, f.name) for f in folder.iterdir())
        keyed = sorted(((p, parse_entity_path(p)) for p in rels), key=lambda t: id_key(t[1][1] if t[1] else ""))
        for rel, parsed in keyed:
            if parsed is not None:
                yield _read(self.root, rel)

    def redirects(self) -> tuple[IdRedirect, ...]:
        return self._read_list(ID_REDIRECTS, decode_redirects)

    def old_urls(self) -> tuple[OldUrl, ...]:
        return self._read_list(OLD_URLS, decode_old_urls)

    def integrity(self) -> tuple[Violation, ...]:
        with busy_as_locked():
            return check_integrity(self._conn)

    # --- writes ------------------------------------------------------------------------------------------------

    @contextlib.contextmanager
    def transaction(self) -> Generator[Transaction]:
        """Collect changes in the block and write them all at its end, or none (an exception inside the block,
        a broken rule, a held lock).

        The write lock is taken before the block and held until its end (see `Transaction`): other writers and
        `Store.open` wait meanwhile, so do only the work of the write in it and do not open another store or
        transaction of the project inside."""
        if self._conn.in_transaction:
            raise RuntimeError("zápis uvnitř Store.read() by čekal sám na sebe")
        with write_lock(self.root, self._lock_timeout_s):
            _recover(self._conn, self.root)
            pending = _Pending()
            yield Transaction(self, pending)
            pending.result = self._commit(pending)

    def index_floor(self) -> Callable[[str], int]:
        """Highest ID number per prefix in the index (one scan; see `ids.index_floor`)."""
        return index_floor(self._conn)

    def raise_counter(self, prefix: str, n: int) -> None:
        """Raise the shared counter of `prefix` to at least `n` (never lowers it)."""
        if self._id_dir is None:
            self._id_dir = id_state_dir(self.root)
        IdAllocator(self._id_dir, lambda _: 0).raise_to(prefix, n)

    def allocate[I: EntityId](self, cls: type[I], floor: Callable[[str], int] | None = None, block: int = 1) -> I:
        """A fresh ID above `floor` (default: the index) and the shared counter; `block` as in `IdAllocator.next`."""
        if self._id_dir is None:
            self._id_dir = id_state_dir(self.root)
        return IdAllocator(self._id_dir, floor if floor is not None else self.index_floor()).next(cls, block)

    def _commit(self, pending: _Pending) -> WriteResult:
        """Run under the write lock, over the index refreshed under the same lock."""
        changes = pending.changes
        rewritten = pending.all_redirects is not None or pending.all_old_urls is not None
        if not (changes or pending.redirects or pending.old_urls or rewritten):
            return WriteResult()
        self._check_twins(changes)
        root = self.root
        lists = self._lists(pending)
        deletes = tuple(sorted((p for p, e in changes.items() if e is None), key=str))
        puts = sorted(((p, e) for p, e in changes.items() if e is not None), key=lambda t: str(t[0]))
        writes = tuple(sorted([*((p, encode_entity(e)) for p, e in puts), *lists], key=lambda t: str(t[0])))
        result = WriteResult(written=tuple(str(p) for p, _ in writes), deleted=tuple(map(str, deletes)))
        committed = False
        try:
            with transaction(self._conn, exclusive=True):  # see `read`
                before = check_integrity(self._conn)
                for rel in deletes:  # first: a put of a `vz` twin must not read a file that goes away
                    apply(self._conn, rel, None)
                    self._conn.execute("delete from file where path = ?", (str(rel),))
                for rel, e in puts:
                    apply(self._conn, rel, e)
                for rel, data in lists:
                    apply_list(self._conn, rel, data)
                _gate(before, check_integrity(self._conn))
                commit_files(root, writes, deletes, keep_journal=True)
                committed = True
                for rel, data in writes:
                    record_file(self._conn, rel, (root / rel).stat(), hashlib.sha256(data).hexdigest())
            clear_journal(root)  # only now: until the index commits, the next open re-checks these files
        except Exception as exc:
            # `_recover` left no journal, so one that is there now is ours: `commit_files` got past its commit point
            if not (committed or (root / JOURNAL).exists()):
                raise
            pending.result = result
            raise _unfinished(exc) from exc
        return result

    def _check_twins(self, changes: _Changes) -> None:
        """Reject a write that would put one ID in two files (`vz` as ParentChild and Couple).

        Checked here, before the index sees the changes: `index.apply` re-reads a twin from disk, so a twin that is
        only pending would be lost from the index and the gate would not see `duplicate_id`. When both twins are
        already on the disk and the write changes only one of them, the index follows and the gate decides
        (plan 2 decision 5: it must remove a violation)."""
        ids = {e.id for e in changes.values() if e is not None and not isinstance(e, SiteText)}
        for id in sorted(ids, key=id_key):
            if len(_candidates(id)) < 2:
                continue
            paths = _paths(self.root, id, changes)
            put = [p for p in paths if p in changes]
            if len(paths) > 1 and (len(put) > 1 or not (self.root / put[0]).exists()):
                raise RodokmenError(
                    "integrity",
                    f"Zápis by porušil integritu: ID {id} by bylo ve více souborech: {', '.join(map(str, paths))}"
                    " (duplicate_id)",
                    hint=_FIX_WRITE,
                )

    def _lists(self, pending: _Pending) -> list[tuple[PurePosixPath, bytes]]:
        """New bytes of the list files the transaction changes."""
        out: list[tuple[PurePosixPath, bytes]] = []
        if pending.redirects or pending.all_redirects is not None:
            redirects = self.redirects() if pending.all_redirects is None else pending.all_redirects
            out.append((ID_REDIRECTS, encode_redirects((*redirects, *pending.redirects))))
        if pending.old_urls or pending.all_old_urls is not None:
            old_urls = self.old_urls() if pending.all_old_urls is None else pending.all_old_urls
            out.append((OLD_URLS, encode_old_urls((*old_urls, *pending.old_urls))))
        return out

    def _read_list[T](self, rel: PurePosixPath, decode: Callable[[bytes], tuple[T, ...]]) -> tuple[T, ...]:
        path = self.root / rel
        if not path.exists():
            return ()
        try:
            return decode(path.read_bytes())
        except Exception as exc:  # like `_read`: OSError, any validator error – the file is broken
            raise _broken(rel, exc) from exc


def _get(root: Path, id: EntityId, changes: _Changes) -> Entity:
    paths = _paths(root, id, changes)
    if not paths:
        raise missing_id(id)
    if len(paths) > 1:
        raise RodokmenError(
            "duplicate_id", f"{id} je ve více souborech: {', '.join(map(str, paths))}.", hint=_FIX_FIRST
        )
    return changes.get(paths[0]) or _read(root, paths[0])


def _paths(root: Path, id: EntityId, changes: _Changes) -> list[PurePosixPath]:
    """Files that hold the ID once the changes are written."""
    return [p for p in _candidates(id) if (changes[p] is not None if p in changes else (root / p).exists())]


def _read(root: Path, rel: PurePosixPath) -> Entity:
    parsed = parse_entity_path(rel)
    assert parsed is not None
    try:
        return decode_entity(parsed[0], (root / rel).read_bytes())
    except Exception as exc:  # like `index._load`: OSError, any validator error – the file is broken
        raise _broken(rel, exc) from exc


def _recover(conn: sqlite3.Connection, root: Path) -> None:
    """Finish an interrupted commit and refresh the index. The files of that commit may be newer than the index
    although their stamp (mtime, size) matches the recorded one (coarse mtime): their stamps are forgotten, so
    `refresh` hashes them again."""

    recover(
        root, before_clear=lambda targets: forget_stamps(conn, targets)
    )  # committed before the journal goes: a crash between keeps it
    refresh(conn, root)


def _gate(before: tuple[Violation, ...], after: tuple[Violation, ...]) -> None:
    known = {v.identity for v in before}
    added = [v for v in after if v.identity not in known]
    if added:
        raise RodokmenError("integrity", "Zápis by porušil integritu: " + _messages(added), hint=_fix_write(added))
    if before and {v.identity for v in after} == known:
        raise RodokmenError(
            "integrity", "Databáze má porušenou integritu a zápis ji neopravuje: " + _messages(before), _FIX_FIRST
        )


def _fix_write(added: list[Violation]) -> str:
    """The advice of the rules that have one of their own, each once."""
    own = dict.fromkeys(v.hint for v in added if v.hint and v.hint != HINT)
    return "; ".join([_FIX_WRITE, *own])


def _unfinished(exc: Exception) -> RodokmenError:
    cause = exc.__cause__ or exc  # a RodokmenError made of a low-level one may claim that nothing was written
    return RodokmenError(
        WRITE_UNFINISHED,
        "Data jsou bezpečně uložená, jen zápis neproběhl do konce; dokončí ho příští příkaz rodokmen "
        f"({type(cause).__name__}: {cause}).",
        hint="neposílej to znovu, zapsalo by se to dvakrát; pokračuj dalším příkazem",
    )


def _messages(vs: tuple[Violation, ...] | list[Violation]) -> str:
    return "; ".join(v.message for v in vs)


def _broken(rel: PurePosixPath, exc: Exception) -> RodokmenError:
    message = (exc.strerror or str(exc)) if isinstance(exc, OSError) else (str(exc) or type(exc).__name__)
    return RodokmenError("invalid_file", f"soubor {rel} nejde načíst: {message}", hint=f"oprav {rel}")


def _candidates(key: EntityId | SiteTextKey) -> list[PurePosixPath]:
    """Every file that may hold the key: more than one only for `vz`."""
    if isinstance(key, SiteTextKey):
        return [entity_path(EntityKind.SITE_TEXT, key.value)]
    return [entity_path(kind, key) for kind in kinds_for_prefix(key.prefix)]
