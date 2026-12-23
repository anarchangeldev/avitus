"""Import of a family tree (a `GedTree`) as a source: records and personas, never persons or facts.

`wanted` says what the tree should have in the project, `changes` what is missing or different there. It becomes one
finding, so an import is written whole or not at all. A repeated import goes the same way: IDs stay, nothing is deleted,
identifications and facts are not touched.
"""

from collections.abc import Mapping
from functools import partial
from typing import Final, Literal

from pydantic import AwareDatetime, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.exchange.changes import TreeChanges, surname_drafts
from rodokmen.exchange.foreign import as_json, foreign, foreign_fields
from rodokmen.exchange.matching import Matches
from rodokmen.exchange.stored_tree import accepted_identifications
from rodokmen.exchange.surnames import plan_surnames
from rodokmen.exchange.tree_media import TreeMedia
from rodokmen.exchange.wanted import wanted_records
from rodokmen.gedcom.tree import GedTree
from rodokmen.model.base import Frozen
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import PersonaRole, RepositoryKind, SourceKind, SourceQuality
from rodokmen.model.ids import Agent, PersonaId, PersonId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import ImportCounts, ImportRun, Persona, Record, Repository, Source
from rodokmen.model.text import ProjectPath
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.facts import display_name
from rodokmen.rules.privacy import limits_of
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.apply import apply_finding
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding

_CLAUDE: Final = Agent("claude")
_FORCE: Final = "--force jen když si jsi jistý, že je to tentýž strom a soubor je v pořádku"


type TreeFormat = Literal["gedcom-5.5.1", "gedcom-7", "ftb"]


class ImportOptions(Frozen):
    file: ProjectPath
    format: TreeFormat
    source: SourceId | None = None  # None = a new source, described by the three fields below
    title: str | None = None
    author: str | None = None
    held_by: PersonId | None = None  # who of the family keeps the tree
    media_dir: ProjectPath | None = None
    force: bool = False  # import a file that is cut off or looks like another tree
    now: AwareDatetime


class TreeFinding(Frozen):
    """What an import of a tree would write."""

    finding: Finding
    counts: ImportCounts
    dropped: Mapping[str, int]  # of the reader, and `media_missing`
    living_reduced: int
    warnings: tuple[str, ...] = ()
    edited: tuple[PersonaId, ...] = ()  # see `ImportRun`
    based_on: tuple[Source | Record | Persona | MediaFile, ...] = ()  # the stored entities it was computed from…
    person_of: Mapping[PersonaId, PersonId]  # …and the accepted identifications in the source


class ImportResult(Output):
    source: SourceId
    counts: ImportCounts
    dropped: Mapping[str, int]
    living_reduced: int
    warnings: tuple[str, ...] = ()


def import_tree(store: Store, tree: GedTree, opts: ImportOptions, file_sha256: str) -> ImportResult:
    """Import the tree into `opts.source`, or into a new source."""
    if not tree.individuals:
        raise RodokmenError("tree_empty", f"V souboru {opts.file} není žádná osoba.", "zkontroluj, že je to rodokmen")
    if not tree.complete and not opts.force:
        raise RodokmenError(
            "file_incomplete",
            f"Soubor {opts.file} je neúplný (useknutý nebo poškozený), někdo v něm může chybět; nic se nezapsalo.",
            hint=f"vyexportuj strom znovu; {_FORCE}",
        )
    if opts.source is None:
        source, note = _new_source(store, tree, opts)
    else:
        source, note = _known_source(store, opts.source, opts), None
    try:
        found = tree_finding(store, tree, source, opts)
        run = ImportRun(
            at=opts.now,
            file=opts.file,
            sha256=file_sha256,
            format=opts.format,
            counts=found.counts,
            edited=found.edited,
        )
        add_run = Update(id=source, append={"imports": (as_json(run),)})
        finding = Finding(drafts=found.finding.drafts, updates=(*found.finding.updates, add_run))
        written = apply_finding(
            store, finding, Agent(f"import:{source}"), opts.now, check=partial(_check_unchanged, store, source, found)
        )
    except Exception as err:
        if opts.source is not None:
            raise
        raise _with_empty_source(err, source, note) from err
    return ImportResult(
        source=source,
        counts=found.counts,
        dropped=found.dropped,
        living_reduced=found.living_reduced,
        warnings=(*found.warnings, *(n for n in (note, written.note) if n)),
    )


def tree_finding(store: Store, tree: GedTree, source: SourceId, opts: ImportOptions) -> TreeFinding:
    """What has to change in the project so that it says what the tree does; only reads."""
    wanted = wanted_records(tree, limits=limits_of(load_project(store.root).config))
    media = TreeMedia(store, opts.media_dir)
    changes = TreeChanges(store, source, wanted, media)
    if not opts.force:
        _check_same_tree(changes.matches, source)
    surnames = plan_surnames(store, changes.surname_texts())
    drafts = (*surname_drafts(surnames), *media.drafts, *changes.drafts(surnames))
    dropped = dict(tree.dropped)
    if media.missing:
        dropped["media_missing"] = dropped.get("media_missing", 0) + media.missing
    return TreeFinding(
        finding=Finding(drafts=drafts, updates=changes.updates(surnames)),
        counts=changes.counts(surnames_new=len(surnames.new)),
        dropped=dict(sorted(dropped.items())),
        living_reduced=sum(p.private for w in wanted for p in w.personas if p.role is PersonaRole.PRINCIPAL),
        warnings=changes.warnings(),
        edited=tuple(changes.edited),
        based_on=changes.based_on(),
        person_of=changes.person_of,
    )


