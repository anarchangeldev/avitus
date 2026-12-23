from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from rodokmen.errors import RodokmenError
from rodokmen.images.bookmap import column_bounds, frame_labels, montage, part_bounds, strips
from rodokmen.images.ops import Box
from rodokmen.model.values import Region
from tests.images.colour import assert_sharp_red, red_stripes


def picture(path: Path, size: tuple[int, int], colour: int = 0) -> Path:
    Image.new("L", size, colour).save(path)
    return path


def test_column_bounds() -> None:
    assert column_bounds(3000, 3) == [(0, 1040), (960, 2040), (1960, 3000)]


@pytest.mark.parametrize("columns", [1, 13])
def test_column_bounds_count(columns: int) -> None:
    with pytest.raises(RodokmenError, match="počet pruhů 2–12"):
        column_bounds(3000, columns)


def test_part_bounds() -> None:
    assert part_bounds(1500) == [(0, 1500)]
    assert part_bounds(300) == [(0, 300)]
    parts = part_bounds(4000)
    assert parts == [(0, 1387), (1307, 2694), (2613, 4000)]
    assert all(b - a <= 1500 for a, b in parts)


def test_strips(tmp_path: Path) -> None:
    src = picture(tmp_path / "kniha_0012.jpg", (1000, 2000))

    out = strips(src, tmp_path / "strips", columns=2)

    assert [i.path.name for i in out] == [f"kniha_0012_s{c}_{p}.jpg" for c in (1, 2) for p in (1, 2)]
    assert out[0].region == Region(x=0, y=0, width=540, height=1040)
    assert out[3].region == Region(x=460, y=960, width=540, height=1040)
    with Image.open(out[0].path) as first:
        assert first.size == (out[0].width, out[0].height) == (540, 1088)  # 48 px label band on top
        band = first.crop((0, 0, 540, 48)).convert("RGB")
        assert band.getpixel((0, 0)) == (255, 255, 255)
        pixels = band.tobytes()
        assert any(r > 120 and g < 80 for r, g in zip(pixels[::3], pixels[1::3], strict=True))  # red lettering


def test_strips_of_a_short_page_have_no_part_suffix(tmp_path: Path) -> None:
    out = strips(picture(tmp_path / "p.jpg", (600, 500)), tmp_path, columns=3)

    assert [i.path.name for i in out] == ["p_s1.jpg", "p_s2.jpg", "p_s3.jpg"]


def rotated(path: Path, size: tuple[int, int]) -> Path:
    exif = Image.Exif()
    exif[0x0112] = 6  # turn a quarter clockwise before looking
    Image.new("L", size, 0).save(path, exif=exif.tobytes())
    return path


def test_strips_and_montage_of_a_rotated_picture_are_upright(tmp_path: Path) -> None:
    src = rotated(tmp_path / "p.jpg", (500, 600))

    out = strips(src, tmp_path / "s", columns=2)
    sheet = montage([src], tmp_path / "map.jpg", columns=1)

    assert out[-1].region == Region(x=260, y=0, width=340, height=500)
    assert (sheet.width, sheet.height) == (600 + 170 + 4, 500 + 4)


def test_strip_parts_are_labelled_from_the_top(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    labels: list[str] = []
    text = ImageDraw.ImageDraw.text

    def record(self: ImageDraw.ImageDraw, xy: tuple[float, float], label: str, **options: Any) -> None:
        labels.append(label)
        text(self, xy, label, **options)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)

    strips(picture(tmp_path / "sn7.jpg", (600, 2000)), tmp_path / "s", columns=2)

    assert labels[1] == "sn. 7 · sloupec 1/2 · shora 2/2"


