"""`media add`: facts of a file, its draft and the write, on an invented family."""

import contextlib
import hashlib
import threading
import unicodedata
from collections.abc import Callable, Generator, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.config import ProjectConfig
from rodokmen.model.enums import MediaKind, SearchResult
from rodokmen.model.ids import Agent, MediaId, SearchId
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.lists import IdRedirect
from rodokmen.model.log import MediaLog
from rodokmen.model.research import Search
from rodokmen.model.values import Region
from rodokmen.project import load_project
from rodokmen.research.current import SEARCH_ENV, set_current_search
from rodokmen.storage import store as store_module
from rodokmen.storage.log import read_log
from rodokmen.storage.store import Store
from rodokmen.write.apply import apply_finding
from rodokmen.write.finding import Draft, Finding
from rodokmen.write.media import add_media, media_draft, media_facts, store_media
from tests.factories import attr, search, source
from tests.project import make_project, open_store

CONTENT = b"scan of the Novak baptism"


NOW = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
RUNNING = SearchId("hl-0001")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv(SEARCH_ENV, raising=False)
    root = tmp_path / "p"
    make_project(root, source("zd-0001"), search("hl-0001"), search("hl-0002", SearchResult.FOUND))
    return root


@pytest.fixture
def store(root: Path) -> Iterator[Store]:
    with open_store(load_project(root)) as store:
        yield store


def add(store: Store, path: Path, derived_from: MediaId | None = None, found: str | None = None) -> MediaId:
    return add_media(
        store,
        path,
        MediaKind.SCAN,
        found=found,
        why=None,
        derived_from=derived_from,
        region=None,
        publish=False,
        by=Agent("claude"),
        now=NOW,
    )


def scan(root: Path, rel: str = "vyzkum/x/1.jpg", content: bytes = CONTENT) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def error_code(run: Callable[[], object]) -> str:
    with pytest.raises(RodokmenError) as caught:
        run()
    return caught.value.code


def test_facts_of_a_file(root: Path) -> None:
    content = bytes(range(256)) * 10_000  # longer than one block of the hash
    facts = media_facts(root, scan(root, content=content))
    assert facts.path == "vyzkum/x/1.jpg"
    assert facts.sha256 == hashlib.sha256(content).hexdigest()
    assert facts.size == len(content)
    assert facts.mime == "image/jpeg"


def test_a_relative_path_is_in_the_project_and_an_unknown_type_is_a_stream(root: Path) -> None:
    scan(root, "vyzkum/x/dump.zzz9")
    facts = media_facts(root, Path("vyzkum/x/dump.zzz9"))
    assert (facts.path, facts.mime) == ("vyzkum/x/dump.zzz9", "application/octet-stream")


def test_a_path_outside_the_project_is_refused(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(CONTENT)
    link = root / "vyzkum" / "link.jpg"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)
    for path in (outside, link, root / ".." / "outside.jpg"):
        assert error_code(lambda p=path: media_facts(root, p)) == "bad_path"


def test_a_missing_file_and_a_folder_are_refused(root: Path) -> None:
    for path in (root / "nothing.jpg", root / "data"):
        assert error_code(lambda p=path: media_facts(root, p)) == "bad_path"


def test_draft(root: Path) -> None:
    region = Region(x=1, y=2, width=3, height=4)
    draft = media_draft(
        root,
        scan(root),
        MediaKind.CROP,
        found="křest Jana Nováka",
        why=None,
        derived_from=MediaId("so-000001"),
        region=region,
        publish=True,
    )
    assert draft.kind is EntityKind.MEDIA
    assert draft.data == {
        "kind": "crop",
        "path": "vyzkum/x/1.jpg",
        "sha256": hashlib.sha256(CONTENT).hexdigest(),
        "size": len(CONTENT),
        "mime": "image/jpeg",
        "found": "křest Jana Nováka",
        "derived_from": "so-000001",
        "region": {"x": 1, "y": 2, "width": 3, "height": 4},
        "publish": True,
    }


