"""Writing an export together with its pictures: a folder (Family Tree Builder) or a ZIP.

No file goes out with its metadata (`clean`); what cannot be cleaned is left out and reported. The originals of the
project are never changed.

Everything is written beside the target first and only then put in its place, so a failure leaves the old export.
"""

import hashlib
import os
import shutil
import tempfile
import zipfile
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO, Final

from PIL import Image, ImageChops, ImageFilter, ImageOps

from rodokmen.durable import full_sync
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.build import ExportBuild, with_head
from rodokmen.exchange.export.clean import UncleanError, cleaned
from rodokmen.exchange.export.ftb import FullCrop, PictureNumbers
from rodokmen.exchange.export.options import GED, ExportTarget
from rodokmen.gedcom.lines import MAX_LINE, GedNode, serialize
from rodokmen.images import ops
from rodokmen.locks import lock, open_folder, unlock
from rodokmen.model.base import Frozen
from rodokmen.model.text import ProjectPath
from rodokmen.system import SYSTEM

MEDIA: Final = "media"
_FINDER: Final = ".DS_Store"  # macOS puts it into every folder somebody looks into
_STAGING_SUFFIX: Final = ".tmp"
_JPEG: Final = (".jpg", ".jpeg")
_ZIP_TIME: Final = (1980, 1, 1, 0, 0, 0)  # the same content gives the same file
_DEEPEST: Final = 4  # level of `FILE` in a citation of an event (one digit anyway)
_AROUND: Final = 4  # pixels each way
# Of 255. A crop made smaller and saved as JPEG of quality 80-90 gives means up to 3 and absolute ones up to 11 in grey,
# a covered word 17 and 18 or more. In colour, which JPEG keeps in less detail, even an unedited one gives means up to 9
# (more around small writing in a full colour) and absolute ones as high as an edit, so only the mean is used there.
_GREY_MEAN: Final = 4
_GREY_ABSOLUTE: Final = 12
_COLOUR_MEAN: Final = 10


class FolderResult(Frozen):
    ged: Path  # for a ZIP the ZIP itself
    media_count: int  # files in `media/`
    missing: tuple[ProjectPath, ...]  # files of the project that could not be read; nothing refers to them
    warnings: tuple[str, ...] = ()


def write_folder(build: ExportBuild, out_dir: Path, *, absolute_paths: bool, overwrite: bool = False) -> FolderResult:
    """`rodokmen.ged` and `media/` in `out_dir`; the rest of the folder is never touched."""
    check_folder(out_dir, overwrite=overwrite)
    with _errors(out_dir):
        out_dir.parent.mkdir(exist_ok=True)
        with _alone_in(out_dir.parent), _staging(out_dir) as staging:
            left = _leftovers(out_dir, staging)
            new, old = staging / "new", staging / "old"
            new.mkdir()
            old.mkdir()
            sizes, missing, unclean = _place_pictures(build, new)
            data = _gedcom(build, sizes, str(out_dir) if absolute_paths else None)
            (new / GED).write_bytes(data)
            check_folder(out_dir, overwrite=overwrite)  # it may have changed while the pictures were copied
            _swap(new, old, out_dir)
    warnings = _path_warnings(out_dir, sizes) if absolute_paths and build.opts.target is ExportTarget.FTB else ()
    return FolderResult(
        ged=out_dir / GED, media_count=len(sizes), missing=missing, warnings=(*left, *unclean, *warnings)
    )


def write_zip(build: ExportBuild, out: Path, *, overwrite: bool = False) -> FolderResult:
    """`rodokmen.ged` and `media/` with relative paths."""
    with _errors(out):
        out.parent.mkdir(exist_ok=True)
        with _alone_in(out.parent), _staging(out) as staging:
            left = _leftovers(out, staging)
            sizes, missing, unclean = _place_pictures(build, staging)

            def write(file: BinaryIO) -> None:
                with zipfile.ZipFile(file, "w") as archive:
                    info = _zip_info(GED, zipfile.ZIP_DEFLATED)
                    archive.writestr(info, _gedcom(build, sizes, None))
                    for path, size in sizes.items():
                        info = _zip_info(path, zipfile.ZIP_STORED)
                        info.file_size = size
                        with (staging / path).open("rb") as src, archive.open(info, "w") as dst:
                            shutil.copyfileobj(src, dst)

            _replace(out, write, overwrite=overwrite, inside=staging)  # after a kill `_leftovers` names it
    return FolderResult(ged=out, media_count=len(sizes), missing=missing, warnings=(*left, *unclean))


