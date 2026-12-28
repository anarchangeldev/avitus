"""rodokmen image: crops, reading aids and the folio estimate over scans already on disk (no network; only
`book-map` and `columns` given a book instead of files download it first, `image_fetch`).

No command writes entities: `crop` and `frame` return a `draft` finding that `rodokmen write` stores."""

import hashlib
import re
import tempfile
import unicodedata
from collections.abc import Iterable
from itertools import batched
from pathlib import Path

from rodokmen.commands.image_draft import finish, prepare
from rodokmen.errors import RodokmenError
from rodokmen.images.bookmap import frame_labels, montage, parse_columns, strips
from rodokmen.images.folio import folio_estimate, folio_missing, folio_order, folio_pairs, is_folio
from rodokmen.images.ops import Box, ImageInfo, crop, draw_frame, halves, overview
from rodokmen.model.base import FilePath, Frozen, evolve
from rodokmen.model.enums import MediaKind, RecordKind
from rodokmen.model.ids import SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Record
from rodokmen.output import Output
from rodokmen.project import find_config, load_project
from rodokmen.storage.store import Store
from rodokmen.system import SYSTEM
from rodokmen.write.finding import Finding

WEB_SIDE = 1800
TOP_STRIP = "0,0,1,0.15"  # the head of a page: village and year
_PER_SHEET = 15  # pictures below each other; more cannot be read at once
COLUMNS_NOTE = "Čti každý pruh zvlášť, řádek po řádku; „není v rejstříku“ piš až po přečtení všech pruhů."
_WORK = "pracovni"
_KEPT = ("zdroje", "vyrezy")  # evidence of the project: only `crop` writes there
_KEY = re.compile(r"[\w.-]+")  # letters of any language, digits, _ . -
_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".webp", ".bmp")


class ImagesOutput(Output):
    files: tuple[ImageInfo, ...]
    note: str | None = None
    draft: Finding | None = None  # for `rodokmen write`; only `crop` and `frame` make one

    def as_text(self) -> str:
        lines = [f"{f.path} ({f.width}×{f.height} px)" for f in self.files]
        lines += [self.note] if self.note else []
        lines += [f"Nález pro `rodokmen write`: {self.draft.model_dump_json()}"] if self.draft else []
        return "\n".join(lines)


class CropOutput(ImagesOutput):
    replaced: tuple[FilePath, ...] = ()  # files of the same key that the crop overwrote


class SheetFrame(Frozen):
    label: str  # "sn. 12" = frame number from the name, "obr. 3" = only the position in the list
    source: FilePath | None = None  # None = downloaded only for the map


class Sheet(Frozen):
    path: FilePath
    frames: tuple[SheetFrame, ...]


class BookMapOutput(ImagesOutput):
    sheets: tuple[Sheet, ...]

    def as_text(self) -> str:
        lines = [super().as_text()]
        for sheet in self.sheets:
            lines.append(f"{sheet.path} – {', '.join(f.label for f in sheet.frames)}")
            lines += [f"  {f.label} = {f.source}" for f in sheet.frames if f.source is not None]
        return "\n".join(lines)


class FolioEstimate(Frozen):
    target: str
    frame: int
    note: str | None = None


class FolioOutput(Output):
    estimates: tuple[FolioEstimate, ...]
    warnings: list[str]
    advice: str = "Odhad – na snímku ověř číslo listu; když nesedí, přidej tu dvojici a spusť znovu."
    pagina: bool = False

    def as_text(self) -> str:
        unit = "pagina" if self.pagina else "folio"
        lines = [f"{unit} {e.target} → snímek ≈ {e.frame}" + (f" – {e.note}" if e.note else "") for e in self.estimates]
        return "\n".join([*self.warnings, *lines, self.advice])


