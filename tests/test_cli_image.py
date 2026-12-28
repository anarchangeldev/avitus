import json
import re
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw
from typer.testing import Result

from rodokmen.cli_run import run_command
from rodokmen.commands import image as image_commands
from rodokmen.commands.image import (
    BookMapOutput,
    CropOutput,
    ImagesOutput,
    run_book_map,
    run_columns,
    run_crop,
    run_folio,
    run_frame,
    run_overview,
    run_verify,
)
from rodokmen.errors import RodokmenError
from rodokmen.images.ops import ImageInfo
from rodokmen.model.base import evolve
from rodokmen.model.enums import RecordKind
from rodokmen.model.values import Region, SourceLocator
from rodokmen.output import Output
from tests.factories import record, source
from tests.project import make_project


def picture(path: Path, size: tuple[int, int] = (1000, 800), colour: int | tuple[int, ...] = 128) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB" if isinstance(colour, tuple) else "L", size, colour).save(path)
    return path


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return make_project(tmp_path / "project").root


def run(fn: Callable[[], Output], capsys: pytest.CaptureFixture[str], code: int = 0) -> dict[str, Any]:
    assert run_command(fn, text=False) == code
    return json.loads(capsys.readouterr().out)


def test_crop_writes_full_and_web_picture(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = picture(root / "pracovni" / "page.jpg", (4000, 3000))

    out = run(partial(run_crop, root / "pracovni", src, "so-entry", "0,0,0.5,0.75", False), capsys)

    full, small = root / "zdroje" / "so-entry.jpg", root / "vyrezy" / "so-entry.jpg"
    assert [f["path"] for f in out["files"]] == [full.as_posix(), small.as_posix()]
    region = {"x": 0, "y": 0, "width": 2000, "height": 2250}
    assert [f["region"] for f in out["files"]] == [region, region]
    assert size_of(full) == (2000, 2250)
    assert size_of(small) == (1600, 1800)
    assert "region" in out["note"]  # the page is not in the project: the draft cannot name where it was cut


def test_crop_without_box_with_contrast(root: Path) -> None:
    src = picture(root / "page.png", (300, 200), (200, 180, 150))

    out = run_crop(root, src, "k", None, True)

    assert [(f.width, f.height, f.region) for f in out.files] == [(300, 200, None)] * 2
    assert out.note == "zvýšený kontrast – poznamenej to v přepisu"
    with Image.open(root / "zdroje" / "k.jpg") as full:
        assert full.mode == "L"


def test_crop_overwrites_as_vyrez_does(root: Path) -> None:
    run_crop(root, picture(root / "a.jpg", (100, 100)), "k", None, False)

    run_crop(root, picture(root / "b.jpg", (60, 40)), "k", None, False)

    assert size_of(root / "zdroje" / "k.jpg") == size_of(root / "vyrezy" / "k.jpg") == (60, 40)


@pytest.mark.parametrize("folder", ["zdroje", "vyrezy"])
def test_crop_refuses_to_overwrite_its_input(root: Path, folder: str) -> None:
    src = picture(root / folder / "k.jpg")
    before = src.read_bytes()

    with pytest.raises(RodokmenError) as err:
        run_crop(root, src, "k", "0,0,0.5,0.5", False)

    assert err.value.code == "usage" and "zároveň výstup" in err.value.message and err.value.hint
    assert src.read_bytes() == before


@pytest.mark.parametrize(("key", "box"), [("../k", None), ("a/b", None), ("", None), (".k", None), ("k", "1,2,3,4")])
def test_crop_bad_key_or_box_writes_nothing(root: Path, key: str, box: str | None) -> None:
    with pytest.raises(RodokmenError) as err:
        run_crop(root, picture(root / "page.jpg"), key, box, False)

    assert err.value.code == "usage"
    assert not (root / "zdroje").exists() and not (root / "vyrezy").exists()


def test_crop_needs_a_project(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as err:
        run_crop(tmp_path, picture(tmp_path / "page.jpg"), "k", None, False)
    assert err.value.code == "project_not_found"


def test_frame_leaves_the_source(root: Path) -> None:
    src = picture(root / "vyrezy" / "k.jpg", (800, 400))
    before = src.read_bytes()

    out = run_frame(root, src, "0.25,0.25,0.75,0.75")

    (path,) = (f.path for f in out.files)
    assert path.parent == root / "pracovni" and aid(path, "ramecek_k")
    assert out.files[0].region == Region(x=200, y=100, width=400, height=200)
    assert src.read_bytes() == before


def test_verify_writes_two_halves(root: Path) -> None:
    src = picture(root / "vyrezy" / "k.jpg", (1000, 600))

    left_right = run_verify(root, src, vertical=False)
    top_bottom = run_verify(root, src, vertical=True)

    folder = root / "pracovni" / "overeni"
    assert [f.path.parent for f in left_right.files + top_bottom.files] == [folder] * 4
    assert [aid(f.path, "k", f"_h_{n}") for n, f in enumerate(left_right.files)] == [True, True]
    assert [aid(f.path, "k", f"_v_{n}") for n, f in enumerate(top_bottom.files)] == [True, True]
    assert (left_right.files[0].width, left_right.files[0].height) == (520, 600)
    assert (top_bottom.files[0].width, top_bottom.files[0].height) == (1000, 312)


def test_overview_default_and_out(root: Path, tmp_path: Path) -> None:
    src = picture(tmp_path / "page.jpg", (2000, 1500))

    default = run_overview(root, src, None).files[0].path
    assert default.parent == root / "pracovni" and aid(default, "nahled_page")
    elsewhere = run_overview(tmp_path, src, tmp_path / "small.jpg")  # --out needs no project
    assert elsewhere.files[0].width * elsewhere.files[0].height <= 1_150_000
    with pytest.raises(RodokmenError, match="přepsal"):
        run_overview(tmp_path, src, src)
    assert size_of(src) == (2000, 1500)


def aid(path: Path, prefix: str, ending: str = "") -> bool:
    """`prefix~<6 hex>ending.jpg`: aids of equally named scans never share a file."""
    return re.fullmatch(re.escape(prefix) + "~[0-9a-f]{6}" + re.escape(ending) + r"\.jpg", path.name) is not None


def book_page(path: Path) -> Path:
    """Black top 15 %, white below."""
    image = Image.new("L", (600, 1000), 255)
    ImageDraw.Draw(image).rectangle((0, 0, 599, 149), fill=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return path


def test_book_map_takes_the_top_strip(tmp_path: Path) -> None:
    pages = [book_page(tmp_path / "a" / "page_10.jpg"), book_page(tmp_path / "b" / "page_10.jpg")]

    out = run_book_map(pages, tmp_path / "map.jpg", columns=1, box=None)

    assert [f.path for f in out.files] == [tmp_path / "map.jpg"]
    assert (out.files[0].width, out.files[0].height) == (600 + 170 + 4, 2 * 154)
    with Image.open(out.files[0].path) as sheet:
        pixel = sheet.getpixel((500, 300))
    assert isinstance(pixel, tuple) and max(pixel) < 20


def test_book_map_splits_into_sheets_as_before(tmp_path: Path) -> None:
    pages = [book_page(tmp_path / f"s{n}.jpg") for n in range(1, 17)]

    below = run_book_map(pages, tmp_path / "map.jpg", columns=1, box="0,0,1,0.1")
    beside = run_book_map(pages[:7], tmp_path / "side.jpeg", columns=6, box=None)

    assert [f.path.name for f in below.files] == ["map_1.jpg", "map_2.jpg"]
    assert [f.height for f in below.files] == [15 * 104, 104]
    assert [f.path.name for f in beside.files] == ["side_1.jpeg", "side_2.jpeg"]


def test_book_map_bad_input(tmp_path: Path) -> None:
    page = book_page(tmp_path / "s1.jpg")
    for pages, out, columns in [([], tmp_path / "m.jpg", 1), ([page], tmp_path / "m.jpg", 0), ([page], page, 1)]:
        with pytest.raises(RodokmenError) as err:
            run_book_map(pages, out, columns=columns, box=None)
        assert err.value.code == "usage"
    assert size_of(page) == (600, 1000)


def test_columns(root: Path) -> None:
    src = picture(root / "page_7.jpg", (1000, 2000))

    out = run_columns(root, src, 2, None)

    assert {f.path.parent for f in out.files} == {root / "pracovni" / "sloupce"}
    endings = [f"_s{c}_{p}" for c in (1, 2) for p in (1, 2)]
    assert [aid(f.path, "page_7", ending) for f, ending in zip(out.files, endings, strict=True)] == [True] * 4
    assert out.note and "všech pruhů" in out.note


def test_columns_of_a_box_report_regions_of_the_original(root: Path) -> None:
    src = picture(root / "page_7.jpg", (1000, 800))

    right = run_columns(root, src, 2, "0.5,0.25,1,0.75")
    left = run_columns(root, src, 2, "0,0.25,0.5,0.75")

    assert [aid(f.path, "page_7", f"_s{n}") for n, f in enumerate(right.files, 1)] == [True, True]
    assert [f.region for f in right.files] == [
        Region(x=500, y=200, width=290, height=400),
        Region(x=710, y=200, width=290, height=400),
    ]
    assert not {f.path for f in left.files} & {f.path for f in right.files}  # two pages of one scan


def test_equally_named_scans_keep_their_own_aids(root: Path) -> None:
    first = picture(root / "a" / "page.jpg", (200, 100))
    second = picture(root / "b" / "page.jpg", (100, 200))

    outputs = [
        [
            run_frame(root, scan, "0,0,0.5,0.5").files[0].path,
            run_overview(root, scan, None).files[0].path,
            *(f.path for f in run_verify(root, scan, vertical=False).files),
            *(f.path for f in run_columns(root, scan, 2, None).files),
        ]
        for scan in (first, second)
    ]

    assert not set(outputs[0]) & set(outputs[1])
    assert run_overview(root, first, None).files[0].path == outputs[0][1]  # the same scan rewrites its own


def turned(path: Path) -> Path:
    """Stored 800 x 400, looked at as 400 x 800: the left stored half (black) is the top."""
    exif = Image.Exif()
    exif[0x0112] = 6
    image = Image.new("L", (800, 400), 255)
    ImageDraw.Draw(image).rectangle((0, 0, 399, 399), fill=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, exif=exif.tobytes())
    return path


def grey(path: Path, at: tuple[int, int]) -> int:
    with Image.open(path) as image:
        value = image.convert("L").getpixel(at)
    assert isinstance(value, int)
    return value


def test_commands_read_a_rotated_scan_as_one_sees_it(root: Path) -> None:
    src = turned(root / "phone.jpg")

    cut = run_crop(root, src, "k", "0,0,1,0.5", False)
    frame = run_frame(root, src, "0,0.5,1,1")
    strips_ = run_columns(root, src, 2, "0,0,1,0.5")

    assert cut.files[0].region == Region(x=0, y=0, width=400, height=400)
    assert size_of(cut.files[0].path) == (400, 400) and grey(cut.files[0].path, (200, 200)) < 20
    assert frame.files[0].region == Region(x=0, y=400, width=400, height=400)
    assert size_of(frame.files[0].path) == (400, 800)
    assert grey(frame.files[0].path, (200, 100)) < 20 and grey(frame.files[0].path, (200, 600)) > 235
    assert [f.region for f in strips_.files] == [
        Region(x=0, y=0, width=240, height=400),
        Region(x=160, y=0, width=240, height=400),
    ]
    assert grey(strips_.files[0].path, (120, 248)) < 20


def test_crop_says_what_it_replaced(root: Path) -> None:
    src = picture(root / "page.jpg", (100, 100))

    first = run_crop(root, src, "k", None, False)
    second = run_crop(root, src, "k", None, True)

    assert first.replaced == () and first.note is None
    assert second.replaced == (root / "zdroje" / "k.jpg", root / "vyrezy" / "k.jpg")
    assert second.note == (
        "zvýšený kontrast – poznamenej to v přepisu; "
        f"přepsány dřívější soubory: {second.replaced[0]}, {second.replaced[1]}"
    )
    assert str(second.replaced[0]) in second.as_text()


@pytest.mark.parametrize("breaks", ["second picture", "second folder", "second target"])
def test_crop_replaces_both_files_or_neither(root: Path, monkeypatch: pytest.MonkeyPatch, breaks: str) -> None:
    src = picture(root / "page.jpg", (100, 100))
    full = picture(root / "zdroje" / "k.jpg", (7, 7))
    before = full.read_bytes()
    if breaks == "second picture":
        real = image_commands.crop

        def fail(*args: Any, **kwargs: Any) -> ImageInfo:
            if "max_side" in kwargs:
                raise RodokmenError("image_write", "disk full")
            return real(*args, **kwargs)

        monkeypatch.setattr(image_commands, "crop", fail)
    elif breaks == "second folder":
        (root / "vyrezy").write_text("a file in the way")
    else:
        (root / "vyrezy" / "k.jpg").mkdir(parents=True)

    with pytest.raises(RodokmenError) as err:
        run_crop(root, src, "k", None, False)

    assert err.value.code == "image_write"
    assert full.read_bytes() == before
    assert not list(root.glob(".vyrez*"))


@pytest.mark.parametrize("key", ["so-entry_1", "Ověřený.zápis-2", "a", "k.1900"])
def test_crop_accepts_key(root: Path, key: str) -> None:
    run_crop(root, picture(root / "page.jpg"), key, None, False)

    assert (root / "vyrezy" / f"{key}.jpg").is_file()


@pytest.mark.parametrize(
    "key", ["a b", "k\n", "k\n2", "k.jpg", "k.JPEG", "k.png", "k*", "a\\b", "~k", "k~1", "..", "k:1", " k"]
)
def test_crop_refuses_key(root: Path, key: str) -> None:
    with pytest.raises(RodokmenError) as err:
        run_crop(root, picture(root / "page.jpg"), key, None, False)

    assert err.value.code == "usage" and err.value.hint
    assert not (root / "zdroje").exists()


@pytest.mark.parametrize(
    "out", ["zdroje/x.jpg", "vyrezy/sub/x.jpg", "Vyrezy/x.jpg", "pracovni/../zdroje/x.jpg", "x.png", "x", "."]
)
def test_bad_out_is_refused(root: Path, out: str, monkeypatch: pytest.MonkeyPatch) -> None:
    src = picture(root / "page_1.jpg", (100, 100))
    monkeypatch.chdir(root)

    for call in [
        partial(run_overview, root, src, Path(out)),
        partial(run_book_map, [src], Path(out), columns=1, box=None),
    ]:
        with pytest.raises(RodokmenError) as err:
            call()
        assert err.value.code == "usage" and err.value.hint
    assert not (root / "zdroje").exists() and not (root / "vyrezy").exists()


def test_empty_out_is_a_usage_error(
    cli: Callable[[list[str]], Result], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(root)
    picture(root / "page_1.jpg", (100, 100))

    for command in ["overview", "book-map"]:
        result = cli(["image", command, "page_1.jpg", "--out", ""])
        assert result.exit_code == 2, result.stdout
        assert json.loads(result.stdout)["error"] == "usage"
    assert not (root / "pracovni").exists()


@pytest.mark.parametrize("name", ["page.jpg", "2fd4e1c67a2d28fced849ee1bb76e7391b93eb12.jpg"])
def test_book_map_numbers_run_through_all_sheets(tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    pages = [book_page(tmp_path / str(n) / name) for n in range(17)]
    drawn: list[str] = []
    text = ImageDraw.ImageDraw.text

    def record(self: ImageDraw.ImageDraw, xy: tuple[float, float], label: str, **options: Any) -> None:
        drawn.append(label)
        text(self, xy, label, **options)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)

    out = run_book_map(pages, tmp_path / "map.jpg", columns=1, box=None)

    assert drawn == [f"obr. {n}" for n in range(1, 18)]  # a position, not a frame
    assert [s.path for s in out.sheets] == [f.path for f in out.files]
    assert [[t.label for t in s.frames] for s in out.sheets] == [
        [f"obr. {n}" for n in range(1, 16)],
        ["obr. 16", "obr. 17"],
    ]
    assert [t.source for s in out.sheets for t in s.frames] == pages
    assert f"obr. 16 = {pages[15]}" in out.as_text()
    assert f"{out.sheets[1].path} – obr. 16, obr. 17" in out.as_text()


def test_folio(capsys: pytest.CaptureFixture[str]) -> None:
    out = run(partial(run_folio, ["14=5r", "31=13v", "52=24r", "9v", "20r", "6r"], False), capsys)

    assert out["estimates"][:2] == [
        {"target": "9v", "frame": 23, "note": None},
        {"target": "20r", "frame": 44, "note": None},
    ]
    assert out["estimates"][2] == {"target": "6r", "frame": 16, "note": None}
    assert out["warnings"] == []
    assert out["advice"] == "Odhad – na snímku ověř číslo listu; když nesedí, přidej tu dvojici a spusť znovu."


def test_folio_between_frames_and_outside() -> None:
    out = run_folio(["10=5r", "11=7r", "5v", "20r"], False)

    assert [(e.frame, e.note) for e in out.estimates] == [
        (10, "mezi 10 a 11"),
        (18, "mezi 17 a 18; mimo známé body (o 26 stran) – přidej dvojici blíž"),
    ]


def book(tmp_path: Path, *entries: tuple[str, str | None, RecordKind]) -> Path:
    """A project with one source and its records: (frame, page, kind)."""
    records = [
        evolve(record(f"ci-{n:06d}", "zd-0001", kind), locator=SourceLocator(frame=frame, page=page))
        for n, (frame, page, kind) in enumerate(entries, 1)
    ]
    make_project(tmp_path / "book", source("zd-0001"), *records)
    return tmp_path / "book"


def test_folio_from_the_records_of_a_source(tmp_path: Path) -> None:
    start = book(
        tmp_path,
        ("106", "101", RecordKind.MARRIAGE),
        ("285", "280", RecordKind.MARRIAGE),
        ("12", None, RecordKind.MARRIAGE),
        ("40-41", "36", RecordKind.MARRIAGE),
    )
    out = run_folio(["200"], False, source="zd-0001", start=start)
    assert out.pagina
    assert [(e.target, e.frame) for e in out.estimates] == [("200", 205)]


def test_folio_does_not_mix_parts_of_a_source(tmp_path: Path) -> None:
    start = book(
        tmp_path, ("43", "10", RecordKind.BIRTH), ("84", "51", RecordKind.BIRTH), ("279", "8", RecordKind.DEATH)
    )
    with pytest.raises(RodokmenError) as caught:
        run_folio(["20"], False, source="zd-0001", start=start)
    assert "birth" in (caught.value.hint or "") and "death" in (caught.value.hint or "")
    out = run_folio(["20"], False, source="zd-0001", kind=RecordKind.BIRTH, start=start)
    assert out.estimates[0].frame == 53


def test_folio_of_a_source_without_pages(tmp_path: Path) -> None:
    start = book(tmp_path, ("12", None, RecordKind.BIRTH))
    with pytest.raises(RodokmenError, match="zd-0001"):
        run_folio(["20"], False, source="zd-0001", start=start)


def test_folio_single_pair_of_a_book_scanned_page_by_page() -> None:
    out = run_folio(["257=254", "300"], True)
    assert out.estimates[0].frame == 303
    assert "1 stranou na snímek" in (out.estimates[0].note or "")


def test_folio_bad_pair(capsys: pytest.CaptureFixture[str]) -> None:
    out = run(partial(run_folio, ["14=xx", "9v"], False), capsys, code=2)

    assert out["error"] == "usage"
    assert out["message"] == "nerozumím „xx“ – dvojice piš jako snímek=folio (14=5r, 31=13v), hledané folio jako 30r"
    with pytest.raises(RodokmenError, match="aspoň jednu dvojici"):
        run_folio(["14=5r"], False)


def test_cli_commands_and_text(cli: Callable[[list[str]], Result], root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(root)
    picture(root / "page_1.jpg", (400, 300))

    for args in [
        ["crop", "page_1.jpg", "k", "--box", "0,0,1,0.5", "--contrast"],
        ["frame", "vyrezy/k.jpg", "--box", "0,0,0.5,0.5"],
        ["verify", "vyrezy/k.jpg", "--vertical"],
        ["book-map", "page_1.jpg", "--out", "map.jpg", "--columns", "2", "--box", "0,0,1,0.5"],
        ["columns", "page_1.jpg", "--columns", "3", "--box", "0,0,1,1"],
        ["overview", "page_1.jpg", "--out", "small.jpg"],
    ]:
        result = cli(["image", *args])
        assert result.exit_code == 0, result.stdout
        model = {"crop": CropOutput, "book-map": BookMapOutput}.get(args[0], ImagesOutput)
        assert model.model_validate_json(result.stdout).files
    assert (root / "vyrezy" / "k.jpg").is_file()

    text = cli(["--text", "image", "overview", "page_1.jpg"])
    assert re.fullmatch(r".*[/\\]pracovni[/\\]nahled_page_1~[0-9a-f]{6}\.jpg \(400×300 px\)", text.stdout.strip())
    folio = cli(["--text", "image", "folio", "14=5r", "9v", "--pagina"])
    assert folio.exit_code == 2
    folio = cli(["--text", "image", "folio", "14=5", "9", "--pagina"])
    assert folio.stdout.splitlines()[0].startswith("pagina 9 → snímek ≈ 16")