def replace_file(target: Path, write: Callable[[BinaryIO], object], *, overwrite: bool) -> None:
    """Atomic: the file is either complete or as it was."""
    with _errors(target):
        _replace(target, write, overwrite=overwrite)


@contextmanager
def set_aside(target: Path) -> Generator[None]:
    """The file is not there during the block; when the block fails, it comes back, otherwise it is deleted. A kill
    leaves it in a hidden folder beside."""
    aside: Path | None = None
    if target.exists():
        with _errors(target):
            aside = Path(tempfile.mkdtemp(dir=target.parent, prefix=f".{target.name}.", suffix=_STAGING_SUFFIX))
            target.rename(aside / target.name)
    try:
        yield
    except BaseException:
        if aside is not None:
            with suppress(OSError):  # the error of the block says more; the file stays in `aside`
                (aside / target.name).rename(target)
                aside.rmdir()
        raise
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)


def _replace(target: Path, write: Callable[[BinaryIO], object], *, overwrite: bool, inside: Path | None = None) -> None:
    """Written first in `inside` (a folder on the same disk), else beside the target."""
    target.parent.mkdir(exist_ok=True)
    fd, name = tempfile.mkstemp(dir=inside or target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            write(f)
            f.flush()
            full_sync(f.fileno())
        if target.exists() and not overwrite:  # it came while the export was being built
            raise file_exists(target)
        SYSTEM.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)


def check_folder(out_dir: Path, *, overwrite: bool) -> None:
    """Only a missing or empty folder, or with `overwrite` one with nothing but a previous export."""
    if not out_dir.exists():
        return
    if not out_dir.is_dir():
        raise RodokmenError("not_a_directory", f"{out_dir} není složka.", "zvol jinou složku přes --out")
    found = {p.name: p for p in out_dir.iterdir() if p.name != _FINDER}
    if not found:
        return
    foreign = sorted(found.keys() - {GED, MEDIA})
    ged, media = found.get(GED), found.get(MEDIA)
    if ged is None or (ged.is_dir() and not ged.is_symlink()):
        foreign += [name for name in (GED, MEDIA) if name in found]  # somebody's folder of that name, not an export
    elif media is not None and not (media.is_dir() or media.is_symlink()):
        foreign.append(MEDIA)
    if foreign:
        raise RodokmenError(
            "folder_not_export",
            f"Složka {out_dir} obsahuje i něco jiného než předchozí export ({', '.join(foreign[:5])}), "
            "nic jsem nezměnil.",
            "zvol jinou složku přes --out, nebo z ní cizí soubory přesuň",
        )
    if not overwrite:
        raise file_exists(out_dir)


def file_exists(target: Path) -> RodokmenError:
    return RodokmenError("file_exists", f"{target} už existuje, nic jsem nezměnil.", "přidej --overwrite")


# --- replacing ---


@contextmanager
def _errors(target: Path) -> Generator[None]:
    try:
        yield
    except OSError as exc:
        hint = "zkontroluj práva a volné místo, nebo zvol jiné místo přes --out"
        raise RodokmenError("cannot_write", f"Do {target} nejde zapsat: {exc.strerror or exc}.", hint) from exc


@contextmanager
def _alone_in(folder: Path) -> Generator[None]:
    """Two exports at once could mix or lose one."""
    fd = open_folder(folder)
    try:
        try:
            lock(fd, timeout_s=0)
        except BlockingIOError:
            raise RodokmenError(
                "export_running", f"Do složky {folder} právě zapisuje jiný export.", "zkus to, až doběhne"
            ) from None
        try:
            yield
        finally:
            unlock(fd)
    finally:
        os.close(fd)


def _staging_prefix(target: Path) -> str:
    return f".{target.name}.export-"


def _leftovers(target: Path, staging: Path) -> tuple[str, ...]:
    """What a killed export of `target` left behind; under the lock nobody else can be using it. It is never deleted: it
    may hold the previous export."""
    names = sorted(
        str(p)
        for p in target.parent.iterdir()
        if p != staging and p.name.startswith(_staging_prefix(target)) and p.name.endswith(_STAGING_SUFFIX)
    )
    if not names:
        return ()
    return (
        f"Po přerušeném exportu zůstalo: {', '.join(names)}. Může v tom být předchozí export (složka old); "
        "když ho nepotřebuješ, smaž to.",
    )


