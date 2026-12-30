"""rodokmen archive: search, volumes, images and links of the archive portals, behind one interface."""

import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

from pydantic import JsonValue, ValidationError

from rodokmen.archives import ADAPTERS, matricula, nominatim, ruian, soal
from rodokmen.archives.base import (
    Adapter,
    ArchiveContext,
    ImageRequest,
    ImageResult,
    VolumeDescription,
    VolumeHit,
    events_in,
)
from rodokmen.archives.browser import snippet
from rodokmen.archives.matricula import BatchFailure, BatchFrame, MatriculaAdapter, download_batch
from rodokmen.archives.queue import parse_frames, run_queue
from rodokmen.commands.brake import open_brake
from rodokmen.commands.download import Recorded, Recorder, recorder_for
from rodokmen.commands.image import checked_out, refuse_kept
from rodokmen.errors import ErrorPayload, RodokmenError
from rodokmen.images.ops import Box
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.config import Access
from rodokmen.model.enums import RepositoryKind, SourceKind, SourceQuality
from rodokmen.model.ids import RepositoryId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Record, Repository, Source
from rodokmen.net.brake import Stopped, StoppedSite
from rodokmen.net.client import Client
from rodokmen.net.clock import Clock, SystemClock
from rodokmen.net.http import Transport
from rodokmen.net.online import is_online
from rodokmen.net.rules import Rules, SiteRule, split_address
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.sources import load_signpost
from rodokmen.storage.store import Store
from rodokmen.write.finding import Draft, Finding

_ACCESS_TEXT = {Access.SCRIPT: "skriptem", Access.BROWSER: "JEN V PROHLÍŽEČI", Access.FORBIDDEN: "NEPOUŽÍVAT"}
_STOPPED = "stopped"
_NEEDS_NEW_ADDRESSES = ("link_expired", "usage", _STOPPED)  # they expire during a stop
_REQUEST_FIELDS = {"frame": "SNÍMEK", "level": "--level"}
_ORDER_NUMBER = re.compile(r"\s*\(poř\.\s*č\.[^)]*\)\s*$", re.I)  # ARON adds it to a shelfmark, people leave it out
_REGISTER_SERIES = {"soapraha.cz": "d/"}  # in front of a bare number, see volume_pattern in the rules
_LINK_NOTES = {"soal": soal.LINK_NOTE, "matricula": matricula.LINK_NOTE}
_COPIES = (SourceKind.INDEX, SourceKind.PARISH_REGISTER_DUPLICATE)  # made from the original book


# --- outputs


class ArchiveSite(Frozen):
    portal: str | None  # name for the other commands; None = no adapter
    site: str
    name: str
    access: Access
    request_s: float
    image_s: float
    browser_s: float
    views_per_day: int | None
    stopped: tuple[StoppedSite, ...]
    message: str | None
    procedure: str | None


class ArchiveListOutput(Output):
    sites: tuple[ArchiveSite, ...]

    def as_text(self) -> str:
        lines: list[str] = []
        for site in self.sites:
            if site.access is Access.SCRIPT:
                limits = f"dotaz 1 za {site.request_s:g} s, snímek 1 za {site.image_s:g} s"
            else:
                limits = f"stránka 1 za {max(site.browser_s, site.request_s):g} s"
            if site.views_per_day is not None:
                limits += f", nejvýš {site.views_per_day} snímků a stránek za den"
            name = f"{site.portal} – {site.name}" if site.portal else site.name
            lines.append(f"{name}, {site.site}: {_ACCESS_TEXT[site.access]}, {limits}")
            lines += [f"    ZASTAVENO {stop.site} do {stop.until_text} – {stop.reason}" for stop in site.stopped]
            if site.procedure:
                lines.append(f"    postup: {site.procedure}")
        return "\n".join(lines)


