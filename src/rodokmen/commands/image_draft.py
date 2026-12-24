"""The finding `image crop` and `image frame` hand to `rodokmen write` (nothing is written to the data here).

Two rules hold. Two records never share a path: a file the project already has gets an update of its record, not a
draft. A missing origin can be filled in later but a false one misleads: `region` is given only together with a
`derived_from` whose picture is provably (same sha256) the one that was cut.

`prepare` runs before the command writes anything (it refuses what must not be overwritten), `finish` after."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.images.ops import ImageInfo
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import MediaId, SearchId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Search
from rodokmen.model.values import Region
from rodokmen.project import load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.research.current import current_search
from rodokmen.storage.store import Store
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding
from rodokmen.write.media import media_draft
from rodokmen.write.media_file import same_file

_CUTS = (MediaKind.CROP, MediaKind.FRAME)  # only these may be overwritten: anything else is evidence of its own
_KEPT = ("origin", "author", "license", "caption", "found", "why", "publish", "publish_to_server", "restriction")


def media_concept(
    root: Path,
    path: Path,
    *,
    kind: MediaKind,
    origin: str | None = None,
    region: Region | None = None,
    derived_from: MediaId | str | None = None,
    key: str | None = None,
) -> Draft:
    """`media_draft` of the file, plus what only this caller knows; `derived_from` may be a local key `@…`."""
    plain = media_draft(root, path, kind, found=None, why=None, derived_from=None, region=region, publish=False)
    assert isinstance(plain.data, dict)
    extra = {"origin": origin, "derived_from": None if derived_from is None else str(derived_from)}
    data = plain.data | {name: value for name, value in extra.items() if value is not None}
    return Draft(kind=plain.kind, key=key, data=data)


@dataclass(frozen=True)
class Prepared:
    """What is known before the pictures are written."""

    root: Path
    records: tuple[MediaFile, ...] = ()
    replaced: frozenset[MediaId] = frozenset()  # records whose file the command is about to write
    source: str = ""  # sha256 of the picture being cut
    given: MediaFile | None = None  # what `--from` names
    notes: tuple[str, ...] = ()
    unreadable: str | None = None  # why the database cannot be read; then there is no finding at all
    originals: tuple[MediaId, ...] = ()  # records that are the very picture being cut


def prepare(root: Path, start: Path, scan: Path, targets: Sequence[Path], text: str | None) -> Prepared:
    """Read the project and resolve `--from` (`text`: an ID, or a path relative to `start`)."""
    id = None if text is None else _media_id(text)
    path = None if text is None or id is not None else _from_path(start, text, targets)
    try:
        with Store.open(load_project(root)) as store:
            records = tuple(m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile))
            given = None if id is None else store.get_as(MediaFile, id)
    except (RodokmenError, OSError) as exc:
        if isinstance(exc, RodokmenError) and exc.code == "not_found":  # a wrong --from, not a broken database
            raise
        if any(target.exists() for target in targets):  # it could be a photo or another file that only looks spare
            raise RodokmenError(
                "database_unreadable",
                f"Databázi nejde přečíst ({_reason(exc)}), takže nevím, co by příkaz přepsal; nic jsem nezapsal.",
                "Oprav databázi a spusť příkaz znovu, nebo ulož výřez pod jiným klíčem.",
            ) from exc
        return Prepared(root, unreadable=_reason(exc))
    replaced = [m for m in records if any(same_file(root / m.path, target) for target in targets)]
    for media in replaced:
        if media.kind not in _CUTS:
            raise RodokmenError(
                "usage",
                f"{media.path} je v projektu jako {media.id} ({media.kind.value}), ne výřez – příkaz by ho přepsal.",
                "Ulož výřez pod jiným klíčem (u rámečku z jinak pojmenovaného souboru).",
            )
    ids = frozenset(m.id for m in replaced)
    if given is not None and given.id in ids:
        raise _replaced_from(str(text))
    source = _sha256(scan) if scan.is_file() else ""  # a missing scan fails in the image operation
    notes: list[str] = []
    if path is not None:
        digest = _sha256(path)
        given = next((m for m in records if m.sha256 == digest and m.id not in ids), None)
        if given is None:
            where = "v databázi není" if path.is_relative_to(root.resolve()) else "je mimo projekt"
            notes.append(
                f"--from {text} se nepoužil: soubor {where}, takže z něj derived_from není. Ulož ho do projektu, "
                "přidej (rodokmen media add … --kind scan) a použij --from so-…"
            )
    originals = tuple(m.id for m in records if m.sha256 == source and m.id not in ids)
    return Prepared(root, records, ids, source, given, tuple(notes), originals=originals)


def finish(prepared: Prepared, kind: MediaKind, files: dict[str, ImageInfo]) -> tuple[Finding | None, list[str]]:
    """The finding for the files just made (local key -> file) and what to tell about it.

    The pictures exist by now, so trouble here is a note, never an error."""
    if prepared.unreadable is not None:
        return None, [
            f"Koncept pro write nevznikl, databázi nejde přečíst: {prepared.unreadable}. Obrázky jsou uložené; "
            "až to napravíš, spusť příkaz znovu"
        ]
    try:
        made = {key: media_concept(prepared.root, info.path, kind=kind, key=key).data for key, info in files.items()}
    except RodokmenError as err:
        if err.code != "bad_path":  # a zdroje/ or vyrezy/ that leads out of the project
            raise
        return None, [f"Koncept pro write nevznikl: {err.message}"]
    builder = _Builder(prepared, kind)
    for key, info in files.items():
        data = made[key]
        assert isinstance(data, dict)
        builder.add(key, info, data)
    return builder.finding()


class _Builder:
    def __init__(self, prepared: Prepared, kind: MediaKind) -> None:
        self.prepared = prepared
        self.kind = kind
        self.drafts: list[Draft] = []
        self.updates: list[Update] = []
        self.members: list[str] = []  # local keys and IDs of the files, for the running search
        self.changed: set[MediaId] = set()  # records whose picture is another one now
        self.notes: dict[str, None] = dict.fromkeys(prepared.notes)  # ordered, each once

    def note(self, text: str) -> None:
        self.notes[text] = None

    def add(self, key: str, info: ImageInfo, data: dict[str, JsonValue]) -> None:
        records = self.prepared.records
        here = [m for m in records if same_file(self.prepared.root / m.path, info.path)]
        elsewhere = [m for m in records if m.sha256 == data["sha256"] and m not in here]
        if not here:
            if elsewhere:  # `write` would refuse the draft (media_exists)
                self.note(f"stejný obsah už je jako {elsewhere[0].id} ({elsewhere[0].path})")
                given = self.prepared.given
                if given is not None and given.id != elsewhere[0].derived_from:
                    self.note(f"--from {given.id} se nepoužil: nový záznam nevzniká")
                self.members.append(str(elsewhere[0].id))
                return
            original = self._original(None)
            extra = self._provenance(original, info.region)
            self.drafts.append(Draft(kind=EntityKind.MEDIA, key=key, data=data | extra))
            self.members.append(key)
            return
        for media in here:
            self.members.append(str(media.id))
            if media.sha256 == data["sha256"]:
                self._unchanged(media, info.region)
                continue
            self._changed(media, info.region, data)
            if elsewhere:
                others = ", ".join(str(m.id) for m in elsewhere)
                self.note(f"POZOR: po úpravě {media.id} a {others} budou mít stejný obsah")

    def finding(self) -> tuple[Finding | None, list[str]]:
        updates = [*self.updates, *self._orphaned(), *self._search()]
        finding = Finding(drafts=tuple(self.drafts), updates=tuple(updates)) if self.drafts or updates else None
        return finding, list(self.notes)

    def _orphaned(self) -> list[Update]:
        """Records cut from a picture that has just changed: their region is in the old one."""
        updates: list[Update] = []
        for media in self.prepared.records:
            if media.derived_from not in self.changed or media.id in self.changed:  # the changed ones are done
                continue
            unset = ("derived_from",) if media.region is None else ("derived_from", "region")
            updates.append(Update(id=media.id, unset=unset))
            self.note(
                f"{media.id}: derived_from a region zrušeny – {media.path} vznikl ze starého obrázku "
                f"{media.derived_from}"
            )
        return updates

    def _original(self, media: MediaFile | None) -> MediaId | None:
        """`--from`; else a stored file that is the picture being cut, preferably the one the record already names."""
        if self.prepared.given is not None:
            return self.prepared.given.id
        originals = self.prepared.originals
        if not originals:
            return None
        chosen = media.derived_from if media and media.derived_from in originals else originals[0]
        assert chosen is not None
        if media is None or chosen != media.derived_from:
            self.note(f"derived_from doplněn sám: snímek, ze kterého se řezalo, je v projektu jako {chosen}")
        return chosen

    def _provenance(self, original: MediaId | None, region: Region | None) -> dict[str, JsonValue]:
        """`derived_from` and, only when that is the picture that was cut, `region`."""
        proven = original is not None and original in self.prepared.originals
        if region is not None and not proven:
            if original is None:
                self.note(
                    "Oblast (region) ani derived_from se neuloží: snímek, ze kterého se řezalo, v projektu není. "
                    "Přidej ho (rodokmen media add … --kind scan) a spusť příkaz znovu s --from so-…"
                )
            else:
                better = self.prepared.originals
                self.note(
                    f"Oblast (region) se neuloží: {original} není tentýž obrázek jako ten, ze kterého se řezalo"
                    + (
                        f"; ten je v projektu jako {better[0]}, s --from {better[0]} se uloží i oblast"
                        if better
                        else ""
                    )
                )
        extra: dict[str, JsonValue] = {}
        if original is not None:
            extra["derived_from"] = str(original)
            if proven and region is not None:
                extra["region"] = region.model_dump(mode="json")
        return extra

    def _unchanged(self, media: MediaFile, region: Region | None) -> None:
        self.note(f"{media.path} už je v projektu jako {media.id}")
        given = self.prepared.given
        if given is None or given.id == media.derived_from:
            return
        if media.derived_from is not None or given.id == media.id:
            self.note(f"--from {given.id} se nepoužil: {media.id} už má derived_from {media.derived_from}")
            return
        extra = self._provenance(given.id, region)
        unset = ("region",) if media.region is not None and "region" not in extra else ()
        self.updates.append(Update(id=media.id, set=extra, unset=unset))

    def _changed(self, media: MediaFile, region: Region | None, data: dict[str, JsonValue]) -> None:
        """Update of the record to the new content; what was bound to the old picture goes."""
        self.changed.add(media.id)
        extra = self._provenance(self._original(media), region)
        new = {name: data[name] for name in ("sha256", "size", "mime")} | extra
        old = media.model_dump(mode="json")
        changed = {name: value for name, value in new.items() if value != old[name]}
        unset = [name for name in ("derived_from", "region") if old[name] is not None and name not in extra]
        self.note(
            f"POZOR: {media.path} je v databázi jako {media.id} a teď má jiný obsah – nález starý záznam upraví. "
            f"Všechno, co cituje {media.id}, pak ukáže nový obrázek"
        )
        if media.derived_from is not None and extra.get("derived_from") != str(media.derived_from):
            self.note(f"Původní originál {media.derived_from} u {media.id} už neplatí")
        filled = [name for name in _KEPT if old[name]]
        if media.derived_from is None or media.derived_from not in self.prepared.originals:
            # the record came from another picture, or nothing proves it did not: its address and publishing go
            reset = [name for name in ("origin", "publish", "publish_to_server") if old[name]]
            if reset:
                unset += [name for name in reset if name == "origin"]
                changed |= {name: False for name in reset if name != "origin"}
                self.note(
                    f"{media.id}: Vymazáno (nejde ověřit, že je to tentýž snímek): "
                    + ", ".join(_said(name, old[name]) for name in reset)
                )
            filled = [name for name in filled if name not in reset]
        if filled:
            self.note(
                f"{media.id}: zůstává, zkontroluj, že pořád platí: "
                + ", ".join(_said(name, old[name]) for name in filled)
            )
        self.updates.append(Update(id=media.id, set=changed, unset=tuple(unset)))

    def _search(self) -> tuple[Update, ...]:
        """`write` does not add files to the running search by itself: the finding has to say so."""
        root = self.prepared.root
        try:
            id: SearchId | None = current_search(root)
            if id is None:
                return ()
            with Store.open(load_project(root)) as store:
                try:
                    search = store.get_as(Search, resolve_id(store, id).id)
                except RodokmenError as err:
                    if err.code != "not_found":
                        raise
                    search = None
        except (RodokmenError, OSError) as exc:
            self.note(f"Koncept nepřidává soubory k hledání: {_reason(exc)}")
            return ()
        if search is None or search.result is not None:
            self.note(f"Aktuální hledání {id} už neběží, koncept k němu soubory nepřidává.")
            return ()
        attached = {str(media) for media in search.media}
        missing = tuple(dict.fromkeys(member for member in self.members if member not in attached))
        return (Update(id=search.id, append={"media": missing}),) if missing else ()


def _reason(exc: RodokmenError | OSError) -> str:
    return f"{exc.message} {exc.hint or ''}".strip() if isinstance(exc, RodokmenError) else str(exc)


def _said(name: str, value: JsonValue) -> str:
    return name if value is True else f"{name}={value}"


def _media_id(text: str) -> MediaId | None:
    try:
        return MediaId(text)
    except ValueError:  # not an ID, so a path
        return None


def _from_path(start: Path, text: str, targets: Sequence[Path]) -> Path:
    path = start / text
    if not path.is_file():
        raise RodokmenError(
            "usage",
            f"--from {text}: není to ID souboru ani existující soubor.",
            "Zadej ID originálu (so-…) nebo cestu k němu.",
        )
    if any(same_file(path, target) for target in targets):
        raise _replaced_from(text)
    return path.resolve()


def _replaced_from(text: str) -> RodokmenError:
    return RodokmenError(
        "usage",
        f"--from {text} míří na soubor, který by příkaz přepsal.",
        "--from je originál, ze kterého se řeže; výsledek ulož jinam (jiný klíč).",
    )


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
