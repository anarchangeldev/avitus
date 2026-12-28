"""Pictures and documents as the website gets them (plan 6, task 10).

Only a file with `publish` goes out. A picture is converted anew from its pixels, so nothing else of the original
(EXIF with the location, XMP, IPTC, comments, further frames) can follow it; its colours are turned into sRGB, so no
colour profile is needed either. A PDF goes as it is, and therefore only when no author, title, subject or
keywords can be found in it.

A name says what is in the file, because browsers keep it for good: a picture is named by the content of the original
and by how it is converted, a PDF by its content. One that is there is not made again.
"""

import contextlib
import hashlib
import re
import struct
import subprocess
import tempfile
import uuid
import warnings
import zlib
from collections.abc import Generator, Iterator, Sequence
from io import BytesIO
from pathlib import Path
from typing import Final

from PIL import Image, ImageCms

from rodokmen.errors import RodokmenError
from rodokmen.images import ops
from rodokmen.labels import label
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind, MediaSide, Restriction
from rodokmen.project import Project
from rodokmen.rules.privacy import is_withheld
from rodokmen.site.model import MediaView, SiteProblem
from rodokmen.system import SYSTEM
from rodokmen.write.media_file import media_facts

_SIDE: Final = 2400
_THUMB: Final = 900
_QUALITY: Final = 80
_CONVERSION: Final = 2  # raise it when `_convert` starts to give other pixels for the same numbers
_SIPS: Final = Path("/usr/bin/sips")  # of macOS; Pillow has no HEIC decoder
_HEIF: Final = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"})
_FORMATS: Final = ("JPEG", "PNG", "WEBP", "TIFF", "GIF")  # no other decoder sees a file, e.g. EPS runs Ghostscript
_PDF: Final = b"%PDF-"
_HINTS: Final = {
    "media_restricted": "soubor s omezením na web nepatří; má-li tam být, zruš mu restriction",
    "media_missing": "vrať soubor na místo, nebo mu vypni publish",
    "media_private": "ulož soubor mezi dokumenty/ nebo vyzkum/, nebo mu vypni publish",
    "media_mismatch": "oprav sha256 a size v záznamu, je-li nový obsah správně",
    "media_unsupported": "převeď soubor na JPEG, PNG nebo PDF, nebo mu vypni publish",
    "media_heic": "převeď ho na JPEG (v Náhledu Soubor → Exportovat), uprav v záznamu path, sha256 a size, nebo mu "
    "vypni publish",
    "media_metadata": "odstraň z PDF autora, název, předmět, klíčová slova a metadata vložených obrázků "
    "(nebo ho znovu vytvoř z obrázků bez nich), nebo mu vypni publish",
}


class MediaProblems(Exception):
    """Files that stop the release, all of them at once."""

    def __init__(self, problems: tuple[SiteProblem, ...]) -> None:
        super().__init__("; ".join(f"{p.entity}: {p.message}" for p in problems))
        self.problems = problems


class _Unfit(Exception):
    def __init__(self, rule: str, message: str) -> None:
        super().__init__(message)
        self.rule = rule


def prepare_media(
    project: Project, files: Sequence[MediaFile], out: Path, *, confidential: str | None = None
) -> tuple[MediaView, ...]:
    """Make the files with `publish` in `out` and describe them, in the order given and each once.

    `confidential` is the address of the confidential part, which alone may have files with that restriction.

    Raises `MediaProblems` when any of them cannot go out."""
    views: dict[str, MediaView] = {}
    problems: list[SiteProblem] = []
    previous: str | None = None  # the file before in `files`, the front of a back
    for file in files:
        front, previous = previous, file.id
        if not file.publish or file.id in views:
            continue
        side = None if file.side is MediaSide.BACK and front not in views else file.side
        try:
            views[file.id] = _prepare(project.root, file, out, side, confidential)
        except _Unfit as err:
            problem = SiteProblem(rule=err.rule, entity=file.id, field="path", message=str(err), hint=_HINTS[err.rule])
            problems.append(problem)
    if problems:
        raise MediaProblems(tuple(problems))
    return tuple(views.values())