def test_add_stores_the_file_in_the_running_search(root: Path, store: Store) -> None:
    set_current_search(root, RUNNING)
    id = add(store, scan(root), found="@Jan")  # not a local key
    media = store.get_as(MediaFile, id)
    assert (media.path, media.sha256) == ("vyzkum/x/1.jpg", hashlib.sha256(CONTENT).hexdigest())
    assert (media.found, media.attribution.by, media.attribution.at) == ("@Jan", "claude", NOW)
    found = store.get_as(Search, RUNNING)
    assert found.media == (id,)
    assert found.attribution.changed == NOW
    assert list(read_log(root)) == [
        MediaLog(event="media", at=NOW, search=RUNNING, media=id, path="vyzkum/x/1.jpg", found="@Jan")
    ]


@pytest.mark.parametrize("current", [None, "hl-0002", "hl-0099"])  # no search, an ended one, a gone one
def test_add_without_a_running_search(root: Path, store: Store, current: str | None) -> None:
    set_current_search(root, None if current is None else SearchId(current))
    id = add(store, scan(root))
    assert store.get_as(MediaFile, id).path == "vyzkum/x/1.jpg"
    assert store.get_as(Search, SearchId("hl-0002")).media == ()
    assert list(read_log(root)) == []


def test_the_same_content_is_stored_once(root: Path, store: Store) -> None:
    id = add(store, scan(root))
    with pytest.raises(RodokmenError) as caught:
        add(store, scan(root, "vyzkum/y/copy.jpg"))
    assert (caught.value.code, caught.value.hint) == ("media_exists", f"použij {id}; popis doplní rodokmen edit {id}")


def test_derived_from_must_exist(root: Path, store: Store) -> None:
    assert error_code(lambda: add(store, scan(root), derived_from=MediaId("so-000999"))) == "not_found"
    original = add(store, scan(root))
    crop = add(store, scan(root, "vyzkum/x/2.jpg", b"crop"), derived_from=original)
    assert store.get_as(MediaFile, crop).derived_from == original


def nearly_full() -> MediaFile:
    """A stored file that leaves one byte of a 1 GB limit."""
    return MediaFile(
        id=MediaId("so-000001"),
        kind=MediaKind.SCAN,
        path="vyzkum/big.tif",
        sha256="0" * 64,
        size=1000**3 - 1,
        mime="image/tiff",
        attribution=attr(),
    )


@pytest.fixture
def full(tmp_path: Path) -> Iterator[Store]:
    config = ProjectConfig(data_format=1, name="Test", media_limit_gb=1)
    project = make_project(tmp_path / "full", nearly_full(), config=config)
    with open_store(project) as store:
        yield store


def test_the_limit_counts_the_stored_files(full: Store) -> None:
    assert error_code(lambda: add(full, scan(full.root))) == "media_limit"
    assert len(list(full.iter(EntityKind.MEDIA))) == 1


ORIGIN = "https://archiv.example/d/12/46"


def add_disk_only(store: Store, path: Path, kind: MediaKind = MediaKind.SCAN, origin: str | None = ORIGIN) -> MediaId:
    return store_media(
        store,
        path,
        kind,
        found=None,
        why=None,
        derived_from=None,
        region=None,
        publish=False,
        origin=origin,
        disk_only=True,
        by=Agent("claude"),
        now=NOW,
    ).media


def test_a_scan_kept_only_on_the_disk_does_not_count_to_the_limit(full: Store) -> None:
    media = full.get_as(MediaFile, add_disk_only(full, scan(full.root)))
    assert (media.disk_only, media.origin, media.sha256) == (True, ORIGIN, hashlib.sha256(CONTENT).hexdigest())
    assert error_code(lambda: add(full, scan(full.root, "vyzkum/x/2.jpg", b"another"))) == "media_limit"


def test_a_scan_kept_only_on_the_disk_needs_a_link_and_is_no_crop(root: Path, store: Store) -> None:
    assert error_code(lambda: add_disk_only(store, scan(root), origin=None)) == "invalid_draft"
    assert error_code(lambda: add_disk_only(store, scan(root), MediaKind.CROP)) == "invalid_draft"


def finding(root: Path, *paths: Path) -> Finding:
    """A finding with a person and a file draft of each path, as plan 5 sends it to `write`."""
    drafts = [
        media_draft(root, p, MediaKind.SCAN, found=None, why=None, derived_from=None, region=None, publish=False)
        for p in paths
    ]
    return Finding(drafts=(Draft(kind=EntityKind.PERSON, data={"sex": "M", "life": "deceased"}), *drafts))