class SearchOutput(Output):
    """A SearchResult with what is missing in front of the hits: the end of a long answer may get cut off."""

    complete: bool
    total: int | None
    notes: tuple[str, ...]
    hits: tuple[VolumeHit, ...]

    def as_text(self) -> str:
        total = "" if self.total is None else f" z {self.total}"
        warning = f"POZOR: VÝSLEDEK JE NEÚPLNÝ. Nalezeno: {len(self.hits)}{total}, další nálezy mohou chybět."
        lines = [] if self.complete else [warning]
        lines += [f"Pozn.: {note}" for note in self.notes]
        for hit in self.hits:
            lines += _hit_lines(hit)
        if not self.complete:
            lines.append(warning)
        else:
            lines.append(f"Nalezeno: {len(self.hits)}" if self.hits else "Nic nenalezeno.")
        return "\n".join(lines)


class PossibleMatch(Frozen):
    id: SourceId | RepositoryId
    name: str
    reason: str  # why it may be the same, in Czech
    repository: RepositoryId | None = None  # of a source


class PossibleMatches(Frozen):
    """What the user has to decide: older data hold no addresses to compare."""

    sources: tuple[PossibleMatch, ...] = ()  # the same shelfmark, maybe of another archive
    repositories: tuple[PossibleMatch, ...] = ()  # of the same portal or without any, when none surely is the one


class VolumeInfo(VolumeDescription, Output):
    existing: SourceId | None = None  # the source of the project with the same address
    possible: PossibleMatches = PossibleMatches()
    notes: tuple[str, ...] = ()  # what to check in the draft
    draft: Finding | None = None  # for `write`: the source and, when the project lacks it, its repository

    def as_text(self) -> str:
        lines = [*_hit_lines(self), f"    {self.url}", f"    druh pramene: {self.source_kind.value}"]
        if self.covers is not None:
            ends = (self.covers.start, self.covers.end)
            lines.append(f"    období: {'–'.join(end.original if end else '?' for end in ends)}")
        if self.existing is not None:
            lines.append(f"    v projektu už je: {self.existing}")
        if self.draft is not None:
            lines.append("    pramen s touto adresou v projektu není (koncept je ve výstupu JSON, bez --text)")
            lines += [f"    {line}" for line in _repository_lines(self.draft)]
        lines += [f"    Pozn.: {note}" for note in self.notes]
        for match in self.possible.sources:
            place = f", {match.repository}" if match.repository else ""
            lines.append(f"    možná je to {match.id} – {match.name}{place} ({match.reason})")
        for match in self.possible.repositories:
            lines.append(f"    možná je to archiv {match.id} – {match.name} ({match.reason})")
        return "\n".join(lines)


class ImageOutput(ImageResult, Output):
    recorded: Recorded | None = None  # None = only a look, or `notes` say why not

    def as_text(self) -> str:
        origin = "z mezipaměti" if self.from_cache else "z archivu"
        lines = [
            str(self.path),
            f"Soubor má {self.file_width} × {self.file_height} px, {origin}.",
            f"Celý snímek má {self.width} × {self.height} px.",
        ]
        lines += [f"Pozn.: {note}" for note in self.notes]
        if self.link is not None:
            lines.append(f"Odkaz: {self.link}")
        if self.recorded is not None:
            lines.append(self.recorded.as_text())
        return "\n".join(lines)


class LinkOutput(Output):
    url: str
    notes: tuple[str, ...] = ()

    def as_text(self) -> str:
        return "\n".join([self.url, *(f"Pozn.: {note}" for note in self.notes)])


class BatchOutput(Output):
    """Finished frames stay valid when the batch ends early: `failure` says why and `resume` how to go on."""

    frames: tuple[BatchFrame, ...]
    failure: BatchFailure | None = None
    resume: str | None = None
    notes: tuple[str, ...] = ()

    def status_code(self) -> int:
        if self.failure is None:
            return 0
        return 3 if self.failure.error == _STOPPED else 2

    def as_text(self) -> str:
        lines = [f"Pozn.: {note}" for note in self.notes]
        lines += [f"{frame.path}{'' if frame.downloaded else ' (už tu byl)'}" for frame in self.frames]
        lines.append(f"Hotovo: {len(self.frames)} (vedle každého je zmenšenina _s.jpg)")
        if self.failure is not None:
            lines += [part for part in (f"CHYBA: {self.failure.message}", self.failure.hint, self.resume) if part]
        return "\n".join(lines)


