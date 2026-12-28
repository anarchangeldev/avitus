"""Single-picture operations on scans (port of vyrez.py, ramecek.py, overit.py and cache.odvod).

Every result is a JPEG in L or RGB, written atomically and stripped of metadata (the ICC profile stays while it
still describes the pixels). Whatever is looked at or cut by fractions works on the picture turned by its EXIF
orientation, so that all coordinates agree; only `downscale` keeps the stored pixels and the tag, as cache.odvod did.
"""

import math
import uuid
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO, Self

from PIL import Image, ImageDraw, ImageOps
from pydantic import ValidationError, model_validator

from rodokmen.errors import RodokmenError
from rodokmen.model.base import FilePath, Frozen
from rodokmen.model.values import Region
from rodokmen.system import SYSTEM

MAX_PIXELS = 300_000_000
"""Archive scans reach about 100 Mpx; anything far above that is a broken or hostile file."""
Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's default warns already at 89 Mpx

OVERVIEW_PIXELS = 1_150_000
_ORIENTATION = 0x0112


class Box(Frozen):
    """An area of a picture as fractions of its width and height."""

    x0: float
    y0: float
    x1: float
    y1: float

    @model_validator(mode="after")
    def _ok(self) -> Self:
        if not (0 <= self.x0 < self.x1 <= 1 and 0 <= self.y0 < self.y1 <= 1):
            raise ValueError("oblast musí být zlomky 0..1 (x0 < x1, y0 < y1)")
        return self

    @classmethod
    def parse(cls, text: str) -> Self:
        try:
            x0, y0, x1, y1 = (float(part) for part in text.split(","))
            return cls(x0=x0, y0=y0, x1=x1, y1=y1)
        except (ValueError, ValidationError) as exc:
            raise _bad_box(text) from exc

    def region(self, width: int, height: int) -> Region:
        """Pixels of a width x height picture, rounded as cache.odvod does and clipped to the picture."""
        x, y = round(self.x0 * width), round(self.y0 * height)
        w = min(round((self.x1 - self.x0) * width), width - x)
        h = min(round((self.y1 - self.y0) * height), height - y)
        if w < 1 or h < 1:
            raise RodokmenError(
                "usage",
                f"Oblast {self.x0:g},{self.y0:g},{self.x1:g},{self.y1:g} je na snímku {width}×{height} px "
                "menší než 1 pixel.",
                "Zvětši oblast (rozdíl x1 − x0 a y1 − y0).",
            )
        return Region(x=x, y=y, width=w, height=h)


class ImageInfo(Frozen):
    path: FilePath
    width: int
    height: int
    region: Region | None = None  # pixels of the source the result shows, counted after its EXIF rotation


class Picture:
    """A decoded source: L or RGB pixels plus what of its metadata the result has to keep."""

    def __init__(self, image: Image.Image, *, icc: bytes | None, orientation: int, plain_jpeg: bool) -> None:
        self.image = image
        self.icc = icc
        self.orientation = orientation  # still to be applied by a viewer; 1 = none
        self.plain_jpeg = plain_jpeg  # the source file itself is already a valid result


def load(src: Path, *, upright: bool = False) -> Picture:
    """Decode the whole picture (a truncated file fails here); `upright` applies the EXIF orientation."""
    if not src.is_file():
        raise RodokmenError("image_missing", f"Soubor {src} neexistuje.", "Zkontroluj cestu ke snímku.")
    try:
        # our own size check answers for Pillow's warning, which would only be noise on stderr
        with (
            warnings.catch_warnings(action="ignore", category=Image.DecompressionBombWarning),
            Image.open(src) as opened,
        ):
            if opened.width * opened.height > MAX_PIXELS:
                raise _too_large(src)
            opened.load()
            plain_jpeg = opened.format == "JPEG" and opened.mode in ("L", "RGB")
            orientation = int(opened.getexif().get(_ORIENTATION, 1))
            icc: bytes | None = opened.info.get("icc_profile")
            turned = ImageOps.exif_transpose(opened) if upright else opened
            image = _to_grey_or_rgb(turned)
            if opened.mode != image.mode and not (image.mode == "RGB" and opened.mode in ("RGBA", "P")):
                icc = None  # the profile belongs to another colour space
    except Image.DecompressionBombError as exc:
        raise _too_large(src) from exc
    except (OSError, ValueError, SyntaxError) as exc:  # Pillow reports broken files and EXIF with these
        raise RodokmenError(
            "image_invalid", f"Soubor {src} není čitelný obrázek ({exc}).", "Stáhni nebo ulož snímek znovu."
        ) from exc
    image.info.clear()  # Pillow would otherwise copy the JPEG comment into the result
    return Picture(image, icc=icc, orientation=1 if upright else orientation, plain_jpeg=plain_jpeg)