def _prepare(
    root: Path, file: MediaFile, out: Path, side: MediaSide | None, confidential: str | None = None
) -> MediaView:
    allowed = confidential is not None and file.restriction is not Restriction.PRIVACY
    if file.restriction is not None and is_withheld(file) and not allowed:
        raise _Unfit("media_restricted", f"{file.path} má omezení ({label(file.restriction)}).")
    source = root / file.path
    try:
        facts = media_facts(root, Path(file.path))
    except RodokmenError as err:
        raise _Unfit("media_private" if source.is_file() else "media_missing", err.message) from err
    if facts.sha256 != file.sha256:
        raise _Unfit("media_mismatch", f"{file.path} má na disku jiný obsah, než říká záznam.")
    with source.open("rb") as f:
        is_pdf = f.read(len(_PDF)) == _PDF
    if is_pdf:
        name, thumb, (width, height) = _document(source, file, out), None, (0, 0)
    else:
        stem = picture_stem(file)
        name, thumb = f"{stem}.webp", f"{stem}-{_THUMB}.webp"
        if not ((out / name).is_file() and (out / thumb).is_file()):
            _convert(source, file, out / name, out / thumb)
        with Image.open(out / name, formats=("WEBP",)) as made:
            width, height = made.size
    address = "/media/" if confidential is None else confidential
    return MediaView(
        id=file.id,
        kind=file.kind,
        url=f"{address}{name}",
        thumb=None if thumb is None else f"{address}{thumb}",
        width=width,
        height=height,
        caption=file.caption or "",
        side=side,
    )


def picture_stem(file: MediaFile) -> str:
    """Of the shape of a SHA-256, as the server expects it."""
    return _stem(file.sha256, scan=file.kind is MediaKind.SCAN)


def picture_stems(file: MediaFile) -> tuple[str, str]:
    """All its pictures can be named, also those made before its kind was corrected."""
    return _stem(file.sha256, scan=True), _stem(file.sha256, scan=False)


def _stem(sha256: str, *, scan: bool) -> str:
    how = (sha256, scan, _SIDE, _THUMB, _QUALITY, _CONVERSION)
    return hashlib.sha256(":".join(map(str, how)).encode()).hexdigest()


@contextlib.contextmanager
def _openable(source: Path, file: MediaFile) -> Generator[Path]:
    """The file, or for HEIC a PNG of it that Pillow reads."""
    with source.open("rb") as f:
        head = f.read(12)
    if head[4:8] != b"ftyp" or head[8:] not in _HEIF:
        yield source
        return
    unfit = _Unfit("media_heic", f"{file.path} je fotka HEIC, tu umí otevřít jen macOS (sips), a tady se to nepovedlo.")
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "heic.png"
        args = [str(_SIPS), "-s", "format", "png", str(source), "--out", str(out)]
        try:
            subprocess.run(args, capture_output=True, check=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as err:
            raise unfit from err
        if not out.is_file():
            raise unfit
        yield out


def _convert(source: Path, file: MediaFile, full: Path, thumb: Path) -> None:
    try:
        with _openable(source, file) as readable:
            with Image.open(readable, formats=_FORMATS):
                pass
            picture = ops.load(readable, upright=True)  # the first frame only
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, RodokmenError) as err:
        raise _Unfit("media_unsupported", f"{file.path} není obrázek ani PDF, které web umí.") from err
    image = picture.image
    if picture.icc and image.mode == "RGB":
        image = _to_srgb(image, picture.icc)
    if file.kind is MediaKind.SCAN:
        image = image.convert("L")
    image = ops.shrunk(image, (_SIDE, _SIDE))
    _save(image, full)
    _save(ops.shrunk(image, (_THUMB, _THUMB)), thumb)