def test_montage_below_each_other(tmp_path: Path) -> None:
    first = picture(tmp_path / "s1.jpg", (600, 100))
    second = picture(tmp_path / "s11.jpg", (400, 120))

    info = montage([first, second], tmp_path / "map.jpg", columns=1)

    assert (info.width, info.height) == (600 + 170 + 4, 104 + 124)
    with Image.open(info.path) as out:
        assert out.size == (info.width, info.height)
        assert out.getpixel((300, 50)) == (0, 0, 0)  # first tile right of its label
        assert out.getpixel((700, 180)) == (255, 255, 255)  # right of the narrower tile


def test_montage_side_by_side_shrinks_wide_tiles(tmp_path: Path) -> None:
    paths = [picture(tmp_path / f"s{n}.jpg", (3200, 200)) for n in (1, 2, 3)]

    info = montage(paths, tmp_path / "map.jpg", columns=2)

    assert (info.width, info.height) == (2 * 1604, 2 * (100 + 56 + 4))


def test_montage_limits(tmp_path: Path) -> None:
    src = picture(tmp_path / "a.jpg", (10, 10))

    for paths, columns in [([], 1), ([src], 0), ([src] * 3, 1)]:
        with pytest.raises(RodokmenError) as err:
            montage(paths, tmp_path / "map.jpg", columns=columns, max_rows=2)
        assert err.value.code == "usage"
    assert not (tmp_path / "map.jpg").exists()


def test_frame_labels_use_the_number_in_the_name() -> None:
    names = ["sn0012.jpg", "kniha_7.jpg", "aron-v1-33~0123456789ab.jpg", "aron-v1-34-vyrez-100-200-500-600.jpg"]
    names += ["pf-b-35-prehled.jpg", "nahled_page_36~1a2b3c.jpg"]

    assert frame_labels([Path(n) for n in names]) == [f"sn. {n}" for n in ("0012", "7", "33", "34", "35", "36")]


def test_frame_labels_fall_back_to_the_position_among_all() -> None:
    names = [
        "page.jpg",
        "2fd4e1c67a2d28fced849ee1bb76e7391b93eb12.jpg",  # image cache
        "0a1b2c3d4e5f60718293a4b5c6d7e8f9.jpg",  # AHMP, ZA Opava
        "3_1_3Q9M-CS12-9999-7.jpg",  # FamilySearch
        "scan~0123456789ab.jpg",
    ]

    assert frame_labels([Path(n) for n in names]) == ["obr. 1", "obr. 2", "obr. 3", "obr. 4", "obr. 5"]


def test_frame_labels_of_own_aids_ignore_the_number_of_the_part() -> None:
    opaque = "2fd4e1c67a2d28fced849ee1bb76e7391b93eb12"
    names = ["page_36~1a2b3c_s1.jpg", "page_36~1a2b3c_s2_3.jpg", "page_36~1a2b3c_h_0.jpg", "page_36~1a2b3c_v_1.jpg"]
    names += ["scan~1a2b3c_s2.jpg", f"nahled_{opaque}~1a2b3c.jpg", f"ramecek_{opaque}~1a2b3c.jpg"]

    assert frame_labels([Path(n) for n in names]) == ["sn. 36"] * 4 + ["obr. 5", "obr. 6", "obr. 7"]


def test_strips_of_a_box_take_it_from_the_source_itself(tmp_path: Path) -> None:
    src = picture(tmp_path / "p_7.jpg", (1000, 800))

    out = strips(src, tmp_path / "s", columns=2, box=Box(x0=0.5, y0=0.25, x1=1, y1=0.75), name="n")

    assert [i.path.name for i in out] == ["n_s1.jpg", "n_s2.jpg"]
    assert [i.region for i in out] == [
        Region(x=500, y=200, width=290, height=400),
        Region(x=710, y=200, width=290, height=400),
    ]


def test_strips_keep_colour_resolution(tmp_path: Path) -> None:
    red_stripes(tmp_path / "p.png")

    out = strips(tmp_path / "p.png", tmp_path / "s", columns=2)

    with Image.open(out[0].path) as strip:
        assert_sharp_red(strip.getpixel((31, 48 + 32)), strip.getpixel((32, 48 + 32)))