class FetchOutput(Output):
    """What is on the disk stays valid when the queue ends early; the same command goes on from there."""

    files: tuple[PurePosixPath, ...]
    kept: int  # of them there already
    recorded: tuple[Recorded, ...] = ()
    notes: tuple[str, ...] = ()  # why some of the files were not recorded
    failure: ErrorPayload | None = None
    stopped: bool = False

    def status_code(self) -> int:
        return 0 if self.failure is None else 3 if self.stopped else 2

    def as_text(self) -> str:
        lines = [str(path) for path in self.files]
        lines.append(f"Hotovo: {len(self.files)} (už tu bylo: {self.kept})")
        lines += [r.as_text() for r in self.recorded]
        lines += [f"Pozn.: {note}" for note in self.notes]
        if self.failure is not None:
            lines += [self.failure.as_text(), "Tentýž příkaz naváže; hotové snímky se znovu nestahují."]
        return "\n".join(lines)


class SnippetOutput(Output):
    name: str
    code: str

    def as_text(self) -> str:
        return self.code


def _hit_lines(hit: VolumeHit) -> list[str]:
    lines = [f"{hit.id}  {hit.title}"]
    frames = None if hit.frames is None else f"snímků: {hit.frames}"
    details = [part for part in (hit.shelfmark, hit.kinds, hit.places, hit.years, frames) if part]
    if details:
        lines.append(f"    {' | '.join(details)}")
    return lines + [f"    {line}" for line in (hit.note or "").splitlines()]


def _repository_lines(draft: Finding) -> list[str]:
    for item in draft.drafts:
        data = item.data
        if isinstance(data, dict) and item.kind is EntityKind.REPOSITORY:
            return [f"archiv v projektu není, koncept založí nový: {data['name']}"]
        if isinstance(data, dict) and item.kind is EntityKind.SOURCE:
            return [f"archiv: {data['repository']}"]
    return []


# --- commands


def run_archive_list(start: Path | None) -> ArchiveListOutput:
    """Works even with a project that cannot be read, like `brake status`."""
    context = open_brake(start, packaged_fallback=True)
    rules, stopped = context.rules, context.brake.status().stopped
    paces = {rule.suffix: rules.limits(rule) for rule in rules.sites}
    sites = [
        ArchiveSite(
            portal=adapter.name if (adapter := _adapter_of(rule, rules)) else None,
            site=rule.suffix,
            name=rule.name,
            access=rule.access,
            request_s=paces[rule.suffix].request_s,
            image_s=paces[rule.suffix].image_s,
            browser_s=paces[rule.suffix].browser_s,
            views_per_day=paces[rule.suffix].views_per_day,
            stopped=tuple(stop for stop in stopped if _rule_of(stop.site, rules) == rule),
            message=rule.message,
            procedure=rule.procedure,
        )
        for rule in rules.sites
    ]
    order = list(Access)
    return ArchiveListOutput(
        sites=tuple(sorted(sites, key=lambda site: (order.index(site.access), site.portal is None, site.name)))
    )


def run_archive_search(
    start: Path,
    portal: str,
    query: str,
    options: Sequence[str],
    *,
    clock: Clock | None = None,
    transport: Transport | None = None,
) -> SearchOutput:
    parsed = _parse_options(options)
    archive = open_archive(start, portal, clock, transport)
    result = archive.adapter.search(archive.ctx, query, parsed)
    complete, notes, count = result.complete, result.notes, len(result.hits)
    if complete and result.total is not None and result.total > count:  # the adapter should have said so
        complete, notes = False, (*notes, f"Portál hlásí {result.total} nálezů, vypsáno je jen {count}.")
    return SearchOutput(complete=complete, total=result.total, notes=notes, hits=result.hits)


def run_archive_volume(
    start: Path, portal: str, id: str, *, clock: Clock | None = None, transport: Transport | None = None
) -> VolumeInfo:
    archive = open_archive(start, portal, clock, transport)
    description = archive.adapter.volume(archive.ctx, id)
    found = {} if archive.project is None else _in_project(archive, archive.project, description)
    return VolumeInfo.model_validate(description.model_dump() | found)