def save(
    image: Image.Image,
    out: Path,
    *,
    quality: int,
    icc: bytes | None = None,
    orientation: int = 1,
    subsampling: int = -1,
) -> None:
    """`subsampling` as in Pillow: -1 = the encoder's default, 0 = full colour resolution."""
    exif = Image.Exif()
    if orientation != 1:
        exif[_ORIENTATION] = orientation

    def write(file: BinaryIO) -> None:
        tag = exif.tobytes() if orientation != 1 else b""
        image.save(file, "JPEG", quality=quality, icc_profile=icc, exif=tag, subsampling=subsampling)

    _replace(out, write)


def crop(
    src: Path, out: Path, box: Box | None, *, max_side: int | None = None, contrast: bool = False, quality: int = 90
) -> ImageInfo:
    picture = load(src, upright=True)
    image, icc, region = picture.image, picture.icc, None
    if box is not None:
        region = box.region(image.width, image.height)
        image = image.crop(_corners(region))
    if contrast:  # faded entries: the lightest 35 % (paper) to white, the darkest 2 % to black
        if image.mode != "L":
            image, icc = image.convert("L"), None
        image = ImageOps.autocontrast(image, cutoff=(2, 35))
    if max_side is not None:
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)  # never enlarges
    save(image, out, quality=quality, icc=icc, subsampling=0)  # thin red entries and stamps stay sharp
    return ImageInfo(path=out, width=image.width, height=image.height, region=region)


def downscale(src: Path, out: Path, factor: int) -> ImageInfo:
    if factor < 1:
        raise RodokmenError("usage", f"Zmenšení {factor} nedává smysl.", "Zadej celé číslo 1, 2, 4 …")
    picture = load(src)
    image = picture.image
    if factor == 1 and picture.plain_jpeg:
        data = src.read_bytes()
        _replace(out, lambda file: file.write(data))
    else:
        if factor > 1:
            image = shrunk(image, (max(1, round(image.width / factor)), max(1, round(image.height / factor))))
        save(image, out, quality=90, icc=picture.icc, orientation=picture.orientation)
    return ImageInfo(path=out, width=image.width, height=image.height)


def overview(src: Path, out: Path) -> ImageInfo:
    picture = load(src, upright=True)
    image = picture.image
    if image.width * image.height > OVERVIEW_PIXELS:
        scale = math.sqrt(OVERVIEW_PIXELS / (image.width * image.height))
        image = shrunk(image, (max(1, int(image.width * scale)), max(1, int(image.height * scale))))
    save(image, out, quality=90, icc=picture.icc)
    return ImageInfo(path=out, width=image.width, height=image.height)