@contextmanager
def _staging(target: Path) -> Generator[Path]:
    """A folder on the same disk as the target. It stays only when it holds an old export that could not go back."""
    folder = Path(tempfile.mkdtemp(dir=target.parent, prefix=_staging_prefix(target), suffix=_STAGING_SUFFIX))
    try:
        yield folder
    except _NotReturnedError as exc:
        raise RodokmenError(
            "cannot_write", f"Výměna exportu selhala ({exc}).", f"předchozí export je v {folder / 'old'}"
        ) from exc
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    shutil.rmtree(folder, ignore_errors=True)


class _NotReturnedError(Exception):
    """The old export could not be put back."""


def _swap(new: Path, old: Path, out_dir: Path) -> None:
    """Exchange both items by renaming; a link is renamed itself, never what it leads to."""
    created = not out_dir.exists()
    out_dir.mkdir(exist_ok=True)
    done: list[tuple[Path, Path]] = []
    try:
        for name in (MEDIA, GED):
            for source, target in ((out_dir / name, old / name), (new / name, out_dir / name)):
                if os.path.lexists(source):
                    source.rename(target)
                    done.append((source, target))
    except BaseException as exc:
        try:
            for source, target in reversed(done):
                target.rename(source)
            if created:
                out_dir.rmdir()
        except OSError as stuck:
            raise _NotReturnedError(str(stuck)) from exc
        raise


# --- pictures ---


def _place_pictures(
    build: ExportBuild, folder: Path
) -> tuple[dict[str, int], tuple[ProjectPath, ...], tuple[str, ...]]:
    """Copy the pictures into `folder` without their metadata; returns their sizes there, the files that could not be
    read and a warning for every file that could not be cleaned."""
    (folder / MEDIA).mkdir()
    sizes: dict[str, int] = {}
    missing = set(build.missing)
    unclean: list[str] = []
    cropper = FullCropper(build.root)

    def original(path: str) -> str:
        return build.full_crops[path].original if path in build.full_crops else ""

    for path in sorted(build.media, key=original):  # crops of one page together: it is decoded once
        source, target, full = build.media[path], folder / path, build.full_crops.get(path)
        if full is None or not cropper.cut(full, build.root / source, target):
            try:
                data = (build.root / source).read_bytes()
            except OSError:
                missing.add(source)
                continue
            try:
                target.write_bytes(cleaned(data))
            except UncleanError as error:
                unclean.append(f"{source} jsem vynechal, protože z něj neumím odstranit metadata: {error}")
                continue
        sizes[path] = target.stat().st_size
    return sizes, tuple(sorted(missing)), tuple(sorted(unclean))


class FullCropper:
    """Cuts crops out of their originals again, only where that shows the same as the crop does, just larger.

    The area of another original, a wrong area or a crop with something covered would show what the crop does not; in
    doubt the crop stays as it is. The last original is kept decoded.
    """

    def __init__(self, root: Path) -> None:
        self._root = root
        self._last: tuple[str, str] | None = None  # path and sha256 of the original
        self._page: ops.Picture | None = None

    def cut(self, full: FullCrop, shown: Path, out: Path) -> bool:
        page = self._original(full) if out.suffix.lower() in _JPEG else None
        if page is None:
            return False
        try:
            crop = ops.load(shown, upright=True)
        except RodokmenError:
            return False
        area = full.region
        right, bottom = area.x + area.width, area.y + area.height
        if right > page.image.width or bottom > page.image.height or area.width <= crop.image.width:
            return False
        cut = page.image.crop((area.x, area.y, right, bottom))
        if not _same_picture(cut, crop.image):
            return False
        ops.save(cut, out, quality=92, icc=page.icc)
        return True

    def _original(self, full: FullCrop) -> ops.Picture | None:
        if self._last != (full.original, full.sha256):
            self._last, self._page = (full.original, full.sha256), None
            path = self._root / full.original
            try:
                with path.open("rb") as file:
                    unchanged = hashlib.file_digest(file, "sha256").hexdigest() == full.sha256
                self._page = ops.load(path, upright=True) if unchanged else None
            except (OSError, RodokmenError):
                pass
        return self._page


