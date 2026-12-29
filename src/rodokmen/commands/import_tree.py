"""rodokmen import: a family tree as a source; the user's own one also founds the people of an empty project."""

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Final

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.exchange.importer import ImportOptions, ImportResult, TreeFormat, import_tree
from rodokmen.exchange.own_tree import OwnTree, check_empty, find_owner, found_people, has_people
from rodokmen.gedcom.dates import parse_age, parse_date
from rodokmen.gedcom.ftb import UNREADABLE, read_ftb
from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.gedcom.tree import GedTree
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.ids import EntityId, PersonId, SourceId
from rodokmen.project import load_project
from rodokmen.storage.store import Store

_FORMATS: Final[dict[GedcomVersion, TreeFormat]] = {GedcomVersion.V551: "gedcom-5.5.1", GedcomVersion.V7: "gedcom-7"}


class ImportOutput(ImportResult):
    own: OwnTree | None = None  # with --own

    def as_text(self) -> str:
        c = self.counts
        lines = [
            f"Strom je v prameni {self.source}.",
            f"Zápisy: nových {c.records_new}, upravených {c.records_updated}, beze změny {c.records_unchanged}, "
            f"zmizelých ze stromu {c.records_removed}",
            f"Nové persony: {c.personas_new}, nová příjmení: {c.surnames_new}",
            f"Žijící a skrytí ve stromu (jen jméno, pohlaví a u žijících rok narození): {self.living_reduced}",
        ]
        if self.own is not None:
            lines += [
                f"Založeno osob: {self.own.persons}, údajů {self.own.facts}, vztahů {self.own.relations}",
                f"Hlavní osoba: {self.own.name} ({self.own.root})",
                *(f"Nepřevzato {text}" for text in self.own.not_taken),
            ]
        if self.dropped:
            lines.append(f"Vynecháno: {', '.join(f'{what} {n}×' for what, n in self.dropped.items())}")
        return "\n".join([*lines, *self.warnings])


def run_import_gedcom(
    start: Path,
    file: Path,
    *,
    source: str | None = None,
    title: str | None = None,
    author: str | None = None,
    held_by: str | None = None,
    own: str | None = None,
    media: Path | None = None,
    force: bool = False,
) -> ImportOutput:
    """Relative paths are relative to `start`, not to the root of the project."""
    data = _read(start / file)
    parsed = parse(data)
    return _import(
        start,
        file,
        read_tree(parsed),
        _FORMATS[parsed.version],
        hashlib.sha256(data).hexdigest(),
        parsed.warnings,
        source=source,
        title=title,
        author=author,
        held_by=held_by,
        own=own,
        media=media,
        force=force,
    )


def run_import_ftb(
    start: Path,
    file: Path,
    *,
    source: str | None = None,
    title: str | None = None,
    author: str | None = None,
    held_by: str | None = None,
    own: str | None = None,
    photos: Path | None = None,
    force: bool = False,
) -> ImportOutput:
    """The backup has the numbers of the GEDCOM export of the same program, so both may go into one source."""
    sha256 = hashlib.sha256(_read(start / file)).hexdigest()
    folder = None if photos is None else start / photos
    tree = read_ftb(start / file, folder, parse_date=parse_date, parse_age=parse_age)
    unreadable = tree.dropped.get(UNREADABLE, 0)
    text = f"Některá písmena v textech zálohy nejde přečíst, místo nich je znak � (textů: {unreadable})."
    return _import(
        start,
        file,
        tree,
        "ftb",
        sha256,
        (text,) if unreadable else (),
        source=source,
        title=title,
        author=author,
        held_by=held_by,
        own=own,
        media=photos,
        force=force,
    )


def _import(
    start: Path,
    file: Path,
    tree: GedTree,
    format: TreeFormat,
    sha256: str,
    warnings: tuple[str, ...],
    *,
    source: str | None,
    title: str | None,
    author: str | None,
    held_by: str | None,
    own: str | None,
    media: Path | None,
    force: bool,
) -> ImportOutput:
    if own is not None and held_by is not None:
        raise RodokmenError(
            "usage", "--own a --held-by nejdou dohromady.", hint="vlastní strom vede ten, koho píšeš do --own"
        )
    project = load_project(start)
    if media is not None and not (start / media).is_dir():
        raise RodokmenError("media_dir_missing", f"Složka {media} neexistuje.", "zadej složku se soubory stromu")
    opts = ImportOptions(
        file=_in_project(project.root, start / file),
        format=format,
        source=None if source is None else _id(SourceId, source),
        title=title,
        author=author,
        held_by=None if held_by is None else _id(PersonId, held_by),
        media_dir=None if media is None else _in_project(project.root, start / media),
        force=force,
        now=clock.now(),
    )
    with Store.open(project) as store:
        owner = None
        if own is not None:
            check_empty(store)
            owner = find_owner(tree, own)
        result = import_tree(store, tree, opts, sha256)
        founded = None if owner is None else found_people(store, result.source, owner, opts.now)
        nobody = () if has_people(store) else (_nobody_yet(result.source),)
    return ImportOutput(
        source=result.source,
        counts=result.counts,
        dropped=result.dropped,
        living_reduced=result.living_reduced,
        warnings=(*warnings, *result.warnings, *nobody),
        own=founded,
    )


def _nobody_yet(source: SourceId) -> str:
    return (
        "V rodokmenu zatím není žádná osoba. Je-li to tvůj vlastní strom, založí je stejný příkaz "
        f'se --source {source} --own "tvoje jméno ve stromu".'
    )


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise RodokmenError(
            "input_unreadable", f"Soubor {path} nejde přečíst: {exc.strerror}", hint="zkontroluj cestu"
        ) from exc


def _in_project(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        raise RodokmenError(
            "bad_path", f"{path} je mimo projekt {root}.", hint="ulož ho nejdřív do složky projektu (dokumenty/)"
        ) from None


def _id[I: EntityId](cls: Callable[[str], I], text: str) -> I:
    try:
        return cls(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint="zkontroluj ID") from exc