def halves(
    src: Path,
    out_dir: Path,
    *,
    side: int = 1900,
    overlap: float = 0.02,
    vertical: bool = False,
    name: str | None = None,
) -> tuple[ImageInfo, ImageInfo]:
    """Left and right half (`vertical`: top and bottom) overlapping `overlap` past the middle, at most `side` wide."""
    picture = load(src, upright=True)
    end, start = 0.5 + overlap, 0.5 - overlap
    if vertical:
        boxes = (Box(x0=0, y0=0, x1=1, y1=end), Box(x0=0, y0=start, x1=1, y1=1))
    else:
        boxes = (Box(x0=0, y0=0, x1=end, y1=1), Box(x0=start, y0=0, x1=1, y1=1))

    def half(box: Box, number: int) -> ImageInfo:
        region = box.region(picture.image.width, picture.image.height)
        image = picture.image.crop(_corners(region))
        image = shrunk(image, (side, image.height))
        out = out_dir / f"{name or src.stem}_{number}.jpg"
        save(image, out, quality=92, icc=picture.icc, subsampling=0)
        return ImageInfo(path=out, width=image.width, height=image.height, region=region)

    return half(boxes[0], 0), half(boxes[1], 1)


def draw_frame(src: Path, out: Path, box: Box) -> ImageInfo:
    """A control picture with a red frame around `box`; the source stays as it is."""
    picture = load(src, upright=True)
    image = picture.image.convert("RGB")
    width, height = image.size
    region = box.region(width, height)
    line = max(3, width // 400)
    half = line // 2  # Pillow draws inwards; centre the line on the box edge
    corners = (
        round(box.x0 * width) - half,
        round(box.y0 * height) - half,
        round(box.x1 * width) + half,
        round(box.y1 * height) + half,
    )
    ImageDraw.Draw(image).rectangle(corners, outline="#d7302a", width=line)
    icc = picture.icc if picture.image.mode == "RGB" else None
    save(image, out, quality=92, icc=icc, subsampling=0)
    return ImageInfo(path=out, width=width, height=height, region=region)


def shrunk(image: Image.Image, limit: tuple[int, int]) -> Image.Image:
    """A copy fitting into `limit` with the aspect ratio kept; a smaller picture is never enlarged."""
    result = image.copy()
    result.thumbnail(limit, Image.Resampling.LANCZOS)
    return result


def _corners(region: Region) -> tuple[int, int, int, int]:
    return region.x, region.y, region.x + region.width, region.y + region.height


def _to_grey_or_rgb(image: Image.Image) -> Image.Image:
    """Always a new image: the source file is closed afterwards."""
    if image.mode.startswith("I"):  # 16-bit grey: a plain convert would clip everything above 255 to white
        high_bytes = image.convert("I").convert("I;16").tobytes()[1::2]  # little endian
        return Image.frombytes("L", image.size, high_bytes)
    if image.mode == "1":
        return image.convert("L")
    if image.has_transparency_data:  # see-through parts become white paper, not black
        paper = Image.new("RGBA", image.size, "white")
        paper.alpha_composite(image.convert("RGBA"))
        return paper.convert("RGB")
    return image.convert("L" if image.mode == "L" else "RGB")


def _replace(out: Path, write: Callable[[BinaryIO], object]) -> None:
    """Write beside the target and rename, so that a failure leaves the old file (maybe the source) untouched."""
    tmp = out.with_name(f".{out.name}.{uuid.uuid4().hex}.tmp")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            with tmp.open("xb") as file:
                write(file)
            SYSTEM.replace(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:  # ValueError: e.g. a picture too big for JPEG
        raise RodokmenError(
            "image_write", f"Obrázek {out} se nepodařilo uložit ({exc}).", "Zkontroluj cílovou složku a místo na disku."
        ) from exc


def _bad_box(text: str) -> RodokmenError:
    return RodokmenError(
        "usage",
        f"Oblast {text} musí být zlomky 0..1 (x0 < x1, y0 < y1), ne pixely.",
        "Např. 0.1,0.25,0.9,0.6 = od 10 % do 90 % šířky a od 25 % do 60 % výšky.",
    )


def _too_large(src: Path) -> RodokmenError:
    return RodokmenError(
        "image_too_large",
        f"Obrázek {src} má víc než {MAX_PIXELS // 1_000_000} Mpx.",
        "Takový snímek archivy nedávají – zkontroluj soubor, případně ho zmenši jiným programem.",
    )
