import io
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.images import ops
from rodokmen.images.ops import Box, crop, downscale, draw_frame, halves, overview
from rodokmen.model.values import Region
from tests.images.colour import assert_sharp_red, red_stripes

type Colour = int | tuple[int, ...]

ORIENTATION = 0x0112
ROTATE_90_CW = 6


def picture(path: Path, size: tuple[int, int], mode: str = "RGB", colour: Colour = 128, **save: Any) -> Path:
    Image.new(mode, size, colour).save(path, **save)
    return path


def rotated(path: Path, size: tuple[int, int]) -> Path:
    """A JPEG stored as `size` whose EXIF says it has to be turned a quarter before it is looked at."""
    exif = Image.Exif()
    exif[ORIENTATION] = ROTATE_90_CW
    return picture(path, size, exif=exif.tobytes())


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


def test_crop_box_pixels(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.jpg", (1000, 800))

    info = crop(src, tmp_path / "new" / "out.jpg", Box.parse("0.1,0.25,0.5,0.75"))

    assert (info.width, info.height, info.region) == (400, 400, Region(x=100, y=200, width=400, height=400))
    assert size_of(info.path) == (400, 400)


def test_crop_takes_the_right_pixels(tmp_path: Path) -> None:
    im = Image.new("L", (100, 100), 255)
    ImageDraw.Draw(im).rectangle((50, 0, 99, 99), fill=0)
    im.save(tmp_path / "a.png")

    crop(tmp_path / "a.png", tmp_path / "out.jpg", Box(x0=0.5, y0=0, x1=1, y1=1))

    with Image.open(tmp_path / "out.jpg") as out:
        assert out.format == "JPEG"
        assert out.getextrema() == (0, 0)


def test_crop_without_box_and_max_side_never_upscales(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.jpg", (400, 200))

    assert crop(src, tmp_path / "small.jpg", None, max_side=100).width == 100
    big = crop(src, tmp_path / "big.jpg", None, max_side=1800)
    assert (big.width, big.height, big.region) == (400, 200, None)


@pytest.mark.parametrize("text", ["100,200,300,400", "0.5,0,0.5,1", "0,0,1.1,1", "0,0,1", "a,b,c,d", "nan,0,1,1"])
def test_box_parse_rejects(text: str) -> None:
    with pytest.raises(RodokmenError) as err:
        Box.parse(text)
    assert err.value.code == "usage"
    assert "zlomky 0..1" in err.value.message
    assert err.value.hint and "0.1,0.25,0.9,0.6" in err.value.hint


def test_box_constructor_validates() -> None:
    with pytest.raises(ValidationError):
        Box(x0=0.6, y0=0, x1=0.4, y1=1)


def test_box_region_stays_inside_and_is_never_empty() -> None:
    assert Box(x0=0.5, y0=0.5, x1=1, y1=1).region(3, 3) == Region(x=2, y=2, width=1, height=1)
    with pytest.raises(RodokmenError):
        Box(x0=0, y0=0, x1=0.001, y1=1).region(100, 100)


def test_contrast_stretch(tmp_path: Path) -> None:
    width = 1000
    row = bytes(60 + x * 130 // (width - 1) for x in range(width))
    Image.frombytes("L", (width, 64), row * 64).convert("RGB").save(tmp_path / "a.png")

    crop(tmp_path / "a.png", tmp_path / "out.jpg", None, contrast=True, quality=100)

    with Image.open(tmp_path / "out.jpg") as out:
        assert out.mode == "L"
        values = out.crop((0, 32, width, 33)).tobytes()
    assert sum(v <= 2 for v in values) >= 0.02 * width
    assert 0.35 * width <= sum(v >= 253 for v in values) <= 0.38 * width
    assert values[500] == pytest.approx(255 * (0.5 - 0.02) / (0.65 - 0.02), abs=6)


def test_crop_turns_by_exif_orientation_like_vyrez(tmp_path: Path) -> None:
    info = crop(rotated(tmp_path / "a.jpg", (400, 200)), tmp_path / "out.jpg", Box(x0=0, y0=0, x1=1, y1=0.5))

    assert info.region == Region(x=0, y=0, width=200, height=200)
    with Image.open(info.path) as out:
        assert out.size == (200, 200)
        assert ORIENTATION not in out.getexif()


def test_metadata_is_stripped_and_icc_kept(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[0x010F] = "camera maker"
    icc = b"not a real profile, only carried along"
    src = picture(tmp_path / "a.jpg", (10, 10), exif=exif.tobytes(), comment=b"secret", icc_profile=icc)

    crop(src, tmp_path / "out.jpg", None)
    crop(src, tmp_path / "grey.jpg", None, contrast=True)

    with Image.open(tmp_path / "out.jpg") as out:
        assert out.info.get("icc_profile") == icc
        assert "exif" not in out.info and "comment" not in out.info
    with Image.open(tmp_path / "grey.jpg") as grey:
        assert "icc_profile" not in grey.info  # an RGB profile does not describe a grey picture


@pytest.mark.parametrize(
    ("mode", "colour", "name", "expected_mode", "expected"),
    [
        ("L", 90, "a.png", "L", 90),
        ("1", 1, "a.png", "L", 255),
        ("P", 0, "a.png", "RGB", (0, 0, 0)),
        ("RGBA", (0, 0, 0, 0), "a.png", "RGB", (255, 255, 255)),
        ("LA", (0, 0), "a.png", "RGB", (255, 255, 255)),
        ("CMYK", (0, 0, 0, 0), "a.tif", "RGB", (255, 255, 255)),
        ("I;16", 128 * 256, "a.png", "L", 128),
        ("I", 128 * 256, "a.tif", "L", 128),
    ],
)
def test_odd_modes_become_grey_or_rgb_jpeg(
    tmp_path: Path, mode: str, colour: Colour, name: str, expected_mode: str, expected: Colour
) -> None:
    crop(picture(tmp_path / name, (16, 16), mode, colour), tmp_path / "out.jpg", None)

    with Image.open(tmp_path / "out.jpg") as out:
        assert (out.format, out.mode) == ("JPEG", expected_mode)
        assert out.getpixel((8, 8)) == expected


@pytest.mark.parametrize("make", [crop, downscale, overview, draw_frame])
def test_missing_and_broken_files(tmp_path: Path, make: Callable[..., object]) -> None:
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"<html>not a picture</html>")
    buffer = io.BytesIO()
    Image.effect_noise((200, 200), 50).save(buffer, "JPEG")
    truncated = tmp_path / "truncated.jpg"
    truncated.write_bytes(buffer.getvalue()[: len(buffer.getvalue()) // 2])
    whole = Box(x0=0, y0=0, x1=1, y1=1)
    extra: dict[object, tuple[object, ...]] = {crop: (None,), downscale: (1,), draw_frame: (whole,)}

    cases = {tmp_path / "none.jpg": "image_missing", broken: "image_invalid", truncated: "image_invalid"}
    for src, code in cases.items():
        with pytest.raises(RodokmenError) as err:
            make(src, tmp_path / "out.jpg", *extra.get(make, ()))
        assert err.value.code == code
        assert err.value.hint
    assert not (tmp_path / "out.jpg").exists()


def test_large_scan_passes_without_bomb_warning(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.png", (10_000, 9_500), "L", compress_level=1)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert downscale(src, tmp_path / "out.jpg", 8).width == 1250


@pytest.mark.parametrize("limit", [30, 60])
def test_absurdly_large_image_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    src = picture(tmp_path / "a.png", (10, 10), "L")
    monkeypatch.setattr(ops, "MAX_PIXELS", limit)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", limit)  # 60: warning zone, 30: Pillow itself raises

    with warnings.catch_warnings(record=True) as noise, pytest.raises(RodokmenError) as err:
        warnings.simplefilter("always")
        crop(src, tmp_path / "out.jpg", None)
    assert err.value.code == "image_too_large"
    assert noise == []


def test_src_as_out_survives_a_failed_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = picture(tmp_path / "a.jpg", (20, 20))
    before = src.read_bytes()

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(Image.Image, "save", fail)
        with pytest.raises(RodokmenError) as err:
            crop(src, src, Box(x0=0, y0=0, x1=0.5, y1=1))

    assert err.value.code == "image_write"
    assert src.read_bytes() == before
    assert list(tmp_path.iterdir()) == [src]
    assert crop(src, src, Box(x0=0, y0=0, x1=0.5, y1=1)).width == 10
    assert size_of(src) == (10, 20)


def test_unwritable_target(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.jpg", (20, 20))

    with pytest.raises(RodokmenError) as err:
        crop(src, src / "out.jpg", None)
    assert err.value.code == "image_write"


def test_downscale(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.jpg", (1001, 600))

    half = downscale(src, tmp_path / "half.jpg", 2)

    assert (half.width, half.height, half.region) == (500, 300, None)
    assert size_of(half.path) == (500, 300)


def test_downscale_by_one_copies_the_bytes(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.jpg", (30, 20), comment=b"kept")

    info = downscale(src, tmp_path / "copy.jpg", 1)

    assert info.path.read_bytes() == src.read_bytes()
    assert (info.width, info.height) == (30, 20)


def test_downscale_by_one_reencodes_what_is_not_a_plain_jpeg(tmp_path: Path) -> None:
    downscale(picture(tmp_path / "a.png", (30, 20)), tmp_path / "out.jpg", 1)

    with Image.open(tmp_path / "out.jpg") as out:
        assert out.format == "JPEG"


def test_downscale_does_not_turn_but_keeps_the_orientation_tag(tmp_path: Path) -> None:
    info = downscale(rotated(tmp_path / "a.jpg", (400, 200)), tmp_path / "out.jpg", 2)

    with Image.open(info.path) as out:
        assert out.size == (200, 100)
        assert out.getexif()[ORIENTATION] == ROTATE_90_CW


def test_downscale_rejects_factor_below_one(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError):
        downscale(picture(tmp_path / "a.jpg", (10, 10)), tmp_path / "out.jpg", 0)


def test_overview_pixel_budget(tmp_path: Path) -> None:
    info = overview(picture(tmp_path / "a.jpg", (4000, 3000)), tmp_path / "out.jpg")

    assert 1_140_000 < info.width * info.height <= 1_150_000
    assert info.width / info.height == pytest.approx(4 / 3, rel=0.002)
    assert size_of(info.path) == (info.width, info.height)


def test_overview_keeps_a_small_image_and_shows_it_upright(tmp_path: Path) -> None:
    info = overview(rotated(tmp_path / "a.jpg", (400, 200)), tmp_path / "out.jpg")

    assert (info.width, info.height) == (200, 400)


def test_halves_overlap(tmp_path: Path) -> None:
    src = picture(tmp_path / "page.jpg", (4000, 1000))

    left, right = halves(src, tmp_path / "parts")

    assert left.region == Region(x=0, y=0, width=2080, height=1000)
    assert right.region == Region(x=1920, y=0, width=2080, height=1000)
    assert [left.path.name, right.path.name] == ["page_0.jpg", "page_1.jpg"]
    assert (left.width, left.height) == size_of(left.path) == (1900, 913)


def test_halves_vertical_and_no_upscale(tmp_path: Path) -> None:
    top, bottom = halves(picture(tmp_path / "a.jpg", (500, 1000)), tmp_path, vertical=True)

    assert top.region == Region(x=0, y=0, width=500, height=520)
    assert bottom.region == Region(x=0, y=480, width=500, height=520)
    assert (top.width, top.height) == (500, 520)


def test_halves_of_a_rotated_picture_are_upright(tmp_path: Path) -> None:
    left, right = halves(rotated(tmp_path / "a.jpg", (400, 200)), tmp_path / "parts")

    # stored 400 x 200, looked at as 200 x 400: left and right of what one sees
    assert left.region == Region(x=0, y=0, width=104, height=400)
    assert right.region == Region(x=96, y=0, width=104, height=400)
    with Image.open(left.path) as out:
        assert out.size == (104, 400)
        assert ORIENTATION not in out.getexif()


def test_draw_frame_on_a_rotated_picture_uses_what_one_sees(tmp_path: Path) -> None:
    src = rotated(tmp_path / "a.jpg", (400, 200))

    info = draw_frame(src, tmp_path / "out.jpg", Box(x0=0, y0=0.5, x1=1, y1=1))

    assert (info.width, info.height, info.region) == (200, 400, Region(x=0, y=200, width=200, height=200))
    with Image.open(info.path) as out:
        assert ORIENTATION not in out.getexif()
        line = out.getpixel((100, 200))
        assert isinstance(line, tuple) and line[0] > 180 and line[1] < 90


def test_crop_keeps_colour_resolution(tmp_path: Path) -> None:
    im = Image.new("RGB", (64, 64), "white")
    for x in range(1, 64, 2):
        ImageDraw.Draw(im).line((x, 0, x, 63), fill=(255, 0, 0))
    im.save(tmp_path / "a.png")

    crop(tmp_path / "a.png", tmp_path / "out.jpg", None)

    with Image.open(tmp_path / "out.jpg") as out:
        red, white = out.getpixel((31, 32)), out.getpixel((32, 32))
    assert isinstance(red, tuple) and isinstance(white, tuple)
    assert red[0] > 230 and red[1] < 30 and white[1] > 240  # 4:2:0 would smear both into pink


def test_box_below_one_pixel_has_its_own_message() -> None:
    with pytest.raises(RodokmenError) as err:
        Box(x0=0, y0=0, x1=0.001, y1=1).region(100, 80)
    assert err.value.message == "Oblast 0,0,0.001,1 je na snímku 100×80 px menší než 1 pixel."
    assert err.value.hint and "Zvětši" in err.value.hint


def test_draw_frame(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.png", (800, 400), "L", 255)

    info = draw_frame(src, tmp_path / "out.jpg", Box(x0=0.25, y0=0.25, x1=0.75, y1=0.75))

    assert (info.width, info.height, info.region) == (800, 400, Region(x=200, y=100, width=400, height=200))
    with Image.open(info.path) as out:
        line = out.getpixel((200, 200))
        assert isinstance(line, tuple) and line[0] > 180 and line[1] < 90
        for untouched in [(400, 200), (100, 200)]:
            assert out.getpixel(untouched) == (255, 255, 255)


@pytest.mark.parametrize("make", ["halves", "frame"])
def test_reading_aids_keep_colour_resolution(tmp_path: Path, make: str) -> None:
    src = red_stripes(tmp_path / "a.png")

    if make == "halves":
        out = halves(src, tmp_path / "parts")[0].path
    else:
        out = draw_frame(src, tmp_path / "out.jpg", Box(x0=0, y0=0, x1=1, y1=1)).path

    with Image.open(out) as result:
        assert_sharp_red(result.getpixel((31, 32)), result.getpixel((32, 32)))


def test_halves_take_a_name(tmp_path: Path) -> None:
    left, right = halves(picture(tmp_path / "a.jpg", (100, 100)), tmp_path, name="x_v", vertical=True)

    assert [left.path.name, right.path.name] == ["x_v_0.jpg", "x_v_1.jpg"]
