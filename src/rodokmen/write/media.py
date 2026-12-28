"""Files of the project as `MediaFile` entities (`media add`; plan 5 builds on `media_facts` and `media_draft`)."""

from collections.abc import Sequence
from pathlib import Path
from typing import Final

from pydantic import AwareDatetime

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import Agent, MediaId, SearchId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.log import MediaLog
from rodokmen.model.research import Search
from rodokmen.model.text import ProjectPath, Url
from rodokmen.model.values import Region
from rodokmen.project import load_project
from rodokmen.storage.log import append_log
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.finding import Draft, Finding
from rodokmen.write.media_file import MediaFacts, check_media_file, check_media_path, file_identity, media_facts
from rodokmen.write.problems import note_failure, note_unfinished
from rodokmen.write.resolve import build_entities
from rodokmen.write.search import named_search, running_search

_GB: Final = 1000**3
_DONE: Final = "Soubor je zapsaný, znovu ho nepřidávej."


class NewMedia(Frozen):
    """A file to store and what is said of it."""

    path: Path
    kind: MediaKind
    found: str | None = None
    why: str | None = None
    derived_from: MediaId | None = None
    region: Region | None = None
    publish: bool = False
    origin: Url | None = None
    disk_only: bool = False


def media_draft(
    root: Path,
    path: Path,
    kind: MediaKind,
    *,
    found: str | None,
    why: str | None,
    derived_from: MediaId | None,
    region: Region | None,
    publish: bool,
    origin: Url | None = None,
    disk_only: bool = False,
) -> Draft:
    """A new `MediaFile` of the file. Whoever writes it runs `check_new_media` first."""
    new = NewMedia(
        path=path,
        kind=kind,
        found=found,
        why=why,
        derived_from=derived_from,
        region=region,
        publish=publish,
        origin=origin,
        disk_only=disk_only,
    )
    return _draft(media_facts(root, path), new)


class AddedMedia(Frozen):
    media: MediaId
    path: ProjectPath
    search: SearchId | None  # the running search that got the file
    note: str | None  # the file is stored, but something after that failed


def add_media(
    store: Store,
    path: Path,
    kind: MediaKind,
    *,
    found: str | None,
    why: str | None,
    derived_from: MediaId | None,
    region: Region | None,
    publish: bool,
    by: Agent,
    now: AwareDatetime,
) -> MediaId:
    """`store_media` for a caller that needs only the ID. The note about what failed after the file was stored is
    dropped; `store_media` returns it."""
    return store_media(
        store,
        path,
        kind,
        found=found,
        why=why,
        derived_from=derived_from,
        region=region,
        publish=publish,
        by=by,
        now=now,
    ).media


def store_media(
    store: Store,
    path: Path,
    kind: MediaKind,
    *,
    found: str | None,
    why: str | None,
    derived_from: MediaId | None,
    region: Region | None,
    publish: bool,
    by: Agent,
    now: AwareDatetime,
    search_id: SearchId | None = None,
    origin: Url | None = None,
    disk_only: bool = False,
) -> AddedMedia:
    """`store_files` of one file."""
    new = NewMedia(
        path=path,
        kind=kind,
        found=found,
        why=why,
        derived_from=derived_from,
        region=region,
        publish=publish,
        origin=origin,
        disk_only=disk_only,
    )
    (added,) = store_files(store, (new,), by=by, now=now, search_id=search_id)
    return added


def store_files(
    store: Store, new: Sequence[NewMedia], *, by: Agent, now: AwareDatetime, search_id: SearchId | None = None
) -> tuple[AddedMedia, ...]:
    """Store the files as new `MediaFile`s, all or none; the search `search_id` (also an ended one), or else the
    running current search, gets them and a line in the log for each.

    An unfinished write or a failed log is a `note`, not an error: the files are stored and adding them again
    would be refused."""
    facts = [media_facts(store.root, item.path) for item in new]  # hashing big files outside the lock
    drafts = tuple(_draft(f, item) for f, item in zip(facts, new, strict=True))
    notes: list[str] = []
    with note_unfinished(_DONE, notes), store.transaction() as tx:
        for item in new:
            if item.derived_from is not None:
                tx.get(item.derived_from)  # not_found
        ids = tuple(tx.new_id(MediaId, block=len(new)) for _ in new)
        keys = {f"#{n}": id for n, id in enumerate(ids, start=1)}  # no keys of drafts: a text may be "@x"
        media = [e for e in build_entities(Finding(drafts=drafts), keys, by, now) if isinstance(e, MediaFile)]
        check_new_media(store, media)
        for m in media:
            tx.put(m)
        search = running_search(tx, store.root) if search_id is None else named_search(tx, search_id)
        if search is not None:
            _attach(tx, search, ids, now)
    if search is not None:
        for id, f, item in zip(ids, facts, new, strict=True):
            _log(store.root, search.id, id, f.path, item.found, now, notes)
    note = "\n".join(dict.fromkeys(notes)) or None
    to = None if search is None else search.id
    return tuple(AddedMedia(media=id, path=f.path, search=to, note=note) for id, f in zip(ids, facts, strict=True))