def write(store: Store, what: Finding) -> str:
    """The error code of `apply_finding` that wrote nothing."""

    def files() -> list[Path]:
        return sorted((store.root / "data").rglob("*.json"))

    before = files()
    code = error_code(lambda: apply_finding(store, what, Agent("claude"), NOW))
    assert files() == before
    return code


def test_write_does_not_store_an_existing_file_again(root: Path, store: Store) -> None:
    add(store, scan(root))
    assert write(store, finding(root, scan(root, "vyzkum/y/copy.jpg"))) == "media_exists"


def test_write_does_not_store_one_file_twice_in_a_finding(root: Path, store: Store) -> None:
    assert write(store, finding(root, scan(root), scan(root, "vyzkum/y/copy.jpg"))) == "media_exists"


def test_write_keeps_the_limit(full: Store) -> None:
    assert write(full, finding(full.root, scan(full.root))) == "media_limit"


def test_write_stores_new_files(root: Path, store: Store) -> None:
    result = apply_finding(store, finding(root, scan(root)), Agent("claude"), NOW)
    assert store.get_as(MediaFile, MediaId(result.created["#2"])).path == "vyzkum/x/1.jpg"


def test_write_without_files_does_not_read_them(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(kind: EntityKind) -> Iterator[Entity]:
        raise AssertionError(f"reads all of {kind}")

    monkeypatch.setattr(store, "iter", forbidden)
    apply_finding(store, finding(store.root), Agent("claude"), NOW)


def while_another_writes(store: Store, mine: MediaFile, path: Path) -> list[str]:
    """`add_media` of `path` in a second session that starts while the first one holds the write lock and, before
    it releases it, stores `mine` in the running search. Returns what the second one got."""
    ready, go = threading.Event(), threading.Event()
    got: list[str] = []

    def second() -> None:
        with open_store(load_project(store.root)) as other:
            ready.set()
            go.wait()
            try:
                got.append(add(other, path))
            except RodokmenError as err:
                got.append(err.code)

    thread = threading.Thread(target=second)
    thread.start()
    assert ready.wait(timeout=5)
    reached = threading.Event()
    real = store_module.write_lock

    @contextlib.contextmanager
    def announced(root: Path, timeout_s: float = 30.0) -> Generator[None]:
        if threading.current_thread() is thread:
            reached.set()
        with real(root, timeout_s):
            yield

    with pytest.MonkeyPatch.context() as m, store.transaction() as tx:
        m.setattr(store_module, "write_lock", announced)
        go.set()
        assert reached.wait(timeout=5)  # the second one is at the lock this session holds
        found = tx.get(RUNNING)
        assert isinstance(found, Search)
        tx.put(mine)
        tx.put(evolve(found, media=(*found.media, mine.id)))
    thread.join(timeout=10)
    return got


def stored(root: Path, path: Path) -> MediaFile:
    facts = media_facts(root, path)
    return MediaFile(id=MediaId("so-000001"), kind=MediaKind.SCAN, attribution=attr(), **facts.model_dump())


def test_two_sessions_cannot_store_one_file_twice(root: Path, store: Store) -> None:
    set_current_search(root, RUNNING)
    path = scan(root)
    assert while_another_writes(store, stored(root, path), path) == ["media_exists"]
    assert store.get_as(Search, RUNNING).media == (MediaId("so-000001"),)


def test_two_sessions_do_not_lose_each_others_files(root: Path, store: Store) -> None:
    set_current_search(root, RUNNING)
    mine = stored(root, scan(root))
    (second,) = while_another_writes(store, mine, scan(root, "vyzkum/x/2.jpg", b"another"))
    assert store.get_as(Search, RUNNING).media == (mine.id, MediaId(second))


# --- files that must not be stored -------------------------------------------------------------------------------

PRIVATE = (
    "soukrome/a.jpg",
    "SOUKROME/a.jpg",
    "data/a.jpg",
    "log/a.jpg",
    ".rodokmen/a.jpg",
    "rodokmen.toml",
    "Rodokmen.TOML",
    "vyzkum/.skryte/a.jpg",
    ".gitignore",
)


@pytest.mark.parametrize("rel", PRIVATE)
def test_private_and_hidden_files_are_refused(root: Path, rel: str) -> None:
    path = root / rel
    if not path.exists():
        scan(root, rel)
    for asked in (path, Path(rel), Path("vyzkum", "..", rel)):
        assert error_code(lambda p=asked: media_facts(root, p)) == "bad_path"


def test_a_symlink_to_or_from_a_private_folder_is_refused(root: Path, store: Store) -> None:
    secret, public = scan(root, "soukrome/a.jpg", b"secret"), scan(root)
    to_file, to_folder = root / "vyzkum" / "a.jpg", root / "vyzkum" / "slozka"
    to_file.symlink_to(secret)
    to_folder.symlink_to(root / "soukrome")
    from_private = root / "soukrome" / "b.jpg"
    from_private.symlink_to(public)
    for path in (to_file, to_folder / "a.jpg", from_private):
        assert error_code(lambda p=path: media_facts(root, p)) == "bad_path"
        assert write(store, raw_finding(path.relative_to(root).as_posix(), path.read_bytes())) == "bad_path"


def raw_finding(path: str, content: bytes, changes: dict[str, JsonValue] | None = None) -> Finding:
    """A hand-written draft of a file: nothing has looked at the disk yet."""
    data: dict[str, JsonValue] = {
        "kind": "scan",
        "path": path,
        "sha256": hashlib.sha256(content).hexdigest(),
        "size": len(content),
        "mime": "image/jpeg",
        "publish": True,
    }
    return Finding(drafts=(Draft(kind=EntityKind.MEDIA, data=data | (changes or {})),))


@pytest.mark.parametrize("rel", ["soukrome/a.jpg", "Soukrome/a.jpg", "./data/a.jpg", "vyzkum/.a.jpg"])
def test_write_refuses_a_private_file(root: Path, store: Store, rel: str) -> None:
    scan(root, rel)
    assert write(store, raw_finding(rel, CONTENT)) == "bad_path"


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"sha256": "0" * 64}, "media_mismatch"),
        ({"size": 1}, "media_mismatch"),
        ({"path": "vyzkum/x/neni.jpg"}, "bad_path"),
    ],
)
def test_write_compares_a_draft_with_the_file(
    root: Path, store: Store, changes: dict[str, JsonValue], code: str
) -> None:
    scan(root)
    assert write(store, raw_finding("vyzkum/x/1.jpg", CONTENT, changes)) == code
    apply_finding(store, raw_finding("vyzkum/x/1.jpg", CONTENT), Agent("claude"), NOW)