def run_archive_image(
    start: Path,
    portal: str,
    volume: str,
    frame: int,
    *,
    level: int = 1,
    box: str | None = None,
    overview: bool = False,
    out: Path | None = None,
    clock: Clock | None = None,
    transport: Transport | None = None,
) -> ImageOutput:
    area = None if box is None else Box.parse(box)
    try:
        req = ImageRequest(volume=volume, frame=frame, level=level, box=area, overview=overview, out=out)
    except ValidationError as exc:
        raise _bad_request(exc) from None  # the chained error would print the volume, maybe with a token
    if out is not None:
        checked_out(out)
    archive = open_archive(start, portal, clock, transport)
    result = archive.adapter.image(archive.ctx, req)
    output = ImageOutput.model_validate(result.model_dump())
    if output.reduction <= 1:
        return output
    full = "--level 0 bez --overview" if overview else "--level 0"
    times = f"{output.reduction:.2g}".replace(".", ",")
    size = "nepatrně zmenšený" if times == "1" else f"zmenšený na 1/{times}"
    note = f"soubor je {size}; na výřez do zdroje/ stáhni {full}"
    return evolve(output, notes=(*output.notes, note))


def record_image(
    recorder: Recorder, start: Path, portal: str, volume: str, frame: int, image: ImageOutput, *, cut: bool
) -> ImageOutput:
    """The image with what was written down of it."""
    origin = image.link or _link(start, portal, volume, frame)
    done = recorder.record(image.path, origin, cut=cut)
    return evolve(image, notes=(*image.notes, done)) if isinstance(done, str) else evolve(image, recorded=done)


def _link(start: Path, portal: str, volume: str, frame: int) -> str | None:
    try:
        return run_archive_link(start, portal, volume, frame).url
    except RodokmenError:
        return None


def run_archive_fetch(
    start: Path,
    portal: str,
    volume: str,
    frames: str,
    *,
    out: str,
    level: int = 1,
    hours: float = 8,
    search: str | None = None,
    found: str | None = None,
) -> FetchOutput:
    """Each frame is written down as soon as it is on the disk: the queue may be killed any time."""
    numbers = parse_frames(frames)
    if out.count("{}") != 1:
        raise RodokmenError(
            "usage", "--out musí mít místo čísla snímku {}.", 'např. --out "vyzkum/2026-01-01_novak/krty_sn{}.jpg"'
        )

    def path(frame: int) -> Path:
        return Path(out.replace("{}", str(frame)))

    def stop_of(site: str) -> StoppedSite | None:
        return next((s for s in open_brake(start).brake.status().stopped if s.site == site), None)

    recorded: list[Recorded] = []
    notes: list[str] = []

    def record(frame: int, link: str | None, *, overwritten: bool) -> None:
        if recorder is not None:
            origin = link or _link(start, portal, volume, frame)
            done = recorder.record(path(frame), origin, overwritten=overwritten)
            notes.append(done) if isinstance(done, str) else recorded.append(done)

    def get(frame: int) -> None:
        image = run_archive_image(start, portal, volume, frame, level=level, out=path(frame))
        record(frame, image.link, overwritten=True)

    checked_out(path(numbers[0]))
    recorder = recorder_for(start, path(numbers[0]), search=search, found=found)
    result = run_queue(
        numbers,
        path=path,
        get=get,
        stop_of=stop_of,
        online=is_online,
        clock=SystemClock(),
        patience_s=hours * 3600,
    )
    for frame in result.kept:
        record(frame, None, overwritten=False)
    have = {*result.done, *result.kept}
    return FetchOutput(
        files=tuple(PurePosixPath(path(n)) for n in numbers if n in have),
        kept=len(result.kept),
        recorded=tuple(recorded),
        notes=tuple(notes),
        failure=result.failure,
        stopped=result.stopped,
    )


def canonical_portal(start: Path, portal: str) -> str:
    """One name for a portal, however it is called: of its adapter, or its site."""
    rule, adapter = _find(portal, open_brake(start).rules)
    return adapter.name if adapter else rule.suffix