def run_crop(
    start: Path, scan: Path, key: str, box: str | None, contrast: bool, original: str | None = None
) -> CropOutput:
    """The entry twice, like vyrez.py: full resolution in zdroje/ and at most 1800 px in vyrezy/ for the web.

    Existing files of the same key are overwritten (a corrected crop) and listed in `replaced`; the input itself
    is protected. Both files are prepared before either is replaced. `original` (`--from`) is the file the scan
    comes from, as an ID or a path relative to `start`."""
    key = _checked_key(key)
    area = None if box is None else Box.parse(box)
    root = _root(start)
    full, small = root / "zdroje" / f"{key}.jpg", root / "vyrezy" / f"{key}.jpg"
    _keep_source(
        [scan],
        [full, small],
        "Výřez dělej ze snímku celé stránky (pracovni/…); když máš jen tento soubor, zkopíruj ho nejdřív "
        "do pracovni/ a výřez udělej z kopie.",
    )
    plan = prepare(root, start, scan, [full, small], original)  # refuses before anything is written
    try:
        with tempfile.TemporaryDirectory(dir=root, prefix=".vyrez_") as folder:  # same disk: renames only
            whole = crop(scan, Path(folder) / "full.jpg", area, contrast=contrast)
            web = crop(whole.path, Path(folder) / "web.jpg", None, max_side=WEB_SIDE, quality=85)
            replaced = tuple(target for target in (full, small) if target.is_file())
            _install([(whole.path, full), (web.path, small)])
    except OSError as exc:
        raise RodokmenError(
            "image_write",
            f"Výřez {key} se nepodařilo uložit ({exc}).",
            "Zkontroluj složky zdroje/ a vyrezy/ a místo na disku.",
        ) from exc
    notes = ["zvýšený kontrast – poznamenej to v přepisu"] if contrast else []
    if replaced:
        notes.append(f"přepsány dřívější soubory: {', '.join(str(p) for p in replaced)}")
    files = (evolve(whole, path=full), evolve(web, path=small, region=whole.region))
    draft, draft_notes = finish(plan, MediaKind.CROP, {"@crop_full": files[0], "@crop_web": files[1]})
    notes += draft_notes
    return CropOutput(files=files, note="; ".join(notes) or None, replaced=replaced, draft=draft)


def run_frame(start: Path, scan: Path, box: str, original: str | None = None) -> ImagesOutput:
    area = Box.parse(box)
    root = _root(start)
    out = root / _WORK / f"ramecek_{_aid_name(scan)}.jpg"
    _keep_source([scan], [out], "Rámeček kresli do výřezu nebo snímku, ne do kontrolního obrázku.")
    plan = prepare(root, start, scan, [out], original)
    info = draw_frame(scan, out, area)
    draft, draft_notes = finish(plan, MediaKind.FRAME, {"@frame": info})
    notes = ["Prohlédni si ho: obepíná rámeček celý čtený zápis (jméno, data, rodiče, poznámky na okraji)?"]
    notes += draft_notes
    return ImagesOutput(files=(info,), note="; ".join(notes), draft=draft)


def run_verify(start: Path, cut: Path, *, vertical: bool) -> ImagesOutput:
    name = f"{_aid_name(cut)}_{'v' if vertical else 'h'}"
    return ImagesOutput(files=halves(cut, _root(start) / _WORK / "overeni", vertical=vertical, name=name))


def run_overview(start: Path, scan: Path, out: Path | None) -> ImagesOutput:
    """With `out` it works anywhere, without it the preview goes to pracovni/ of the project."""
    target = _root(start) / _WORK / f"nahled_{_aid_name(scan)}.jpg" if out is None else checked_out(out)
    _keep_source([scan], [target], "Zvol jiný soubor v --out.")
    return ImagesOutput(files=(overview(scan, target),))


