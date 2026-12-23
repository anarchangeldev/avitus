"""1 px red lines on white: JPEG's default 4:2:0 subsampling smears them into pink."""

from pathlib import Path

from PIL import Image, ImageDraw


def red_stripes(path: Path) -> Path:
    image = Image.new("RGB", (128, 64), "white")
    for x in range(1, 128, 2):
        ImageDraw.Draw(image).line((x, 0, x, 63), fill=(255, 0, 0))
    image.save(path)
    return path


Pixel = float | tuple[int, ...] | None  # what Image.getpixel returns


def assert_sharp_red(red: Pixel, white: Pixel) -> None:
    assert isinstance(red, tuple) and isinstance(white, tuple)
    assert red[0] > 230 and red[1] < 30 and white[1] > 240