def run_archive_link(start: Path, portal: str, volume: str, frame: int) -> LinkOutput:
    """Asks no archive. A site read in the browser has links too, when the rules know their shape."""
    if frame < 0:
        raise RodokmenError("usage", "SNÍMEK smí být nejméně 0.", "rodokmen archive link --help")
    rule, adapter = _find(portal, open_brake(start).rules)
    if rule.permalink is not None and (adapter is None or rule.access is not Access.SCRIPT):
        plain = ":" not in volume and all(part.strip() not in ("", ".", "..") for part in volume.split("/"))
        if not (plain if rule.volume_pattern is None else re.fullmatch(rule.volume_pattern, volume)):
            raise RodokmenError(  # the volume is not echoed: an address may hold a token
                "usage", "ID svazku pro odkaz není platné.", "Zadej jen ID z adresy svazku, ne celou adresu."
            )
        if volume.isdecimal():
            volume = _REGISTER_SERIES.get(rule.suffix, "") + volume
        only_volume = f"Odkaz vede jen na svazek, ne na snímek: do citace napiš i snímek {frame}."
        return LinkOutput(
            url=rule.permalink.format(volume=quote(volume), frame=frame),
            notes=() if "{frame}" in rule.permalink else (only_volume,),
        )
    archive = open_archive(start, portal, None, None)
    note = _LINK_NOTES.get(archive.adapter.name)
    return LinkOutput(url=archive.adapter.link(archive.ctx, volume, frame), notes=(note,) if note else ())


def run_archive_batch(start: Path, portal: str, list_file: Path, prefix: Path | None) -> BatchOutput:
    archive = open_archive(start, portal, None, None)
    if not isinstance(archive.adapter, MatriculaAdapter):
        raise RodokmenError("not_supported", f"Portál {portal} dávku neumí.", "Dávka je jen pro Matriculu.")
    if prefix is None:
        if archive.ctx.root is None:
            raise RodokmenError("usage", "Mimo projekt není kam dávku uložit.", "Zadej --prefix, např. --prefix kniha.")
        prefix = archive.ctx.root / "pracovni" / "archiv" / f"matricula-{list_file.stem}"
    refuse_kept(Path(f"{prefix}_0.jpg"), "--prefix")
    frames: list[BatchFrame] = []
    try:
        failure = download_batch(archive.ctx, list_file, prefix, frames.append).failure
    except Stopped as stop:  # still the end of the command and code 3, only with the list of what is done
        failure = BatchFailure(frame=None, error=_STOPPED, message=stop.message, hint=stop.hint)
    resume = None
    if failure is not None:
        old_list = failure.error not in _NEEDS_NEW_ADDRESSES
        command = "rodokmen archive batch matricula "
        command += f"{shlex.quote(str(list_file)) if old_list else 'SOUBOR'} --prefix {shlex.quote(str(prefix))}"
        advice = "Oprav příčinu a spusť znovu" if old_list else "Potom vytáhni z prohlížeče nové adresy a pokračuj"
        resume = f"{advice}: {command} (hotové snímky se znovu nestahují)."
    kept = sum(not frame.downloaded for frame in frames)
    note = f"Snímků, které už na disku byly: {kept}. Jsou-li z jiné knihy, zvol jiný --prefix."
    return BatchOutput(
        frames=tuple(frames),
        failure=failure,
        resume=resume,
        notes=(note,) if kept else (),
    )


def run_archive_snippet(name: str, *, chrome: bool = False) -> SnippetOutput:
    code = snippet(name)
    if chrome and code.startswith(("() =>", "async () =>")):  # Playwright calls the function, Chrome does not
        code = f"await ({code.strip()})()"
    return SnippetOutput(name=name, code=code)


# --- portals


@dataclass(frozen=True)
class _Archive:
    adapter: Adapter
    rule: SiteRule
    ctx: ArchiveContext
    project: Project | None


def open_archive(start: Path, portal: str, clock: Clock | None, transport: Transport | None) -> _Archive:
    """The adapter with the real client. A portal closed to scripts ends here, before anything can be sent."""
    context = open_brake(start, clock=clock)
    rules, root = context.rules, context.project.root if context.project else None
    rule, adapter = _find(portal, rules)
    if adapter is None or rule.access is not Access.SCRIPT:
        raise _unusable(rule)
    client = Client.with_brake(rules, context.brake, root, context.clock, transport)
    return _Archive(adapter, rule, ArchiveContext(fetcher=client, rules=rules, root=root), context.project)