def test_a_current_search_under_its_old_id_gets_the_file(root: Path, store: Store) -> None:
    with store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=SearchId("hl-0099"), new=(RUNNING,)))
    set_current_search(root, SearchId("hl-0099"))
    id = add(store, scan(root))
    assert store.get_as(Search, RUNNING).media == (id,)


@pytest.mark.parametrize(
    ("stored", "again"),
    [
        ("vyzkum/x/Snimek.jpg", "vyzkum/x/SNIMEK.JPG"),
        ("vyzkum/x/žeň.jpg", unicodedata.normalize("NFD", "vyzkum/x/žeň.jpg")),
    ],
)
def test_one_file_under_another_spelling_of_its_path_is_stored_once(
    root: Path, store: Store, stored: str, again: str
) -> None:
    """The content has changed since, so only the path can tell that it is the same file."""
    first = add(store, scan(root, stored))
    if not (root / again).exists():
        pytest.skip("tenhle disk obě jména rozlišuje")
    (root / again).write_bytes(b"edited since")
    with pytest.raises(RodokmenError) as e:
        add(store, root / again)
    assert e.value.code == "media_exists" and str(first) in e.value.message


def test_a_changed_file_under_its_own_path_is_not_a_second_record(root: Path, store: Store) -> None:
    first = add(store, scan(root))
    with pytest.raises(RodokmenError) as e:
        add(store, scan(root, content=b"edited since"))
    assert e.value.code == "media_exists" and str(first) in e.value.message
    assert e.value.hint is not None and "sha256" in e.value.hint


def test_two_files_that_differ_in_case_are_two_on_a_disk_that_tells_them_apart(root: Path, store: Store) -> None:
    add(store, scan(root, "vyzkum/x/a.jpg"))
    if (root / "vyzkum/x/A.JPG").exists():
        pytest.skip("tenhle disk velikost písmen nerozlišuje")
    add(store, scan(root, "vyzkum/x/A.JPG", b"another one"))