def record_download(
    store: Store,
    new: NewMedia,
    *,
    by: Agent,
    now: AwareDatetime,
    search_id: SearchId | None,
    overwritten: bool,
) -> AddedMedia:
    """What was just downloaded to `new.path`, for the search `search_id` or for none.

    Unlike in `store_files`, a file already stored is no error: the search gets the record there is. A file written
    over (`overwritten`) has its record changed to the new content; the content of a file found on the disk that does
    not fit its record is `media_mismatch`, somebody else changed it."""
    facts = media_facts(store.root, new.path)
    notes: list[str] = []
    with note_unfinished(_DONE, notes), store.transaction() as tx:
        old = _stored_as(store, facts)
        if old is None:
            id = tx.new_id(MediaId)
            draft = _draft(facts, new)
            (media,) = build_entities(Finding(drafts=(draft,)), {"#1": id}, by, now)
            assert isinstance(media, MediaFile)
            check_new_media(store, (media,))
            tx.put(media)
        else:
            media = _renewed(store.root, old, facts, new, overwritten)
            if media != old:
                media = evolve(media, attribution=evolve(old.attribution, changed=now))
                tx.put(media)
        search = None if search_id is None else named_search(tx, search_id)
        attached = search is not None and media.id not in search.media
        if search is not None and attached:
            _attach(tx, search, (media.id,), now)
    if search is not None and attached:
        _log(store.root, search.id, media.id, media.path, new.found, now, notes)
    to = None if search is None else search.id
    return AddedMedia(media=media.id, path=media.path, search=to, note="\n".join(notes) or None)


def _stored_as(store: Store, facts: MediaFacts) -> MediaFile | None:
    """The record of the same file, else one of the same content."""
    all = [m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile)]
    here = file_identity(store.root / facts.path)
    at = next((m for m in all if file_identity(store.root / m.path) == here), None)
    return at or next((m for m in all if m.sha256 == facts.sha256), None)


def _renewed(root: Path, old: MediaFile, facts: MediaFacts, new: NewMedia, overwritten: bool) -> MediaFile:
    said = {} if new.found is None else {"found": new.found}
    if old.sha256 == facts.sha256:
        return evolve(old, **said)
    if not overwritten:
        check_media_file(root, old)  # media_mismatch
    # what was known about the old picture need not hold for the new one, least of all that it may be published
    return evolve(
        old,
        sha256=facts.sha256,
        size=facts.size,
        mime=facts.mime,
        kind=new.kind,
        origin=new.origin or old.origin,
        disk_only=new.disk_only,
        derived_from=None,
        region=None,
        publish=False,
        publish_to_server=False,
        **said,
    )


def _attach(tx: Transaction, search: Search, media: tuple[MediaId, ...], now: AwareDatetime) -> None:
    tx.put(evolve(search, media=(*search.media, *media), attribution=evolve(search.attribution, changed=now)))


def _log(
    root: Path, search: SearchId, media: MediaId, path: str, found: str | None, now: AwareDatetime, notes: list[str]
) -> None:
    with note_failure(_DONE, notes):
        append_log(root, MediaLog(event="media", at=now, search=search, media=media, path=path, found=found))


def check_new_media(store: Store, new: Sequence[MediaFile]) -> None:
    """None of the new files is private, stored yet or comes twice, and all files that go to git keep the
    limit together.

    Call inside the transaction that puts them, before it does: the write lock keeps the answer true."""
    if not new:
        return  # nothing to read
    for media in new:
        check_media_path(store.root, Path(media.path))
    records: dict[tuple[int, int] | Path, MediaFile] = {}
    stored: dict[str, MediaFile] = {}
    total = 0
    for media in store.iter(EntityKind.MEDIA):
        assert isinstance(media, MediaFile)
        records.setdefault(file_identity(store.root / media.path), media)
        stored[media.sha256] = media
        total += _in_git(media)
    paths: dict[str, str] = {}
    for media in new:
        if old := stored.get(media.sha256):
            raise RodokmenError(
                "media_exists",
                f"Tenhle soubor už v databázi je: {old.id} ({old.path}).",
                f"použij {old.id}; popis doplní rodokmen edit {old.id}",
            )
        if media.sha256 in paths:
            raise RodokmenError(
                "media_exists",
                f"Stejný soubor je v nálezu dvakrát: {paths[media.sha256]} a {media.path}.",
                "nech jen jeden koncept; nic se nezapsalo",
            )
        if old := records.get(file_identity(store.root / media.path)):
            raise RodokmenError(
                "media_exists",
                f"Soubor {media.path} už v databázi je jako {old.id} ({old.path}), jen s jiným obsahem.",
                f"uprav v záznamu {old.id} pole sha256 a size podle disku, nebo nový obsah ulož pod jiným jménem",
            )
        paths[media.sha256] = media.path
        total += _in_git(media)
    limit_gb = load_project(store.root).config.media_limit_gb
    if total > limit_gb * _GB:
        raise RodokmenError(
            "media_limit",
            f"Soubory by dohromady měly {total / _GB:.2f} GB, limit je {limit_gb} GB.",
            "celý snímek zapiš jen na disk (--disk-only --origin ODKAZ) a necommituj ho, nebo zvyš media_limit_gb "
            "v rodokmen.toml (rozhoduje vlastník projektu)",
        )


def _in_git(media: MediaFile) -> int:
    """How many bytes of it go to git, which is what the limit is about."""
    return 0 if media.disk_only else media.size


def _draft(facts: MediaFacts, new: NewMedia) -> Draft:
    optional = {
        "origin": new.origin,
        "disk_only": new.disk_only or None,
        "found": new.found,
        "why": new.why,
        "derived_from": None if new.derived_from is None else str(new.derived_from),
        "region": None if new.region is None else new.region.model_dump(mode="json"),
    }
    return Draft(
        kind=EntityKind.MEDIA,
        data={
            "kind": new.kind.value,
            **facts.model_dump(mode="json"),
            **{field: value for field, value in optional.items() if value is not None},
            "publish": new.publish,
        },
    )