def _find(portal: str, rules: Rules) -> tuple[SiteRule, Adapter | None]:
    """By the name of the adapter, by the one in the list of sources, or by the site or an address on it."""
    named = ADAPTERS.get(portal)
    listed = next((source.url for source in load_signpost().sources if source.id == portal), portal)
    try:
        host = named.site if named else split_address(listed).hostname or ""
    except ValueError:
        host = ""
    rule = _rule_of(host, rules)
    if rule is None:
        raise RodokmenError(
            "unknown_portal",
            f"Portál „{portal}“ neznám.",
            f"Portály: {', '.join(ADAPTERS)}; ostatní podle webu (např. mza.cz), všechny vypíše rodokmen archive list.",
        )
    return rule, named or _adapter_of(rule, rules)


def _rule_of(host: str, rules: Rules) -> SiteRule | None:
    group = rules.group_for(host)
    return group.rule if group else None


def _adapter_of(rule: SiteRule, rules: Rules) -> Adapter | None:
    return next((adapter for adapter in ADAPTERS.values() if _rule_of(adapter.site, rules) == rule), None)


def _unusable(rule: SiteRule) -> RodokmenError:
    if rule.suffix in (nominatim.SITE, ruian.SITE):
        return RodokmenError(
            "no_adapter", f"{rule.name} není portál archivu.", "Souřadnice obce i domu najde rodokmen place geocode."
        )
    procedure = f"Postup: {rule.procedure}." if rule.procedure else "Přehled webů: rodokmen archive list."
    if rule.access is Access.SCRIPT:
        return RodokmenError("no_adapter", f"{rule.name} ({rule.suffix}): tenhle portál aplikace neumí.", procedure)
    message = rule.message or f"{rule.name} ({rule.suffix}) se čte jen v prohlížeči uživatele, ne skriptem."
    return RodokmenError("browser_only", message, procedure)


# --- the volume in the project


def _in_project(archive: _Archive, project: Project, volume: VolumeDescription) -> dict[str, object]:
    """The source the project has for the volume, or the draft of a new one with what it could be instead."""
    address, shelfmark = _same_address(volume.url), _same_shelfmark(volume.shelfmark)
    with Store.open(project) as store, store.read():
        sources = [entity for entity in store.iter(EntityKind.SOURCE) if isinstance(entity, Source)]
        repositories = [entity for entity in store.iter(EntityKind.REPOSITORY) if isinstance(entity, Repository)]
        records = [entity for entity in store.iter(EntityKind.RECORD) if isinstance(entity, Record)]
    for source in sources:
        if source.url is not None and address is not None and _same_address(source.url) == address:
            return {"existing": source.id}
    linked = {record.source for record in records if record.url and _is_inside(record.url, address)}
    if len(linked) == 1:
        [known] = linked
        return {
            "existing": known,
            "notes": (f"Pramen {known} nemá adresu svazku, poznal jsem ho podle odkazů zápisů.",),
        }
    name = volume.archive or archive.rule.name
    on_portal = [item for item in repositories if _is_on_portal(item, archive)]
    named = [item for item in on_portal if _same_name(item.name) == _same_name(name)]
    repository = named[0].id if len(named) == 1 else None
    possible = PossibleMatches(
        sources=tuple(
            PossibleMatch(
                id=source.id,
                name=source.title,
                reason="vedou sem odkazy jeho zápisů" if source.id in linked else "stejná signatura",
                repository=source.repository,
            )
            for source in sources
            if source.id in linked or (shelfmark and _same_shelfmark(source.shelfmark) == shelfmark)
        ),
        repositories=tuple(
            PossibleMatch(id=item.id, name=item.name, reason="stejný portál" if item.portal else "je bez portálu")
            for item in repositories
            if repository is None and (item.portal is None or item in on_portal)
        ),
    )
    notes: list[str] = []
    if repository is None and on_portal:  # choosing silently would file the volume under another archive
        notes.append(
            f"Portál v projektu už je, ale archiv „{name}“ jednoznačně ne: koncept zakládá nový. Je-li to některý "
            "z možných archivů, dej do pramene jeho ID místo @repository a koncept archivu vynech."
        )
    return {"possible": possible, "notes": tuple(notes), "draft": _draft(name, volume, repository)}


