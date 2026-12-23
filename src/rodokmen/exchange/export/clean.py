"""A picture of the export without its metadata: EXIF with the place where it was taken, a thumbnail of the picture
before it was cropped, XMP, IPTC, comments, further frames.

As on the website (`site.media`), a picture is made anew from its pixels, so nothing else of the original can follow
them. Unlike there it keeps its format, its size and its colour profile and loses as little quality as the format
allows. A PDF is taken as it is, and only when the website would take it too.
"""

from io import BytesIO
from typing import Final

from PIL import Image, ImageOps, JpegImagePlugin, UnidentifiedImageError

from rodokmen.images import ops
from rodokmen.site.media import pdf_problem

_FORMATS: Final = ("JPEG", "PNG", "WEBP", "TIFF", "GIF")  # no other decoder sees a file, e.g. EPS runs Ghostscript
_PDF: Final = b"%PDF-"


class UncleanError(Exception):
    """Why a file cannot go out: the message is for the user."""


def cleaned(data: bytes) -> bytes:
    """The content of the file without metadata, turned as its EXIF orientation says. Raises `UncleanError`."""
    if data.startswith(_PDF):
        if problem := pdf_problem(data):
            raise UncleanError(problem)
        return data
    try:
        with Image.open(BytesIO(data), formats=_FORMATS) as opened:
            return _anew(opened)
    except UnidentifiedImageError as error:
        raise UncleanError("tenhle formát neumím, umím JPEG, PNG, TIFF, GIF, WebP a PDF.") from error
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise UncleanError("obrázek je poškozený nebo moc velký.") from error


def _anew(opened: Image.Image) -> bytes:
    kind = opened.format or ""
    # MPO is a JPEG with other pictures behind the photo (depth, brightness), which are not wanted
    if kind != "MPO" and getattr(opened, "n_frames", 1) > 1:
        raise UncleanError("má víc snímků nebo stran a zůstal by jen první.")
    if opened.width * opened.height > ops.MAX_PIXELS:
        raise UncleanError("obrázek je moc velký.")
    opened.load()
    icc: bytes | None = opened.info.get("icc_profile")
    image = ImageOps.exif_transpose(opened)
    transparency = image.info.get("transparency")
    image.info.clear()  # Pillow would otherwise hand the comment or the EXIF to the encoder
    if transparency is not None:
        image.info["transparency"] = transparency
    out = BytesIO()
    if isinstance(opened, JpegImagePlugin.JpegImageFile):
        _save_jpeg(opened, image, out, icc)
    elif kind == "WEBP":
        image.save(out, kind, lossless=True, exact=True, icc_profile=icc)
    elif kind == "TIFF":
        image.save(out, kind, compression="tiff_adobe_deflate", icc_profile=icc)
    else:
        image.save(out, kind, icc_profile=icc)
    return out.getvalue()


def _save_jpeg(source: JpegImagePlugin.JpegImageFile, image: Image.Image, out: BytesIO, icc: bytes | None) -> None:
    """With the tables and the colour subsampling of the original, so the second compression changes next to nothing."""
    sampling = JpegImagePlugin.get_sampling(source)
    options: dict[str, object] = {"qtables": source.quantization, "icc_profile": icc}
    if sampling != -1:  # -1 = grey or an unusual one, the encoder chooses
        options["subsampling"] = sampling
    image.save(out, "JPEG", **options)
