"""rodokmen export gedcom: the family tree as a GEDCOM file for other programs and services."""

from contextlib import nullcontext
from datetime import date
from pathlib import Path
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.build import ExportBuild, build_export, with_head
from rodokmen.exchange.export.diff_people import DiffExport
from rodokmen.exchange.export.diff_report import count_to_check, decisions, diff_report
from rodokmen.exchange.export.media import check_folder, file_exists, replace_file, set_aside, write_folder, write_zip
from rodokmen.exchange.export.options import ExportOptions, ExportTarget
from rodokmen.gedcom.lines import serialize
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.git import git_output
from rodokmen.model.base import FilePath, Frozen
from rodokmen.model.ids import PersonId, SourceId
from rodokmen.output import Output
from rodokmen.project import LAYOUT, ensure_uid_namespace, is_inside, load_project
from rodokmen.storage.lock import write_lock
from rodokmen.storage.store import Store

DEFAULT_OUT: Final = Path("pracovni", "rodokmen")  # + .zip, .ged, or a folder of that name
DIFF_OUT: Final = Path("pracovni", "rozdil")  # the same for `--diff`
REPORT_SUFFIX: Final = "_zmeny.md"  # after the name of the exported file, beside it
_FREE_BUILDS: Final = 3
FORBIDDEN: Final = ("web", *LAYOUT)
WARNING_LIVING: Final = (
    "Soubor obsahuje údaje žijících a nedávno zemřelých; dostane je každá služba, kam soubor nahraješ."
)
NEXT_FTB: Final = (
    "Ve Family Tree Builderu File → Import GEDCOM → rodokmen.ged z této složky, pak program restartuj (obrázky jsou "
    "vidět až po restartu), zkontroluj fotky u osob a dej Sync. Složku před importem nepřesouvej, cesty k obrázkům "
    "jsou absolutní."
)
VERSIONS: Final = {"5.5.1": GedcomVersion.V551, "7": GedcomVersion.V7, "7.0": GedcomVersion.V7}


class DiffSummary(Frozen):
    source: SourceId
    report: FilePath  # the pairs to merge, what to decide and the steps
    new: int
    anchors: int
    changed: int  # people of the tree with news
    changed_in_file: int
    to_decide: int  # items of the report to settle before the import
    to_check: int  # new people nothing joins to the tree, and parents that are only candidates


class ExportGedcomOutput(Output):
    out: FilePath  # a ZIP, a .ged, or a folder with both `rodokmen.ged` and `media/`
    persons: int
    protected: int  # living and protected people, written without any data
    living_included: bool
    facts_withheld: int  # facts of the others left out because of their restriction
    records_beside: int  # other records of a withheld birth or death, left without their content
    media: int  # files of pictures written
    missing: tuple[str, ...]  # pictures of the project that are not on the disk
    warnings: tuple[str, ...]
    uid_namespace_created: bool
    warning_living: str | None = None
    next_step: str | None = None
    diff: DiffSummary | None = None


