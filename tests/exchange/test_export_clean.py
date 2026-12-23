"""Pictures of the export go out without their metadata."""

from collections.abc import Callable
from io import BytesIO
from typing import cast

import pytest
from PIL import Image, ImageCms, ImageDraw, PngImagePlugin

from rodokmen.exchange.export.clean import UncleanError, cleaned

SIZE = (64, 32)
TRACE = b"TAJ-misto"


def drawing(mode: str = "RGB") -> Image.Image:
    """A dark left third, so that a turn shows."""
    image = Image.new(mode, SIZE, "white")
    ImageDraw.Draw(image).rectangle((0, 0, 20, SIZE[1]), fill="black")
    return image


def saved(image: Image.Image, kind: str, **options: object) -> bytes:
    out = BytesIO()
    image.save(out, kind, **options)
    return out.getvalue()


def exif(orientation: int = 1) -> Image.Exif:
    data = Image.Exif()
    data[0x0112] = orientation
    data[0x013B] = TRACE.decode()
    data.get_ifd(0x8825)[2] = (50.0, 5.0, 0.0)
    return data


def opened(data: bytes) -> Image.Image:
    image = Image.open(BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF", "WEBP"])
def test_nothing_but_the_picture_goes_out(kind: str) -> None:
    data = saved(drawing(), kind, exif=exif())
    out = opened(cleaned(data))
    assert (out.format, out.size) == (kind, SIZE)
    assert TRACE not in cleaned(data)
    assert not out.getexif().get_ifd(0x8825) and 0x013B not in out.getexif()


def test_comment_xmp_and_thumbnail_of_a_jpeg() -> None:
    plain = saved(drawing(), "JPEG", comment=TRACE, xmp=b"<x>" + TRACE + b"</x>")
    # a thumbnail sits in the EXIF segment as a JPEG of its own, a second picture after the end of the file
    data = plain + saved(drawing(), "JPEG", comment=TRACE)
    out = cleaned(data)
    assert TRACE not in out and out.count(b"\xff\xd8\xff") == 1


def test_text_chunks_of_a_png() -> None:
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", TRACE.decode())
    assert TRACE not in cleaned(saved(drawing(), "PNG", pnginfo=info))


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF"])
def test_turned_as_the_exif_says(kind: str) -> None:
    out = opened(cleaned(saved(drawing(), kind, exif=exif(orientation=6))))
    assert out.size == (SIZE[1], SIZE[0])
    grey = out.convert("L")
    assert cast("int", grey.getpixel((16, 4))) < 30 and cast("int", grey.getpixel((16, 60))) > 220


def test_jpeg_keeps_its_quality_and_colour_profile() -> None:
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    data = saved(drawing(), "JPEG", quality=97, subsampling=0, icc_profile=profile)
    before, after = opened(data), opened(cleaned(data))
    assert getattr(after, "quantization") == getattr(before, "quantization")  # noqa: B009
    assert after.info["icc_profile"] == profile


def test_png_keeps_every_pixel_and_transparency() -> None:
    image = drawing("RGBA")
    image.putpixel((40, 10), (1, 2, 3, 0))
    assert opened(cleaned(saved(image, "PNG"))).tobytes() == image.tobytes()


def animated() -> bytes:
    return saved(drawing(), "GIF", save_all=True, append_images=[Image.new("RGB", SIZE, "red")])


@pytest.mark.parametrize(
    "content",
    [
        lambda: b"\0\0\0\x18ftypheic" + bytes(32),
        lambda: b"\xff\xd8\xff\xd9",
        lambda: saved(drawing(), "BMP"),
        animated,
        lambda: b"%PDF-1.4\n/Author (" + TRACE + b")",
    ],
    ids=["heic", "broken", "bmp", "frames", "pdf-with-author"],
)
def test_what_cannot_be_cleaned_is_refused(content: Callable[[], bytes]) -> None:
    with pytest.raises(UncleanError):
        cleaned(content())


def test_pdf_without_metadata_goes_as_it_is() -> None:
    data = b"%PDF-1.4\n1 0 obj << >> endobj\n%%EOF"
    assert cleaned(data) == data
