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
from rodokmen.model.text import ProjectPath, Url
from rodokmen.model.values import Region
from rodokmen.project import load_project
from rodokmen.storage.log import append_log
from rodokmen.storage.store import Store
from rodokmen.write.finding import Draft, Finding
from rodokmen.write.media_file import MediaFacts, check_media_path, file_identity, media_facts
from rodokmen.write.problems import note_failure, note_unfinished
from rodokmen.write.resolve import build_entities
from rodokmen.write.search import named_search, running_search

_GB: Final = 1000**3
_DONE: Final = "Soubor je zapsaný, znovu ho nepřidávej."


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
    facts = media_facts(root, path)
    return _draft(
        facts,
        kind,
        found=found,
        why=why,
        derived_from=derived_from,
        region=region,
        publish=publish,
        origin=origin,
        disk_only=disk_only,
    )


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
    """Store the file as a new `MediaFile`; the search `search_id` (also an ended one), or else the running current
    search, gets it and a line in the log.

    An unfinished write or a failed log is a `note`, not an error: the file is stored and adding it again
    would be refused."""
    facts = media_facts(store.root, path)  # hashing a big file outside the lock
    draft = _draft(
        facts,
        kind,
        found=found,
        why=why,
        derived_from=derived_from,
        region=region,
        publish=publish,
        origin=origin,
        disk_only=disk_only,
    )
    notes: list[str] = []
    with note_unfinished(_DONE, notes), store.transaction() as tx:
        if derived_from is not None:
            tx.get(derived_from)  # not_found
        id = tx.new_id(MediaId)
        (media,) = build_entities(Finding(drafts=(draft,)), {"#1": id}, by, now)  # no keys: a text may be "@x"
        assert isinstance(media, MediaFile)
        check_new_media(store, (media,))
        tx.put(media)
        search = running_search(tx, store.root) if search_id is None else named_search(tx, search_id)
        if search is not None:
            attribution = evolve(search.attribution, changed=now)
            tx.put(evolve(search, media=(*search.media, id), attribution=attribution))
    if search is not None:
        entry = MediaLog(event="media", at=now, search=search.id, media=id, path=facts.path, found=found)
        with note_failure(_DONE, notes):
            append_log(store.root, entry)
    return AddedMedia(
        media=id, path=facts.path, search=None if search is None else search.id, note="\n".join(notes) or None
    )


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
                "media_exists", f"Tenhle soubor už v databázi je: {old.id} ({old.path}).", f"použij {old.id}"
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


def _draft(
    facts: MediaFacts,
    kind: MediaKind,
    *,
    found: str | None,
    why: str | None,
    derived_from: MediaId | None,
    region: Region | None,
    publish: bool,
    origin: Url | None,
    disk_only: bool,
) -> Draft:
    optional = {
        "origin": origin,
        "disk_only": disk_only or None,
        "found": found,
        "why": why,
        "derived_from": None if derived_from is None else str(derived_from),
        "region": None if region is None else region.model_dump(mode="json"),
    }
    return Draft(
        kind=EntityKind.MEDIA,
        data={
            "kind": kind.value,
            **facts.model_dump(mode="json"),
            **{field: value for field, value in optional.items() if value is not None},
            "publish": publish,
        },
    )