def run_export_gedcom(
    start: Path,
    *,
    today: date,
    target: str = "generic",
    version: str = "5.5.1",
    living: bool = False,
    restricted: bool = False,
    root: str | None = None,
    house_in_place: bool = False,
    with_media: bool = True,
    with_scans: bool = False,
    out: Path | None = None,
    overwrite: bool = False,
    diff: str | None = None,
    with_changed: bool = False,
    changed_since: str | None = None,
) -> ExportGedcomOutput:
    if with_changed and diff is None:
        raise RodokmenError("usage", "--with-changed patří k --diff.", "přidej --diff zd-… (importovaný strom)")
    if changed_since is not None and diff is None:
        raise RodokmenError("usage", "--changed-since patří k --diff.", "přidej --diff zd-… (importovaný strom)")
    to_ftb = _export_target(target) is ExportTarget.FTB
    if to_ftb and _version(version) is not GedcomVersion.V551:
        raise RodokmenError("usage", "Family Tree Builder čte jen GEDCOM 5.5.1.", "vynech --version")
    if to_ftb and not with_media:
        raise RodokmenError("usage", "--target ftb je složka pro obrázky.", "bez obrázků stačí --no-media bez --target")
    opts = ExportOptions(
        today=today,
        target=_export_target(target),
        version=_version(version),
        living=living,
        restricted=restricted,
        root=_person_id(root) if root is not None else None,
        house_in_place=house_in_place,
        with_media=with_media,
        with_scans=with_scans,
        diff=_source_id(diff) if diff is not None else None,
        with_changed=with_changed,
        changed_since=_day(changed_since) if changed_since is not None else None,
    )
    project = load_project(start)
    path = _target(project.root, start, out, opts, overwrite=overwrite)
    report = _report(project.root, path, opts, overwrite=overwrite) if diff is not None else None
    with write_lock(project.root):
        project, created = ensure_uid_namespace(project)
    with Store.open(project) as store:
        build = _build_of_one_state(store, opts)
    warnings, missing = list(build.warnings), build.missing
    content = diff_report(build.diff, opts, path).encode() if build.diff is not None else b""
    media = 0
    # away before the file is replaced: the old pairs beside a new file would point to other people
    with set_aside(report) if report is not None and overwrite else nullcontext():
        if path.suffix.lower() == ".ged" and not to_ftb:
            gedcom = serialize(with_head(build.records, opts), opts.version)
            replace_file(path, lambda file: file.write(gedcom), overwrite=overwrite)
            if build.media:
                warnings.append(
                    f"Soubor odkazuje na obrázky ({len(build.media)}), ale samotné obrázky u něj nejsou; "
                    "s obrázky ho zapíše --out soubor.zip."
                )
        else:
            if to_ftb:
                result = write_folder(build, path, absolute_paths=True, overwrite=overwrite)
            else:
                result = write_zip(build, path, overwrite=overwrite)
            media, missing = result.media_count, result.missing
            warnings += result.warnings
            if lost := [m for m in missing if m not in build.missing]:
                warnings.append(f"Obrázky, které nešlo přečíst, jsem vynechal: {', '.join(lost)}.")
    if living and may_reach_git(project.root, path):
        warnings.append(f"Git {path.name} nevynechává; dej to do .gitignore, ať to nezveřejníš.")
    summary = None
    if build.diff is not None and report is not None:
        summary = _write_report(build.diff, content, path, report, overwrite=overwrite)
        if may_reach_git(project.root, report):
            warnings.append(f"Git {report.name} nevynechává a jsou v něm jména; dej ho do .gitignore.")
        if not is_inside(report, project.root.resolve()):
            warnings.append(
                f"Přehled {report} je mimo projekt a jsou v něm jména; nikomu ho neposílej a po sloučení ho smaž."
            )
    return ExportGedcomOutput(
        out=path,
        persons=build.stats.persons,
        protected=build.stats.living + build.stats.protected,
        living_included=living,
        facts_withheld=build.stats.facts_withheld,
        records_beside=build.stats.records_beside,
        media=media,
        missing=missing,
        warnings=tuple(warnings),
        uid_namespace_created=created,
        warning_living=WARNING_LIVING if living else None,
        next_step=_next_step(summary, opts),
        diff=summary,
    )


def _build_of_one_state(store: Store, opts: ExportOptions) -> ExportBuild:
    """The export of a big tree takes tens of seconds, about as long as a writer waits for a reader. So it is built
    without a lock, again when somebody has written meanwhile, and only the last time with the writers kept out."""

    def version() -> tuple[int, int]:
        with store.read():  # waits for a write that has begun
            return store.data_version()

    for _ in range(_FREE_BUILDS):
        before = version()
        try:
            build = build_export(store, opts)
        except Exception:  # maybe only of a mixture of two states
            if version() == before:
                raise
            continue
        if version() == before:
            return build
    with store.read():
        return build_export(store, opts)


def _next_step(diff: DiffSummary | None, opts: ExportOptions) -> str | None:
    if diff is None:
        return NEXT_FTB if opts.target is ExportTarget.FTB else None
    first = f"nejdřív rozhodni, co je pod POZOR ({diff.to_decide}), pak " if diff.to_decide else ""
    first += f"zkontroluj osoby bez vazby a nejisté rodiče ({diff.to_check}), pak " if diff.to_check else ""
    how = " (Merge into project a Sync)" if opts.version is GedcomVersion.V551 else ""
    return f"Otevři přehled {diff.report}: {first}spoj kotvy podle postupu v něm{how}."