def _same_address(url: str) -> tuple[str, str, str] | None:
    """What has to be equal: http or https, the case of the host, its www., a slash at the end and the fragment do
    not matter."""
    try:
        parts = split_address(url)
    except ValueError:
        return None
    return parts.netloc.lower().removeprefix("www."), parts.path.rstrip("/"), parts.query


def _is_inside(url: str, volume: tuple[str, str, str] | None) -> bool:
    """Whether the address of a record is the volume or a frame below it."""
    address = _same_address(url)
    if address is None or volume is None or address[0] != volume[0]:
        return False
    return f"{address[1]}/".startswith(f"{volume[1]}/") and (not volume[2] or address[2] == volume[2])


def _same_shelfmark(shelfmark: str | None) -> str:
    return " ".join(_ORDER_NUMBER.sub("", shelfmark or "").split()).casefold()


def _same_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def _is_on_portal(repository: Repository, archive: _Archive) -> bool:
    if repository.portal is None:
        return False
    try:
        host = split_address(repository.portal).hostname or ""
    except ValueError:  # the model checks only the beginning of an address
        return False
    return _rule_of(host, archive.ctx.rules) == archive.rule


def _draft(archive: str, volume: VolumeDescription, repository: RepositoryId | None) -> Finding:
    described = volume.model_dump(mode="json", include={"title", "shelfmark", "url", "covers"}, exclude_none=True)
    quality = SourceQuality.DERIVATIVE if volume.source_kind in _COPIES else SourceQuality.ORIGINAL
    extra: dict[str, JsonValue] = {}
    if events := events_in(volume.kinds):
        extra["contains"] = [event.value for event in events]
    if note := _source_note(volume):
        extra["note"] = note
    source = Draft(
        kind=EntityKind.SOURCE,
        key="@source",
        data={
            "kind": volume.source_kind.value,
            **described,
            "repository": repository or "@repository",
            "quality": quality.value,
            **extra,
        },
    )
    if repository is not None:
        return Finding(drafts=(source,))
    web = urlsplit(volume.url)
    # `archive` holds for both portals that describe volumes (ARON, Porta fontium); a library would need its own kind
    new: JsonValue = {"kind": RepositoryKind.ARCHIVE.value, "name": archive, "portal": f"{web.scheme}://{web.netloc}"}
    return Finding(drafts=(Draft(kind=EntityKind.REPOSITORY, key="@repository", data=new), source))


def _source_note(volume: VolumeDescription) -> str:
    """What was read and has no field of its own in the draft."""
    lines = (
        f"Roky podle portálu: {volume.years}" if volume.years and volume.covers is None else None,
        f"Obce podle portálu: {volume.places}" if volume.places else None,
        volume.note,
    )
    return "\n".join(line for line in lines if line)


# --- what the user typed


def _parse_options(options: Sequence[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for option in options:
        name, equals, value = option.partition("=")
        if not name or not equals:
            raise RodokmenError("usage", f"Volba --opt {option} nemá tvar jméno=hodnota.", "např. --opt max=100")
        if name in parsed:
            raise RodokmenError("usage", f"Volba --opt {name} je zadaná dvakrát.", "nech jen jednu")
        parsed[name] = value
    return parsed


def _bad_request(exc: ValidationError) -> RodokmenError:
    """Only what is wrong, never the values."""
    problems: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        limits = error.get("ctx", {})
        if error["type"] == "value_error":
            problems.append(error["msg"].removeprefix("Value error, "))
        else:
            field = str(error["loc"][0])
            bound = f"nejméně {limits['ge']}" if "ge" in limits else f"nejvýš {limits.get('le')}"
            problems.append(f"{_REQUEST_FIELDS.get(field, field)} smí být {bound}")
    return RodokmenError("usage", f"Snímek nejde takhle zadat: {'; '.join(problems)}.", "rodokmen archive image --help")
