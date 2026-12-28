"""rodokmen cache: the image cache shared with the old tools, and images from the user's browser stored in it."""

import re
import shutil
import sys
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path

from PIL import Image

from rodokmen.archives.browser import (
    TILE_SIZE,
    TILED_SITES,
    browser_key,
    compose_from_browser,
    permalink,
    read_snippet_result,
)
from rodokmen.commands.brake import BrakeContext, cache_lines, open_brake, unreadable_lines
from rodokmen.commands.download import Recorded, Recorder, recorder_for
from rodokmen.commands.image import checked_out
from rodokmen.errors import RodokmenError
from rodokmen.images import ops
from rodokmen.model.base import FilePath, evolve
from rodokmen.net.brake import CacheStat
from rodokmen.net.cache import CacheUsage, ImageCache, cache_limit, cache_root
from rodokmen.net.clock import Clock
from rodokmen.net.state import StateStore
from rodokmen.output import Output


class CacheStatusOutput(CacheUsage, Output):
    root: FilePath
    sites: tuple[CacheStat, ...]  # downloads and images spared per site, as counted by the brake

    def as_text(self) -> str:
        head = (
            f"{self.root}: {self.files} souborů, {self.bytes / 1024**2:.0f} MB z {self.limit / 1024**3:g} GB "
            "(nejdéle nepoužité se nad limitem mažou samy)"
        )
        return "\n".join([head, *cache_lines(self.sites)])


def run_cache_status(
    start: Path | None, *, clock: Clock | None = None, store: StateStore | None = None
) -> CacheStatusOutput:
    status = open_brake(start, packaged_fallback=True, clock=clock, store=store).brake.status()
    for line in unreadable_lines(status.unreadable):
        print(line, file=sys.stderr)
    root = cache_root()
    usage = ImageCache(root, cache_limit()).usage()
    return CacheStatusOutput.model_validate(usage.model_dump() | {"root": root, "sites": status.cache})


class StoredImageOutput(Output):
    """The picture in the cache after the command; `stored` is False when the one already there stays."""

    path: FilePath
    width: int
    height: int
    stored: bool
    already_cached: bool
    out: FilePath | None = None
    overview: FilePath | None = None
    recorded: Recorded | None = None
    note: str | None = None

    def as_text(self) -> str:
        size = f"({self.width} × {self.height})"
        if self.stored:
            lines = [f"uloženo: {self.path} {size}"]
        else:
            lines = [
                f"v mezipaměti už je snímek {size}, nový nemá aspoň stejnou šířku i výšku – nechávám ho: {self.path}"
            ]
        if self.note:
            lines.append(self.note)
        lines += _written_lines(self.out, self.overview)
        return "\n".join([*lines, *([self.recorded.as_text()] if self.recorded else [])])


class FindImageOutput(Output):
    found: bool
    path: FilePath | None = None
    width: int | None = None
    height: int | None = None
    overview: FilePath | None = None

    def status_code(self) -> int:
        return 0 if self.found else 1

    def as_text(self) -> str:
        if not self.found:
            return "snímek v mezipaměti není"
        return "\n".join([f"{self.path} ({self.width} × {self.height})", *_written_lines(None, self.overview)])


def run_cache_store(
    start: Path | None,
    result: Path,
    *,
    out: Path | None = None,
    overview: bool = False,
    search: str | None = None,
    found: str | None = None,
) -> StoredImageOutput:
    """Store the image a browser snippet saved to `result`; the file is deleted once everything has succeeded."""
    if out:
        checked_out(out)
    recorder = recorder_for(start, out, search=search, found=found)
    ctx = open_brake(start, packaged_fallback=True)
    image = read_snippet_result(result)
    overview_path = _overview_path(ctx, image.key, out) if overview else None
    if any(copy and _same_file(copy, result) for copy in (out, overview_path)):
        raise RodokmenError("usage", f"--out by přepsal vstupní soubor {result}", "zvol pro --out jiný soubor")
    size = _size(image.data)
    if size is None:
        raise RodokmenError(
            "image_invalid", "snímek z prohlížeče není čitelný obrázek", "počkej na načtení a ulož ho znovu"
        )
    stored = _store(image.key, image.data, size, out, overview_path)
    if stored.stored:
        ctx.brake.count(image.site, len(image.data), from_disk=False)  # the browser downloaded it from the archive
    try:
        result.unlink()
    except OSError as exc:
        raise RodokmenError(
            "file_not_deleted",
            f"snímek je uložený ({stored.path}), ale {result} nejde smazat ({exc})",
            "smaž ho",
        ) from exc
    if stored.stored and stored.already_cached:  # loaded again, or this command repeated after a failed copy
        note = "nahradil dřívější uložení; jestli snímek v mezipaměti je, zjistí „rodokmen cache find ADRESA“"
        stored = evolve(stored, note=note)
    return _recorded(stored, recorder, image.address)


def run_cache_find(start: Path | None, address: str, *, overview: bool = False) -> FindImageOutput:
    """The stored image of an address from the browser; a hit counts as an opening the archive was spared."""
    ctx = open_brake(start, packaged_fallback=True)
    source = browser_key(address)
    if source is None:
        return FindImageOutput(found=False)
    key, site = source
    path = _cache().find_key(key)
    size = _size(path) if path else None
    if path is None or size is None:
        return FindImageOutput(found=False)
    overview_path = _overview_path(ctx, key, None) if overview else None
    if overview_path:
        ops.overview(path, overview_path)
    ctx.brake.count(site, path.stat().st_size, from_disk=True)
    return FindImageOutput(found=True, path=path, width=size[0], height=size[1], overview=overview_path)