def _write_report(diff: DiffExport, content: bytes, out: Path, report: Path, *, overwrite: bool) -> DiffSummary:
    try:
        replace_file(report, lambda file: file.write(content), overwrite=overwrite)
    except RodokmenError as exc:
        raise RodokmenError(
            exc.code,
            f"Export je zapsaný v {out}, ale bez přehledu změn: {exc.message}",
            "odstraň příčinu a export zopakuj s --overwrite; bez přehledu ho neimportuj",
        ) from exc
    return DiffSummary(
        source=diff.source,
        report=report,
        new=len(diff.classes.new),
        anchors=len(diff.classes.anchors),
        changed=len(diff.classes.changed),
        changed_in_file=len(diff.changed),
        to_decide=len(decisions(diff)),
        to_check=count_to_check(diff),
    )


def _report(root: Path, out: Path, opts: ExportOptions, *, overwrite: bool) -> Path:
    """Where the report goes; checked before anything is written."""
    name = out.name if opts.target is ExportTarget.FTB else out.stem
    report = out.with_name(name + REPORT_SUFFIX).resolve()
    refuse_forbidden(root, report)
    if out.parent.exists() and not out.parent.is_dir():
        raise RodokmenError("not_a_directory", f"{out.parent} není složka.", "přesuň ten soubor, patří tam složka")
    if report.is_dir():
        raise RodokmenError("not_a_file", f"{report} je složka.", "přesuň ji, patří tam přehled změn")
    if report.exists() and not overwrite:
        raise file_exists(report)
    return report


def _source_id(text: str) -> SourceId:
    try:
        return SourceId(text)
    except ValueError as exc:
        raise RodokmenError("usage", f"--diff: {exc}", "zadej ID importovaného stromu, např. zd-0001") from exc


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise RodokmenError("usage", f"--changed-since: {text} není den.", "zadej ho jako 2026-12-31") from exc


def _export_target(text: str) -> ExportTarget:
    if text not in list(ExportTarget):
        raise RodokmenError("usage", f"Cíl {text} neznám.", "--target generic nebo --target ftb")
    return ExportTarget(text)


def _version(text: str) -> GedcomVersion:
    if text not in VERSIONS:
        raise RodokmenError("usage", f"Verzi GEDCOM {text} neumím.", "--version 5.5.1 nebo --version 7")
    return VERSIONS[text]


def _person_id(text: str) -> PersonId:
    try:
        return PersonId(text)
    except ValueError as exc:
        raise RodokmenError("usage", f"--root: {exc}", "zadej ID osoby, např. os-0001") from exc


def _target(root: Path, start: Path, out: Path | None, opts: ExportOptions, *, overwrite: bool) -> Path:
    """Where to write, with symlinks and `..` resolved."""
    to_ftb = opts.target is ExportTarget.FTB
    suffix = "" if to_ftb else ".zip" if opts.with_media else ".ged"
    default = DEFAULT_OUT if opts.diff is None else DIFF_OUT
    target = (root / default.with_suffix(suffix) if out is None else start / out.expanduser()).resolve()
    refuse_forbidden(root, target)
    allowed = (".ged", ".zip") if opts.with_media else (".ged",)
    if to_ftb and target.suffix.lower() in (".ged", ".zip"):
        raise RodokmenError("usage", f"{target}: pro Family Tree Builder je výstup složka.", "zadej --out cesta/složka")
    if not to_ftb and target.suffix.lower() not in allowed:
        raise RodokmenError(
            "usage", f"{target} nekončí na {' ani '.join(allowed)}.", f"zadej --out cesta/soubor{suffix}"
        )
    if out is not None and not target.parent.is_dir():
        raise RodokmenError("not_a_directory", f"Složka {target.parent} neexistuje.", "založ ji, nebo zvol jinou")
    if to_ftb:
        check_folder(target, overwrite=overwrite)
        return target
    if target.is_dir():
        raise RodokmenError("not_a_file", f"{target} je složka.", f"zadej --out cesta/soubor{suffix}")
    if target.exists() and not overwrite:
        raise file_exists(target)
    return target


def refuse_forbidden(root: Path, target: Path) -> None:
    for name in FORBIDDEN:
        if is_inside(target, (root / name).resolve()):
            raise RodokmenError(
                "forbidden_path",
                f"Do složky {name}/ projektu export nezapisuje.",
                "vynech --out, nebo zvol jinou složku",
            )


def may_reach_git(root: Path, target: Path) -> bool:
    """Whether `target` is in the project and its repository does not ignore it."""
    if not is_inside(target, root.resolve()) or git_output(root, "rev-parse", "--git-dir") is None:
        return False
    return git_output(root, "check-ignore", str(target)) is None  # fails when it is not ignored