def run_book_map(scans: list[Path], out: Path, *, columns: int, box: str | None) -> BookMapOutput:
    """The top strip of each picture (mapa_knihy.py --vyrez), labelled; more than fit are split into sheets."""
    if not scans or not 1 <= columns <= 12:
        raise RodokmenError(
            "usage", "Mapa knihy chce aspoň jeden snímek a --columns 1 až 12.", "rodokmen image book-map --help"
        )
    area = Box.parse(box or TOP_STRIP)
    out = checked_out(out)
    _keep_source(scans, sheet_targets(out, len(scans), columns), "Zvol jiný soubor v --out.")
    with tempfile.TemporaryDirectory(prefix="mapa_") as folder:
        cuts = [Path(folder) / f"{index}.jpg" for index in range(len(scans))]
        for scan, cut in zip(scans, cuts, strict=True):
            crop(scan, cut, area, quality=95)
        # labelled once over all pictures: a position does not start again on the next sheet
        return assemble_map(cuts, out, columns=columns, labels=frame_labels(scans), sources=scans)


def sheet_targets(out: Path, count: int, columns: int) -> list[Path]:
    per_sheet = _PER_SHEET if columns == 1 else columns
    sheets = -(-count // per_sheet)
    return [out] if sheets == 1 else [out.with_name(f"{out.stem}_{n}{out.suffix}") for n in range(1, sheets + 1)]


def assemble_map(
    cuts: list[Path], out: Path, *, columns: int, labels: list[str], sources: list[Path] | None
) -> BookMapOutput:
    """The sheets of a book map from pictures already cut to what it shows."""
    groups = batched(range(len(cuts)), _PER_SHEET if columns == 1 else columns, strict=False)
    files: list[ImageInfo] = []
    sheets: list[Sheet] = []
    for group, target in zip(groups, sheet_targets(out, len(cuts), columns), strict=True):
        files.append(montage([cuts[i] for i in group], target, columns=columns, labels=[labels[i] for i in group]))
        frames = tuple(SheetFrame(label=labels[i], source=None if sources is None else sources[i]) for i in group)
        sheets.append(Sheet(path=target, frames=frames))
    return BookMapOutput(files=tuple(files), sheets=tuple(sheets))


def run_columns(start: Path, scan: Path, columns: int | str, box: str | None) -> ImagesOutput:
    borders = columns if isinstance(columns, int) else parse_columns(columns)
    area = None if box is None else Box.parse(box)
    out_dir = _root(start) / _WORK / "sloupce"
    name = _aid_name(scan, box or "")  # two boxes of one scan (left and right page) keep their strips apart
    files = strips(scan, out_dir, columns=borders, box=area, name=name)
    return ImagesOutput(files=files, note=COLUMNS_NOTE)


def run_folio(
    items: list[str],
    pagina: bool,
    *,
    source: str | None = None,
    kind: RecordKind | None = None,
    start: Path | None = None,
) -> FolioOutput:
    """`source`: the pairs come (also) from the records the project has of that book."""
    if source is not None:
        known, paged = _known_pairs(start or Path.cwd(), source, kind)
        items, pagina = [*known, *items], pagina or paged
    targets = [item.strip() for item in items if "=" not in item]
    pairs, warnings = folio_pairs([item for item in items if "=" in item], pagina=pagina)
    orders = [(target, folio_order(target, pagina=pagina)) for target in targets]
    if not orders:
        raise folio_missing()
    estimates: list[FolioEstimate] = []
    for target, order in orders:
        exact, note = folio_estimate(pairs, order)
        frame = round(exact)
        between = "" if abs(exact - frame) < 0.25 else f"mezi {int(exact)} a {int(exact) + 1}"
        notes = "; ".join(n for n in (between, note) if n)
        estimates.append(FolioEstimate(target=target, frame=frame, note=notes or None))
    return FolioOutput(estimates=tuple(estimates), warnings=warnings, pagina=pagina)


def _known_pairs(start: Path, source: str, kind: RecordKind | None) -> tuple[list[str], bool]:
    """`frame=page` of the records of a source, and whether they are page numbers (else folios)."""
    with Store.open(load_project(_root(start))) as store, store.read():
        store.get(SourceId(source))  # an unknown one is an error of its own
        records = [r for r in store.iter(EntityKind.RECORD) if isinstance(r, Record) and r.source == source]
    located = [(r.kind, r.locator) for r in records if (r.locator.frame or "").isdecimal()]
    pages = [(k, f"{at.frame}={at.page}") for k, at in located if (at.page or "").isdecimal()]
    folios = [(k, f"{at.frame}={at.folio}") for k, at in located if at.folio and is_folio(at.folio)]
    found = pages or folios
    kinds = sorted({k.value for k, _ in found})
    if kind is None and len(kinds) > 1:  # parts of a register are often numbered each from 1
        raise RodokmenError(
            "usage",
            f"{source} má zápisy z víc oddílů, ty bývají číslované zvlášť.",
            f"Přidej --kind {' | '.join(kinds)}.",
        )
    pairs = sorted({pair for k, pair in found if kind in (None, k)})
    if not pairs:
        raise RodokmenError(
            "no_pairs",
            f"U zápisů z {source} není číslo snímku spolu se stranou nebo foliem.",
            "Otevři v knize pár snímků a zadej dvojice snímek=folio sám.",
        )
    return pairs, bool(pages)


def _aid_name(scan: Path, variant: str = "") -> str:
    """Name of a reading aid: equally named scans from different folders must not overwrite each other's."""
    digest = hashlib.sha1(f"{scan.resolve()}\n{variant}".encode("utf-8", "surrogateescape")).hexdigest()
    return f"{scan.stem}~{digest[:6]}"


def _checked_key(key: str) -> str:
    name = unicodedata.normalize("NFC", key)  # macOS may hand over letters and accents apart
    if not _KEY.fullmatch(name) or name.startswith(".") or Path(name).suffix.lower() in _IMAGE_SUFFIXES:
        raise RodokmenError(
            "usage",
            f"Klíč {key!r} nejde použít jako jméno souboru.",
            "Jen písmena, číslice a znaky - _ . (bez mezer, složek, tečky na začátku a přípony obrázku).",
        )
    return name


def checked_out(out: Path) -> Path:
    """`--out` of any command that writes a picture: a JPEG by its name and never among the evidence."""
    hint = "Zadej --out jako soubor .jpg mimo zdroje/ a vyrezy/, např. pracovni/mapa.jpg."
    if not out.name:
        raise RodokmenError("usage", "--out neobsahuje jméno souboru.", hint)
    if out.suffix.lower() not in (".jpg", ".jpeg"):
        raise RodokmenError("usage", f"--out {out}: výsledek je JPEG, přípona musí být .jpg nebo .jpeg.", hint)
    refuse_kept(out, "--out")
    return out


def refuse_kept(out: Path, option: str) -> None:
    target = out.resolve()
    config = find_config(target.parent)
    if config is not None and target.relative_to(config.parent).parts[0].casefold() in _KEPT:
        raise RodokmenError(
            "usage",
            f"{option} {out} míří do zdroje/ nebo vyrezy/, kam zapisuje jen výřez.",
            f"Zadej {option} mimo zdroje/ a vyrezy/, např. do pracovni/.",
        )


def _install(moves: list[tuple[Path, Path]]) -> None:
    """Rename the prepared files into place, only after every target has turned out to be writable."""
    for _, target in moves:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir():
            raise IsADirectoryError(f"{target} je složka")
    for prepared, target in moves:
        SYSTEM.replace(prepared, target)


def _root(start: Path) -> Path:
    return load_project(start).root


def _keep_source(sources: Iterable[Path], targets: Iterable[Path], hint: str) -> None:
    """Writing over an input would destroy the scan and a later correction would cut an already cut picture."""
    for target in targets:
        for source in sources:
            if source.resolve() == target.resolve() or (
                source.exists() and target.exists() and source.samefile(target)
            ):
                raise RodokmenError("usage", f"Vstup {source} je zároveň výstup – příkaz by ho přepsal.", hint)