def run_cache_from_chrome(
    start: Path | None,
    address: str,
    image_path: str,
    dimensions: str,
    *,
    out: Path | None = None,
    overview: bool = False,
    full: bool = False,
    folders: Sequence[Path] | None = None,
    search: str | None = None,
    found: str | None = None,
) -> StoredImageOutput:
    """Compose an image from the tiles in the browser cache and store it. Not counted, like in the old tool."""
    if out:
        checked_out(out)
    recorder = recorder_for(start, out, search=search, found=found)
    source = browser_key(address)
    size = re.fullmatch(r"(\d{1,6})[x×](\d{1,6})", dimensions)
    if source is None or source[1] not in TILED_SITES or size is None:
        raise RodokmenError(
            "usage",
            "složit jde jen snímek ZA Opava nebo AHMP: chci adresu showZoomifySeparate…myImageUuid=… a rozměr ŠxV",
            'rodokmen cache from-chrome "ADRESA" Z.imagePath Z.imageWxZ.imageH',
        )
    width, height = int(size[1]), int(size[2])
    if width * height > ops.MAX_PIXELS:
        raise RodokmenError("usage", f"rozměr {dimensions} je příliš velký", "zadej Z.imageW x Z.imageH")
    key = source[0]
    overview_path = None
    if overview:
        overview_path = _overview_path(open_brake(start, packaged_fallback=True), key, out)
    image = compose_from_browser(image_path, width, height, full=full, folders=folders)
    if image.data is None:
        rows = [row for _, row in image.missing]
        raise RodokmenError(
            "missing_tiles",
            f"v mezipaměti prohlížeče chybí {len(image.missing)} dlaždic "
            f"(řádky {min(rows)}–{max(rows)} z {-(-image.height // TILE_SIZE)})",
            "Prohlížeč snímků je nenačetl: projdi stránku po pohledech "
            f"(Z.Viewport.zoomAndPanToView(x, y, {1 if full else 0.5}), pauza 2,5 s) a spusť znovu. "
            "Když nepřibudou ani potom, mezipaměť prohlížeče se nedá číst – čti ze snímků obrazovky.",
        )
    stored = _store(key, image.data, (image.width, image.height), out, overview_path)
    return _recorded(stored, recorder, address)


def _recorded(stored: StoredImageOutput, recorder: Recorder | None, address: str) -> StoredImageOutput:
    if recorder is None or stored.out is None:
        return stored
    done = recorder.record(stored.out, permalink(address))
    if isinstance(done, str):
        return evolve(stored, note="\n".join(filter(None, (stored.note, done))))
    return evolve(stored, recorded=done)


def _cache() -> ImageCache:
    return ImageCache(cache_root(), cache_limit())


def _store(key: str, data: bytes, size: tuple[int, int], out: Path | None, overview: Path | None) -> StoredImageOutput:
    """Store the picture unless the cached one is larger in any dimension, then write the copies from the cache."""
    cache = _cache()
    path = cache.find_key(key)
    old_size = _size(path) if path else None
    if path is None and cache.path_for_key(key).exists():  # its size is unknown, it could be the larger one
        raise RodokmenError(
            "cache_unreadable", f"uložený snímek {cache.path_for_key(key)} nejde přečíst", "zkontroluj práva souboru"
        )
    keep = old_size is not None and (old_size[0] > size[0] or old_size[1] > size[1])
    if not keep:
        path = cache.store_key(key, data)
    if path is None:
        raise RodokmenError("cache_write", f"do {cache_root()} nejde zapisovat", "zkontroluj práva a místo na disku")
    if out:
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, out)
        except OSError as exc:
            raise RodokmenError(
                "image_write", f"Obrázek {out} se nepodařilo uložit ({exc}).", "Zkontroluj cílovou složku."
            ) from exc
    if overview:
        ops.overview(path, overview)
    width, height = old_size if keep and old_size else size
    return StoredImageOutput(
        path=path,
        width=width,
        height=height,
        stored=not keep,
        already_cached=old_size is not None,
        out=out,
        overview=overview,
    )


def _overview_path(ctx: BrakeContext, key: str, out: Path | None) -> Path:
    """Beside `out`, otherwise in the working folder of the project."""
    if out:
        return out.with_name(f"{out.stem}-prehled.jpg")
    if ctx.project is None:
        raise RodokmenError(
            "out_required", "Mimo projekt nevím, kam přehled uložit.", "Spusť příkaz v projektu, nebo bez --overview."
        )
    name = key.removesuffix(".jpg").replace("/", "-")
    return ctx.project.root / "pracovni" / "archiv" / f"{name}-prehled.jpg"


def _same_file(a: Path, b: Path) -> bool:
    """The same file, also through a link."""
    try:
        return a.samefile(b)
    except OSError:  # `a` does not exist yet
        return False


def _size(image: Path | bytes) -> tuple[int, int] | None:
    """Size from the header; None when it is not a readable picture."""
    try:
        with Image.open(BytesIO(image) if isinstance(image, bytes) else image) as opened:
            return opened.size
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def _written_lines(out: Path | None, overview: Path | None) -> list[str]:
    return [str(out)] * (out is not None) + [f"přehled: {overview}"] * (overview is not None)