def _same_picture(large: Image.Image, small: Image.Image) -> bool:
    """Whether `small` is `large` made smaller, up to what resampling and JPEG do; compared in the size of `small`.

    Around every pixel two means are taken: of the difference (noise cancels out in it, so even a faint word covered
    in the colour of the paper stands out) and of its absolute value (a blurred word keeps its mean).

    Known limits: an edit smaller than a word, in ink within about 20 levels of the paper, is not told from the noise;
    nor is a blur of writing that differs from the paper only in colour and not in brightness.
    """
    # both sides of the crop were rounded to whole pixels
    if abs(large.width * small.height - large.height * small.width) > large.width + large.height:
        return False
    fitted = ImageOps.fit(large, small.size, Image.Resampling.LANCZOS)
    grey, small_grey = fitted.convert("L"), small.convert("L")
    if _highest(ImageChops.difference(_means(grey), _means(small_grey))) > _GREY_MEAN:
        return False
    if _highest(_means(ImageChops.difference(grey, small_grey))) > _GREY_ABSOLUTE:
        return False
    if large.mode == small.mode == "L":
        return True
    colours = (_means(fitted.convert("RGB")), _means(small.convert("RGB")))
    return _highest(ImageChops.difference(*colours)) <= _COLOUR_MEAN


def _means(image: Image.Image) -> Image.Image:
    return image.filter(ImageFilter.BoxBlur(_AROUND))


def _highest(image: Image.Image) -> int:
    return max(image.tobytes())


# --- the file ---


def _gedcom(build: ExportBuild, sizes: Mapping[str, int], base: str | None) -> bytes:
    ftb = build.opts.target is ExportTarget.FTB
    records = _with_files(build.records, sizes, base, PictureNumbers() if ftb else None)
    # FTB reads a path with diacritics only from a file with a BOM
    return serialize(with_head(records, build.opts), build.opts.version, bom=ftb, crlf=ftb)


def _with_files(
    records: Sequence[GedNode], sizes: Mapping[str, int], base: str | None, numbers: PictureNumbers | None
) -> tuple[GedNode, ...]:
    """Final paths (and numbers) of the pictures; those without a file are left out, also what points to them."""

    def is_lost(node: GedNode) -> bool:
        path = node.text("FILE")
        return node.tag == "OBJE" and path is not None and path not in sizes

    lost = {r.xref for r in records if is_lost(r)} - {None}

    def rewrite(node: GedNode) -> GedNode:
        kept = (c for c in node.children if not is_lost(c) and not (c.tag == "OBJE" and c.value in lost))
        children = tuple(rewrite(c) for c in kept)
        value = node.value
        if node.tag == "FILE" and value is not None and base is not None:
            value = os.path.join(base, *value.split("/"))  # not through `line`: spaces of a path stay as they are
        if node.tag == "OBJE" and numbers is not None and (path := node.text("FILE")) is not None:
            children += numbers.lines(node, sizes[path])
        return GedNode(tag=node.tag, xref=node.xref, value=value, children=children)

    return tuple(rewrite(r) for r in records if not is_lost(r))


def _path_warnings(out_dir: Path, sizes: Mapping[str, int]) -> tuple[str, ...]:
    """What `serialize` has to do with a path so that FTB may not find the picture."""
    paths = [os.path.join(out_dir, *path.split("/")) for path in sizes]
    out: list[str] = []
    if any("@" in p for p in paths):
        out.append(
            f"V cestě {out_dir} je znak @, který GEDCOM zapisuje zdvojeně; Family Tree Builder pak obrázky nemusí "
            "najít. Zvol přes --out složku bez něj."
        )
    if any(len(f"{_DEEPEST} FILE {p.replace('@', '@@')}") > MAX_LINE for p in paths):
        out.append(
            f"Cesta {out_dir} je moc dlouhá na jeden řádek GEDCOM; Family Tree Builder pak obrázky nemusí najít. "
            "Zvol přes --out složku s kratší cestou."
        )
    return tuple(out)


def _zip_info(path: str, compression: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(path, _ZIP_TIME)
    info.compress_type = compression
    info.external_attr = 0o644 << 16
    return info