def _to_srgb(image: Image.Image, icc: bytes) -> Image.Image:
    try:
        source = ImageCms.ImageCmsProfile(BytesIO(icc))
        srgb = ImageCms.createProfile("sRGB")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        converted = ImageCms.profileToProfile(image, source, srgb, outputMode="RGB")  # pyright: ignore[reportUnknownArgumentType]
    except (ImageCms.PyCMSError, OSError):
        return image  # a broken profile: the pixels as they are
    return converted or image


def _save(image: Image.Image, out: Path) -> None:
    image.info.clear()  # nothing of the original may reach the encoder
    buffer = BytesIO()
    image.save(buffer, "WEBP", quality=_QUALITY)
    _write(out, buffer.getvalue())


def _write(out: Path, data: bytes) -> None:
    """Whole or not at all: a file that is there counts as done."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        SYSTEM.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


def _document(source: Path, file: MediaFile, out: Path) -> str:
    data = source.read_bytes()
    if problem := pdf_problem(data):
        raise _Unfit("media_metadata", f"{file.path}: {problem}")
    name = f"{file.sha256}.pdf"
    if not (out / name).is_file():
        _write(out / name, data)
    return name


# --- what a PDF says about itself ------------------------------------------------------------------------------
# No PDF library: the file and every stream that inflates are searched as bytes: for an author and a title, and for
# a subject and keywords, where scanners put a caption. What could hide them and cannot be read this way (encryption,
# an object or metadata stream in another encoding) counts as a finding.

_STREAM: Final = re.compile(rb"(?<!end)stream\r?\n")
_ESCAPE: Final = re.compile(rb"#([0-9A-Fa-f]{2})")  # in a name: /Auth#6Fr is /Author
_INFO: Final = re.compile(
    rb"/(?:Author|Title|Subject|Keywords)(?![A-Za-z0-9])\s*(\((?:\\.|[^\\)])*\)|<(?!<)[^>]*>|\d+\s+\d+\s+R)"
)
_EMPTY: Final = frozenset({b"()", b"(\xfe\xff)", rb"(\376\377)", b"<>", b"<FEFF>", b"<feff>"})
_XMP_NAMES: Final = rb"dc:(?:title|creator|description|subject)|pdf:(?:Author|Title|Subject|Keywords)"
_XMP: Final = re.compile(rb"<(" + _XMP_NAMES + rb")(?![\w:])[^>]*?(?<!/)>(.*?)</\1>", re.S)
_XMP_ATTRIBUTE: Final = re.compile(rb"(?:" + _XMP_NAMES + rb")\s*=\s*([\"'])(?!\1)")
_TAG: Final = re.compile(rb"<[^>]*>")
_INFLATED_LIMIT: Final = 64 * 1024 * 1024
# the metadata a JPEG or JPEG 2000 picture inside the PDF carries with it
_EXIF: Final = re.compile(rb"(?:Exif\0\0|JpgTiffExif->JP2)(?=II\*\0|MM\0\*)")
_EXIF_LIMIT: Final = 256 * 1024
_GPS_IFD: Final = 0x8825
_GPS_PLACE: Final = frozenset({2, 4})  # latitude, longitude
_EXIF_IFD: Final = 0x8769
_AUTHOR_TAGS: Final = (0x013B, 0x9C9D)  # Artist, XPAuthor
_OWNER_TAG: Final = 0xA430  # CameraOwnerName
_XMP_PLACE: Final = re.compile(rb"exif:GPS(?:Latitude|Longitude)")
_IPTC: Final = re.compile(rb"8BIM\x04\x04\0\0(.{4})", re.S)  # the block of Photoshop with the texts of IPTC, its size
# title, keywords, author, city, place in it, headline, copyright, caption and who wrote it; not empty
_IPTC_TEXT: Final = re.compile(rb"\x1c\x02[\x05\x19\x50\x5a\x5c\x69\x74\x78\x7a](?!\0\0)")
_UNREAD: Final = "část PDF nejde přečíst, takže nejde zkontrolovat, co o sobě říká."


def pdf_problem(data: bytes) -> str | None:
    if b"/Encrypt" in data:
        return "PDF je zašifrované, nejde zkontrolovat, co o sobě říká."
    for chunk in _readable(data):
        if chunk is None:
            return _UNREAD
        if _names_somebody(chunk):
            return "PDF má v metadatech vyplněného autora, název, předmět nebo klíčová slova."
        if problem := _picture_tells(chunk):
            return problem
    return None


def _readable(data: bytes) -> Iterator[bytes | None]:
    """The file and its inflated streams; None for a stream that matters and cannot be read."""
    yield data
    for start in _STREAM.finditer(data):
        dictionary = _unescaped(data[data.rfind(b"obj", 0, start.start()) : start.start()])
        matters = b"/ObjStm" in dictionary or b"/Metadata" in dictionary
        picture = b"/DCTDecode" in dictionary or b"/JPXDecode" in dictionary  # its metadata are inside
        if b"/Filter" not in dictionary:
            continue  # its bytes are in the file as they are
        end = data.find(b"endstream", start.end())
        body = data[start.end() : len(data) if end < 0 else end]
        inflated = _inflate(body) if b"/FlateDecode" in dictionary else None
        other = re.search(rb"/(?:ASCII85|ASCIIHex|LZW|RunLength|Crypt)|/Predictor", dictionary)
        packed = b"/FlateDecode" in dictionary  # a picture without it stands in the file as it is
        if (matters and (inflated is None or other)) or (picture and (other or (packed and inflated is None))):
            yield None
        elif inflated is not None:
            yield inflated


def _inflate(body: bytes) -> bytes | None:
    engine = zlib.decompressobj()
    try:
        inflated = engine.decompress(body, _INFLATED_LIMIT)
    except zlib.error:
        return None
    return None if engine.unconsumed_tail else inflated


def _unescaped(chunk: bytes) -> bytes:
    return _ESCAPE.sub(lambda m: bytes([int(m[1], 16)]), chunk)


def _names_somebody(chunk: bytes) -> bool:
    chunk = _unescaped(chunk)
    if any(m[1] not in _EMPTY for m in _INFO.finditer(chunk)):
        return True
    xmp = chunk.replace(b"\0", b"")  # also XMP in UTF-16
    if any(_TAG.sub(b"", m[2]).strip() for m in _XMP.finditer(xmp)):
        return True
    return _XMP_ATTRIBUTE.search(xmp) is not None


def _picture_tells(chunk: bytes) -> str | None:
    """Where a picture was taken and by whom: it may be the home of somebody living."""
    where = "obrázek uvnitř PDF má v metadatech místo, kde vznikl."
    if _XMP_PLACE.search(chunk.replace(b"\0", b"")):
        return where
    for block in _IPTC.finditer(chunk):
        if _IPTC_TEXT.search(chunk, block.end(), block.end() + int.from_bytes(block[1])):
            return "obrázek uvnitř PDF má v metadatech popisek nebo jméno."
    for found in _EXIF.finditer(chunk):
        exif = Image.Exif()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", UserWarning)  # Pillow only warns about what it skips
                exif.load(b"Exif\0\0" + chunk[found.end() : found.end() + _EXIF_LIMIT])
                if _GPS_PLACE & set(exif.get_ifd(_GPS_IFD)):
                    return where
                authors = [exif.get(tag) for tag in _AUTHOR_TAGS] + [exif.get_ifd(_EXIF_IFD).get(_OWNER_TAG)]
        except (OSError, ValueError, SyntaxError, TypeError, KeyError, IndexError, struct.error, UserWarning):
            return _UNREAD
        if any(str(author).strip("\0 ") for author in authors if author is not None):
            return "obrázek uvnitř PDF má v metadatech jméno autora."
    return None