def _with_empty_source(err: Exception, source: SourceId, note: str | None) -> RodokmenError:
    """The error of the second finding, any at all: the first one is written, its source must not be made again."""
    if isinstance(err, RodokmenError):
        code, message, hint = err.code, err.message, err.hint or "oprav příčinu"
    else:
        code, message, hint = "internal", f"Neočekávaná chyba: {type(err).__name__}: {err}.", "oprav příčinu"
    parts = (message, f"Pramen {source} už vznikl a zůstal prázdný.", note)
    return RodokmenError(code, " ".join(p for p in parts if p), f"{hint}; pak import zopakuj s --source {source}")


def _check_unchanged(store: Store, source: SourceId, found: TreeFinding, tx: Transaction) -> None:
    """Refuse to write over what somebody changed after the import had read it. Identifications are read from the
    index: other writers wait for this transaction, so it has what they wrote."""
    if accepted_identifications(store, source) != found.person_of:
        raise _changed_meanwhile("ztotožnění")
    for entity in found.based_on:
        try:
            same = tx.get(entity.id) == entity
        except RodokmenError as err:
            if err.code != "not_found":
                raise
            same = False
        if not same:
            raise _changed_meanwhile(entity.id)


def _changed_meanwhile(what: str) -> RodokmenError:
    return RodokmenError(
        "changed_meanwhile", f"Databáze se mezitím změnila ({what}), nic se nezapsalo.", hint="spusť import znovu"
    )


def _check_same_tree(m: Matches, source: SourceId) -> None:
    """Refuse a file that is of another tree, or only of a part of this one."""
    if m.is_another_tree:
        raise RodokmenError(
            "tree_mismatch",
            f"Tohle nejspíš není strom z pramene {source}: {m.disagreeing} z {m.compared} osob se stejným číslem, "
            "které jde porovnat, má jiné jméno (a jiný rok narození, je-li známý); nic se nezapsalo.",
            hint=f"importuj ho bez --source jako nový pramen; {_FORCE}",
        )
    for lost, current, what in (
        (m.lost, m.current, "osob"),
        (m.families_lost, m.families_current, "rodin"),
    ):
        if lost * 2 > current:
            raise RodokmenError(
                "tree_shrunk",
                f"V souboru chybí {lost} z {current} {what}, které jsou v prameni {source}; nic se nezapsalo.",
                hint=f"zkontroluj, že je to celý export téhož stromu, jinak ho importuj bez --source; {_FORCE}",
            )


# ---------------------------------------------------------------- the source


def _known_source(store: Store, id: SourceId, opts: ImportOptions) -> SourceId:
    if opts.title or opts.author or opts.held_by:
        raise RodokmenError(
            "usage", "Název, autor a držitel stromu jdou zadat jen u nového pramene.", f"uprav je: rodokmen edit {id}"
        )
    source = store.get_as(Source, id)
    if source.kind is not SourceKind.FAMILY_TREE:
        raise RodokmenError("wrong_source", f"{id} není rodinný strom.", "vynech --source, vznikne nový pramen")
    return id


def _new_source(store: Store, tree: GedTree, opts: ImportOptions) -> tuple[SourceId, str | None]:
    """The first of the two findings: the agent of the second one needs a real ID of the source. Returns the note of
    the write too."""
    data: dict[str, JsonValue] = {
        "kind": SourceKind.FAMILY_TREE.value,
        "title": opts.title or tree.header.file_name or opts.file.rsplit("/", 1)[-1],
        "quality": SourceQuality.AUTHORED.value,
    }
    if opts.author:
        data["author"] = opts.author
    if tree.header.exported is not None:
        data["recorded"] = as_json(tree.header.exported)
    data = foreign_fields(data)
    drafts: list[Draft] = []
    if opts.held_by is not None:
        data["repository"] = _private_repository(store, opts.held_by) or "@ar"
        if data["repository"] == "@ar":
            name = foreign(f"Soukromý archiv – {display_name(store, opts.held_by)}")
            repository: JsonValue = {
                "kind": RepositoryKind.PRIVATE.value,
                "name": name,
                "person": str(opts.held_by),
            }
            drafts.append(Draft(kind=EntityKind.REPOSITORY, key="@ar", data=repository))
    drafts.append(Draft(kind=EntityKind.SOURCE, key="@zd", data=data))
    result = apply_finding(store, Finding(drafts=tuple(drafts)), _CLAUDE, opts.now)
    return SourceId(result.created["@zd"]), result.note


def _private_repository(store: Store, person: PersonId) -> str | None:
    for r in store.iter(EntityKind.REPOSITORY):
        if isinstance(r, Repository) and r.kind is RepositoryKind.PRIVATE and r.person == person:
            return str(r.id)
    return None
