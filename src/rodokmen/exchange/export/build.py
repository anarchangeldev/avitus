"""The GEDCOM export: the whole database (or one person's ancestors, or only what an imported tree does not have) as
`GedNode` records.

People and families are written before the sources, so that everything they cite is written too.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.data import load
from rodokmen.exchange.export.diff_people import (
    AnchorWriter,
    DiffExport,
    describe_diff,
    import_warnings,
    people_warnings,
    plan_diff,
)
from rodokmen.exchange.export.events import EventWriter
from rodokmen.exchange.export.families import families
from rodokmen.exchange.export.family_records import FamilyWriter
from rodokmen.exchange.export.ftb import FullCrop, RecordSources, for_ftb, full_crops
from rodokmen.exchange.export.marks import Marks
from rodokmen.exchange.export.nodes import group, line, pointer, xref_of
from rodokmen.exchange.export.options import ExportOptions, ExportTarget
from rodokmen.exchange.export.persons import PersonStats, PersonWriter
from rodokmen.exchange.export.pictures import PictureWriter
from rodokmen.exchange.export.places import PlaceWriter
from rodokmen.exchange.export.privacy import ExportPrivacy
from rodokmen.exchange.export.sources import SourceWriter
from rodokmen.gedcom.dates import format_date
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Person
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.ids import EntityId, MediaId, PersonId
from rodokmen.model.text import ProjectPath
from rodokmen.project import load_project
from rodokmen.rules.privacy import limits_of
from rodokmen.storage.store import Store

_SUBMITTER = "@U1@"


class ExportStats(Frozen):
    persons: int
    living: int  # written only as „Žijící osoba“
    protected: int  # written only as „Chráněná osoba“
    sources: int
    notes_skipped: int  # of recent people, or about somebody private
    causes_skipped: int  # causes and descriptions of recent deaths
    facts_withheld: int  # of the people written in full, because of a restriction
    facts_beside: int  # those that would tell a withheld one
    records_beside: int  # in the same way records of a withheld birth or death no withheld fact stands on


class ExportBuild(Frozen):
    records: tuple[GedNode, ...]  # without HEAD and TRLR, see `with_head`
    media: Mapping[str, ProjectPath]  # path in the export -> file of the project
    stats: ExportStats
    warnings: tuple[str, ...]
    missing: tuple[ProjectPath, ...]  # pictures that are not on the disk, so nothing refers to them
    full_crops: Mapping[str, FullCrop]  # path in the export -> how to get it in full resolution (only for FTB)
    root: Path  # of the project
    opts: ExportOptions
    diff: DiffExport | None = None  # for the report about a diff export


def build_export(store: Store, opts: ExportOptions) -> ExportBuild:
    config = load_project(store.root).config  # read anew: the namespace may be younger than the store
    if config.uid_namespace is None:
        raise RodokmenError("uid_namespace_missing", "Projekt nemá uid_namespace.", "rodokmen export gedcom ho založí")
    data = load(store, opts, born_from=config.privacy_born_from)
    private = {p for p in data.everyone if not data.is_public(p)}
    export = families(store, {p.id for p in data.persons}, private=private | data.restricted.guarded)
    plan = plan_diff(store, data, export, opts) if opts.diff is not None else None
    if plan is not None:
        data, export = replace(data, persons=plan.persons), plan.families
    media = {i: m for i, m in data.media.items() if opts.with_media and i not in data.hidden_media}
    marks = Marks(data)
    pictures = PictureWriter(store.root, media, opts.version, marks, with_scans=opts.with_scans)
    for_builder = opts.target is ExportTarget.FTB
    sources = (RecordSources if for_builder else SourceWriter)(
        data, marks, pictures, opts.version, config.uid_namespace
    )
    places = PlaceWriter(data.places, house_in_place=opts.house_in_place)
    events = EventWriter(places, opts.version)
    writer = PersonWriter(data, places, events, sources, pictures, marks, opts.version, config.uid_namespace)
    anchors = AnchorWriter(data, events, opts.version)
    family_writer = FamilyWriter(data, export, events, sources, marks, opts.version, config.uid_namespace)

    def lines(person: Person) -> tuple[GedNode, ...]:
        if plan is not None and person.id in plan.anchors:
            return anchors.anchor(person, plan.anchors[person.id])
        own = writer.children(person)
        return anchors.changed(own, plan.changed[person.id]) if plan and person.id in plan.changed else own

    persons = tuple(group("INDI", *lines(p), *family_writer.links(p.id), xref=xref_of("I", p.id)) for p in data.persons)
    family_records = family_writer.records()
    cited = sources.records()
    bare = plan.anchors.keys() if plan is not None else frozenset[PersonId]()
    classes = [data.privacy[p.id] for p in data.persons if p.id not in bare]
    diff = describe_diff(store, data, plan, limits=limits_of(config, opts.today)) if plan is not None else None
    records, files = (*persons, *family_records, *cited, *pictures.records()), pictures.files()
    if for_builder:
        records, files = for_ftb(records, files, data, bare)
    return ExportBuild(
        records=records,
        media=files,
        stats=ExportStats(
            persons=len(persons),
            living=classes.count(ExportPrivacy.LIVING),
            protected=classes.count(ExportPrivacy.PROTECTED),
            sources=sum(node.tag == "SOUR" for node in cited),
            notes_skipped=writer.stats.notes_skipped,
            causes_skipped=writer.stats.causes_skipped,
            facts_withheld=writer.stats.facts_withheld,
            facts_beside=writer.stats.facts_beside,
            records_beside=writer.stats.records_beside,
        ),
        missing=tuple(data.media[i].path for i in pictures.missing()),
        full_crops=full_crops(files, data) if for_builder else {},
        root=store.root,
        opts=opts,
        diff=diff,
        warnings=(
            *(_diff_warnings(diff, opts) if diff is not None else ()),
            *_warnings(writer.unnamed, pictures.missing()),
            *family_writer.warnings(),
            *_privacy_warnings(classes.count(ExportPrivacy.LIVING) if opts.living else 0, marks.carriers()),
            *_restriction_warnings(writer.stats),
            *_caption_warnings(pictures.untitled()),
            *_contact_warnings(marks.with_contacts()),
            *_page_warnings(pictures.pages_left_out()),
        ),
    )


def with_head(records: Sequence[GedNode], opts: ExportOptions) -> tuple[GedNode, ...]:
    """The whole file: `HEAD`, the submitter 5.5.1 asks for, the records, `TRLR`."""
    today = PartialDate(year=opts.today.year, month=opts.today.month, day=opts.today.day)
    date = line("DATE", format_date(GenDate(original="", start=today), opts.version)[0])
    source = line("SOUR", "rodokmen", line("NAME", "Rodokmen"))
    submitter = group("SUBM", line("NAME", "Rodokmen"), xref=_SUBMITTER)
    to_submitter = pointer("SUBM", _SUBMITTER)
    if opts.version is GedcomVersion.V7:
        form = group("GEDC", line("VERS", opts.version.value))
        head = group("HEAD", form, source, date, to_submitter, line("LANG", "cs"))
    else:
        form = group("GEDC", line("VERS", opts.version.value), line("FORM", "LINEAGE-LINKED"))
        head = group("HEAD", source, date, to_submitter, form, line("CHAR", "UTF-8"), line("LANG", "Czech"))
    return (head, submitter, *records, group("TRLR"))


def _diff_warnings(diff: DiffExport, opts: ExportOptions) -> tuple[str, ...]:
    empty = "Strom už má všechny osoby rodokmenu, v souboru nikdo není; co je nového u osob ve stromu, říká přehled."
    return (*import_warnings(diff, opts), *people_warnings(diff), *(() if diff.order else (empty,)))


def _warnings(unnamed: Sequence[PersonId], missing: Sequence[MediaId]) -> tuple[str, ...]:
    out: list[str] = []
    if unnamed:
        out.append(f"Osoby bez jména: {', '.join(unnamed)}.")
    if missing:
        out.append(f"Obrázky, které na disku chybí, jsem vynechal: {', '.join(missing)}.")
    return tuple(out)


def _privacy_warnings(hidden: int, carriers: Sequence[EntityId]) -> tuple[str, ...]:
    out: list[str] = []
    if hidden:
        out.append(f"I s --living zůstávají skryté osoby, u kterých je to nastavené (privacy = hide): {hidden}.")
    if carriers:
        out.append(
            f"Texty, kde je mimo značky jméno skryté osoby, nebo jejího jmenovce, jsem vynechal ({len(carriers)}): "
            f"{', '.join(carriers)}. Půjdou ven, až v nich jméno nahradíš značkou."
        )
    return tuple(out)


def _restriction_warnings(stats: PersonStats) -> tuple[str, ...]:
    if not stats.facts_withheld:
        return ()
    beside = f" a s nimi {stats.facts_beside}, které by je prozradily" if stats.facts_beside else ""
    more = stats.records_beside
    records = f" Obsah dalších zápisů téhož narození nebo úmrtí: {more}." if more else ""
    return (
        f"Fakty označené jako důvěrné nebo soukromé zůstaly doma: {stats.facts_withheld}{beside}.{records} "
        "Poznámky a popisy je ale můžou říkat vlastními slovy, projdi je. Vyveze je jen --with-restricted.",
    )


def _caption_warnings(untitled: Sequence[MediaId]) -> tuple[str, ...]:
    if not untitled:
        return ()
    return (
        "Popisky obrázků se jménem skryté osoby, nebo jejího jmenovce, jsem vynechal, obrázky zůstaly "
        f"({len(untitled)}): {', '.join(untitled)}.",
    )


def _contact_warnings(carriers: Sequence[EntityId]) -> tuple[str, ...]:
    if not carriers:
        return ()
    return (f"Kontakty (e-mail, telefon) v textech jsem vynechal ({len(carriers)}): {', '.join(carriers)}.",)


def _page_warnings(count: int) -> tuple[str, ...]:
    if not count:
        return ()
    return (
        f"Snímky celých stránek jsem vynechal ({count}), jsou na nich i zápisy jiných lidí; přidá je --with-scans.",
    )
