"""The export folder for Family Tree Builder (plan 7, task 15): layout, tags, privacy, full resolution."""

import functools
import hashlib
import json
import re
from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat
from typer.testing import Result

from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.build import ExportBuild, build_export
from rodokmen.exchange.export.clean import cleaned
from rodokmen.exchange.export.ftb import FullCrop, pictures_on_people
from rodokmen.exchange.export.media import FolderResult, FullCropper, write_folder
from rodokmen.exchange.export.nodes import group, line, pointer
from rodokmen.exchange.export.options import ExportOptions, ExportTarget
from rodokmen.gedcom.lines import GedNode, parse
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.images import ops
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import CoupleEventKind, LifeStatus, MediaKind, RecordKind, Sex
from rodokmen.model.ids import MediaId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Record
from rodokmen.model.values import Region
from rodokmen.project import load_project
from rodokmen.storage.store import Store
from tests.exchange import export_project as fx
from tests.exchange.test_export import GOLDEN, TODAY, error, put
from tests.project import open_store

type Cli = Callable[[list[str]], Result]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The invented project; every picture has a content of its own, so that a leaked one is recognized."""
    path = fx.export_project(tmp_path / "p").root
    for i in (1, 2, 3, 4, 5, 6, 8, 9):
        (path / f"media/obrazek-{i}.jpg").write_bytes(content(i))
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def store(root: Path) -> Iterator[Store]:
    with open_store(load_project(root)) as store:
        put(store, fx.picture(9, "Portrét Jana Vzorného", kind=MediaKind.PORTRAIT))
        put(store, evolve(entity(fx.GRANDFATHER), media=("so-000009", "so-000005", "so-000006", "so-000003")))
        yield store


def content(i: int) -> bytes:
    """A picture that stays recognizable after it is made anew: its shade tells which one it is."""
    out = BytesIO()
    Image.new("L", (8, 8), 20 * i).save(out, "JPEG")
    return out.getvalue()


def shade(path: Path) -> int:
    with Image.open(path) as image:
        return round(ImageStat.Stat(image.convert("L")).mean[0] / 20)


def entity(id: str) -> Entity:
    return next(e for e in fx.entities() if getattr(e, "id", None) == id)


def options(**more: object) -> ExportOptions:
    return ExportOptions.model_validate({"today": TODAY, "target": ExportTarget.FTB, **more})


def built(store: Store, **more: object) -> ExportBuild:
    return build_export(store, options(**more))


def written(store: Store, out: Path, **more: object) -> FolderResult:
    return write_folder(built(store, **more), out, absolute_paths=True)


def files_in(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


def people(ged: Path) -> dict[str, GedNode]:
    return {r.xref: r for r in parse(ged.read_bytes()).records if r.tag == "INDI" and r.xref}


def all_nodes(node: GedNode) -> Iterator[GedNode]:
    yield node
    for c in node.children:
        yield from all_nodes(c)


# --- the file ---


def test_folder_matches_golden(store: Store, tmp_path: Path) -> None:
    out = tmp_path / "ven"
    result = written(store, out, root=fx.FATHER)
    assert result.ged == out / "rodokmen.ged" and result.media_count == 4 and result.missing == ()
    here = result.ged.read_bytes().replace(str(out).encode(), b"/EXPORT").replace(b"\\media\\", b"/media/")
    assert here == (GOLDEN / "ftb_folder.ged").read_bytes()


def test_bom_and_crlf(store: Store, tmp_path: Path) -> None:
    data = written(store, tmp_path / "ven").ged.read_bytes()
    assert data.startswith(b"\xef\xbb\xbf0 HEAD\r\n")
    assert data.count(b"\n") == data.count(b"\r\n") == data.count(b"\r")


def test_absolute_or_relative_paths(store: Store, tmp_path: Path) -> None:
    out = tmp_path / "Můj  disk"  # two spaces: the path must not be tidied up like a text
    build = built(store)
    text = write_folder(build, out, absolute_paths=True).ged.read_text(encoding="utf-8-sig")
    paths = re.findall(r"^\d FILE (.*)$", text, re.M)
    assert paths and all(Path(p).is_file() and p.startswith(str(out)) for p in paths)
    text = write_folder(build, out, absolute_paths=False, overwrite=True).ged.read_text(encoding="utf-8-sig")
    assert all(p.startswith("media/") for p in re.findall(r"^\d FILE (.*)$", text, re.M))


def test_numbers_of_people_and_pictures(store: Store, tmp_path: Path) -> None:
    out = tmp_path / "ven"
    ged = written(store, out).ged
    for xref, person in people(ged).items():
        assert (person.children[0].tag, person.children[0].value) == ("RIN", f"MH:{xref.strip('@')}")
    pictures = [n for r in parse(ged.read_bytes()).records for n in all_nodes(r) if n.tag == "OBJE"]
    assert [p.text("_PHOTO_RIN") for p in pictures] == [f"MH:P{500001 + i}" for i in range(len(pictures))]
    for picture in pictures:
        file = picture.first("FILE")
        assert file is not None and file.text("FORM") == "jpeg"  # the word the program was tried with, not `jpg`
        assert picture.text("_FILESIZE") == str(Path(picture.text("FILE") or "").stat().st_size)


def test_portrait_is_a_pair(store: Store, tmp_path: Path) -> None:
    ged = written(store, tmp_path / "ven").ged
    pictures = people(ged)["@I1@"].all("OBJE")
    # the crop of the record, the portrait twice, the other photo
    names = [Path(p.text("FILE") or "").name for p in pictures]
    assert names == ["so-000001.jpg", "so-000009.jpg", "so-000009_cutout.jpg", "so-000005.jpg"]
    whole, cutout = pictures[1:3]
    tags = ["FILE", "TITL", "_PRIM", "_PRIM_CUTOUT", "_PHOTO_RIN", "_FILESIZE"]  # what the program was tried with
    assert [c.tag for c in whole.children] == tags and whole.text("_PRIM_CUTOUT") == "Y"
    tags = ["FILE", "TITL", "_PRIM", "_CUTOUT", "_PHOTO_RIN", "_FILESIZE", "_PARENTRIN"]
    assert [c.tag for c in cutout.children] == tags
    number = (whole.text("_PHOTO_RIN") or "").removeprefix("MH:")
    assert cutout.text("_PARENTRIN") == f"@{number}@"
    assert re.search(rf"^2 _PARENTRIN @{number}@\r$", ged.read_bytes().decode("utf-8-sig"), re.M)


def test_portrait_goes_before_the_other_photos(store: Store, tmp_path: Path) -> None:
    put(store, evolve(entity(fx.GRANDFATHER), media=("so-000005", "so-000009")))
    pictures = people(written(store, tmp_path / "ven").ged)["@I1@"].all("OBJE")
    names = [Path(p.text("FILE") or "").name for p in pictures]
    assert names == ["so-000001.jpg", "so-000009.jpg", "so-000009_cutout.jpg", "so-000005.jpg"]


def test_caption_makes_no_portrait(store: Store, tmp_path: Path) -> None:
    put(store, fx.picture(9, "Portrét Jana Vzorného", kind=MediaKind.PHOTO))
    assert "_CUTOUT" not in written(store, tmp_path / "ven").ged.read_text(encoding="utf-8")


def test_portrait_of_two_people_is_an_ordinary_picture(store: Store, tmp_path: Path) -> None:
    put(store, evolve(entity(fx.GRANDMOTHER), media=("so-000009",)))
    assert "_CUTOUT" not in written(store, tmp_path / "ven").ged.read_text(encoding="utf-8")


def test_source_is_one_record_with_its_crop(store: Store, tmp_path: Path) -> None:
    records = parse(written(store, tmp_path / "ven").ged.read_bytes()).records
    sources = {r.xref: r for r in records if r.tag == "SOUR"}
    christening = sources["@S1@"]
    assert christening.text("TITL") == "Křest Jana Vzorného, Matrika Lhota 1800–1900, snímek 12"
    assert len(christening.all("OBJE")) == 1 and christening.text("REPO") == "@R1@"
    death = sources["@S4@"]  # tells how somebody recent died: a title, no picture
    assert "Úmrtí Josefa" in (death.text("TITL") or "") and death.all("OBJE") == ()
    assert sources["@S2@"].text("TITL") == "Soukromý pramen, snímek 7"  # the record of a living person
    pointers = {n.value for r in records for n in all_nodes(r) if n.tag in ("SOUR", "REPO") and n.value and n is not r}
    assert {p for p in pointers if p.startswith("@")} <= {r.xref for r in records}
    ids = [r.text("_UID") for r in records if r.tag in ("INDI", "SOUR", "REPO")]
    assert len(ids) == len(set(ids))


def test_picture_of_a_marriage_goes_to_both_partners_but_not_to_a_private_one() -> None:
    crop = group("OBJE", line("FILE", "media/so-000001.jpg"))
    marriage = group("MARR", pointer("SOUR", "@S1@", crop))
    husband = group("INDI", line("NAME", "Jan"), line("_UID", "x"), xref="@I1@")
    wife = group("INDI", line("NAME", "Žijící osoba"), line("RESN", "privacy"), xref="@I2@")
    family = group("FAM", pointer("HUSB", "@I1@"), pointer("WIFE", "@I2@"), marriage, xref="@F1@")
    first, second, same = pictures_on_people((husband, wife, family))
    assert [c.tag for c in first.children] == ["NAME", "OBJE", "_UID"]
    assert second == wife and same == family


def with_marriage(store: Store, *partners: str) -> None:
    put(store, fx.record(30, 1, RecordKind.MARRIAGE, title="Oddací zápis", media=("so-000009",)))
    put(store, evolve(entity(fx.GRANDFATHER), media=()))
    put(store, fx.couple(30, *partners, record=30, events=[fx.couple_event(CoupleEventKind.MARRIAGE, 30)]))


def test_marriage_record_through_the_real_families(store: Store, tmp_path: Path) -> None:
    with_marriage(store, fx.GRANDMOTHER, fx.FATHER)
    persons = people(written(store, tmp_path / "ven").ged)
    has = {x for x, p in persons.items() if any("so-000009" in (o.text("FILE") or "") for o in p.all("OBJE"))}
    assert has == {"@I2@", "@I3@"}


def test_marriage_record_with_a_private_partner_is_nowhere(store: Store, tmp_path: Path) -> None:
    with_marriage(store, fx.GRANDFATHER, fx.DAUGHTER)
    ged = written(store, tmp_path / "ven").ged
    assert "so-000009" not in ged.read_text(encoding="utf-8")
    assert not any("so-000009" in name for name in files_in(tmp_path / "ven"))


def test_portrait_whose_caption_names_a_private_person(store: Store, tmp_path: Path) -> None:
    put(store, fx.picture(9, "Fotila TAJ-Marie TAJ-Vzorná", kind=MediaKind.PORTRAIT))
    out = tmp_path / "ven"
    pictures = people(written(store, out).ged)["@I1@"].all("OBJE")
    portrait, cutout = [p for p in pictures if "so-000009" in (p.text("FILE") or "")]
    assert portrait.text("_PRIM_CUTOUT") == cutout.text("_CUTOUT") == "Y"
    assert portrait.text("TITL") is None and cutout.text("TITL") is None
    assert "TAJ" not in (out / "rodokmen.ged").read_text(encoding="utf-8")


def test_family_tree_builder_reads_only_551() -> None:
    with pytest.raises(ValueError, match=r"5\.5\.1"):
        options(version=GedcomVersion.V7)


# --- privacy ---


def test_no_hidden_picture_in_the_folder(store: Store, tmp_path: Path) -> None:
    out = tmp_path / "ven"
    ged = written(store, out).ged
    media = ["so-000001.jpg", "so-000005.jpg", "so-000009.jpg", "so-000009_cutout.jpg"]
    assert files_in(out) == ["media", *(f"media/{m}" for m in media), "rodokmen.ged"]
    assert {shade(p) for p in (out / "media").iterdir()} == {1, 5, 9}
    text = ged.read_text(encoding="utf-8")
    assert "TAJ" not in text and not any(f"so-00000{i}" in text for i in (2, 3, 4, 6, 8))


def test_portrait_of_a_private_person_stays_at_home(store: Store, tmp_path: Path) -> None:
    put(store, evolve(entity(fx.DAUGHTER), media=("so-000009",)))
    out = tmp_path / "ven"
    ged = written(store, out)
    assert not any("so-000009" in name for name in files_in(out))
    assert "so-000009" not in ged.ged.read_text(encoding="utf-8")
    everything = written(store, tmp_path / "vse", living=True)
    assert "TAJ-Marie" in everything.ged.read_text(encoding="utf-8")


# --- full resolution ---

PAGE = (1200, 900)
AREA = Region(x=300, y=200, width=600, height=400)


def page_image() -> Image.Image:
    """Every part of the page looks different."""
    image = Image.new("L", PAGE, 230)
    draw = ImageDraw.Draw(image)
    for i in range(12):
        draw.rectangle((i * 100, i * 70, i * 100 + 60, i * 70 + 50), fill=i * 15)
    draw.rectangle((500, 300, 700, 420), fill=20)
    return image


def add_crop(
    store: Store, root: Path, crop: Image.Image, *, origin_id: int = 11, region: Region | None = AREA
) -> bytes:
    """Picture 12 (a smaller crop of the page) at the christening; returns its file as it goes out when nothing is cut
    anew."""
    page, small = root / f"media/obrazek-{origin_id}.jpg", root / "media/obrazek-12.jpg"
    page_image().save(page, quality=95)
    crop.save(small, quality=95)
    origin = fx.picture(origin_id, "Celá strana", kind=MediaKind.SCAN)
    put(store, with_file(origin, page))
    put(store, evolve(with_file(fx.picture(12, "Výřez", derived_from=origin_id), small), region=region))
    christening = entity("ci-000001")
    assert isinstance(christening, Record)
    put(store, evolve(christening, media=("so-000012",)))
    return cleaned(small.read_bytes())


def with_file(media: MediaFile, path: Path) -> MediaFile:
    data = path.read_bytes()
    return evolve(media, sha256=hashlib.sha256(data).hexdigest(), size=len(data))


def small_crop() -> Image.Image:
    box = (AREA.x, AREA.y, AREA.x + AREA.width, AREA.y + AREA.height)
    crop = page_image().crop(box)
    crop.thumbnail((300, 200), Image.Resampling.LANCZOS)
    return crop


def exported_crop(store: Store, out: Path) -> Path:
    written(store, out)
    assert not (out / "media/so-000011.jpg").exists() and not (out / "media/so-000003.jpg").exists()
    return out / "media/so-000012.jpg"


def test_crop_in_full_resolution_shows_only_the_crop(store: Store, root: Path, tmp_path: Path) -> None:
    add_crop(store, root, small_crop())
    crop = exported_crop(store, tmp_path / "ven")
    with Image.open(crop) as image:
        assert image.size == (AREA.width, AREA.height)
    ged = (tmp_path / "ven/rodokmen.ged").read_text(encoding="utf-8")
    assert f"_FILESIZE {crop.stat().st_size}" in ged


def test_crop_of_a_hidden_page_is_copied_as_it_is(store: Store, root: Path, tmp_path: Path) -> None:
    small = add_crop(store, root, small_crop(), origin_id=3)  # the page also shows the record of a living person
    assert exported_crop(store, tmp_path / "ven").read_bytes() == small


def test_crop_without_a_known_area_is_copied_as_it_is(store: Store, root: Path, tmp_path: Path) -> None:
    small = add_crop(store, root, small_crop(), region=None)
    assert exported_crop(store, tmp_path / "ven").read_bytes() == small


def test_page_replaced_by_another_file_is_not_used(store: Store, root: Path, tmp_path: Path) -> None:
    small = add_crop(store, root, small_crop())
    page_image().rotate(180).save(root / "media/obrazek-11.jpg", quality=95)
    assert exported_crop(store, tmp_path / "ven").read_bytes() == small


def test_something_covered_in_the_crop_stays_covered(store: Store, root: Path, tmp_path: Path) -> None:
    covered = small_crop()
    ImageDraw.Draw(covered).rectangle((120, 60, 170, 80), fill=255)
    small = add_crop(store, root, covered)
    assert exported_crop(store, tmp_path / "ven").read_bytes() == small


# a page with faint writing, the crop 0.45 of its size (what an archive scan and its crop for reading look like)
SCAN = (4000, 3000)
WRITTEN = Region(x=0, y=0, width=4000, height=3000)
WORD = (1000, 1200)


@functools.cache
def grain() -> Image.Image:
    return Image.effect_noise(SCAN, 12)  # around 128


def scan_with_writing(height: int, ink: int = 90, paper: int = 215) -> Image.Image:
    image = ImageChops.add(grain(), Image.new("L", SCAN, paper - 128))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=height)
    for y in range(100, SCAN[1] - 100, 300):
        draw.text((200, y), "Vzorny Jan, mlynar ve Lhote c. 12, syn Josefa Vzorneho", fill=ink, font=font)
    draw.text(WORD, "Tajemny", fill=ink, font=font)
    return image


def reading_crop(scan: Image.Image, edit: Callable[[Image.Image], None], quality: int) -> tuple[bytes, bytes]:
    small = scan.copy()
    small.thumbnail((1800, 1350), Image.Resampling.LANCZOS)
    edit(small)
    page, crop = BytesIO(), BytesIO()
    scan.save(page, "JPEG", quality=92)
    small.save(crop, "JPEG", quality=quality)
    return page.getvalue(), crop.getvalue()


def cut_again(tmp_path: Path, page: bytes, crop: bytes) -> bool:
    (tmp_path / "page.jpg").write_bytes(page)
    (tmp_path / "crop.jpg").write_bytes(crop)
    full = FullCrop(original="page.jpg", sha256=hashlib.sha256(page).hexdigest(), region=WRITTEN)
    return FullCropper(tmp_path).cut(full, tmp_path / "crop.jpg", tmp_path / "out.jpg")


def word_box(height: int) -> tuple[int, int, int, int]:
    left, top = round(WORD[0] * 0.45), round(WORD[1] * 0.45)
    return left - 4, top - 4, left + round(height * 2.2), top + round(height * 0.6)


def cover(height: int, fill: int) -> Callable[[Image.Image], None]:
    return lambda image: ImageDraw.Draw(image).rectangle(word_box(height), fill=fill)


@pytest.mark.parametrize("ink", [90, 170])
@pytest.mark.parametrize("height", [40, 60, 90])
def test_word_covered_in_the_colour_of_the_paper_stays_covered(tmp_path: Path, height: int, ink: int) -> None:
    page, crop = reading_crop(scan_with_writing(height, ink), cover(height, 215), quality=90)
    assert not cut_again(tmp_path, page, crop)


def test_one_covered_digit_stays_covered(tmp_path: Path) -> None:
    def edit(image: Image.Image) -> None:
        left, top, _, bottom = word_box(40)
        ImageDraw.Draw(image).rectangle((left, top, left + 14, bottom), fill=215)

    page, crop = reading_crop(scan_with_writing(40), edit, quality=90)
    assert not cut_again(tmp_path, page, crop)


def test_blurred_word_stays_blurred(tmp_path: Path) -> None:
    def edit(image: Image.Image) -> None:
        box = word_box(60)
        image.paste(image.crop(box).filter(ImageFilter.GaussianBlur(8)), box)

    page, crop = reading_crop(scan_with_writing(60), edit, quality=90)
    assert not cut_again(tmp_path, page, crop)


@pytest.mark.parametrize("quality", [75, 90])
@pytest.mark.parametrize("height", [40, 90])
def test_crop_only_made_smaller_is_cut_again(tmp_path: Path, height: int, quality: int) -> None:
    page, crop = reading_crop(scan_with_writing(height), lambda _: None, quality)
    assert cut_again(tmp_path, page, crop)
    with Image.open(tmp_path / "out.jpg") as image:
        assert image.size == SCAN


def scan_in_colour() -> Image.Image:
    """Brown ink and faded red and blue notes: JPEG keeps colour in less detail than brightness."""
    r, g, b = (scan_with_writing(60, ink, paper) for ink, paper in ((110, 228), (70, 212), (40, 180)))
    image = Image.merge("RGB", (r, g, b))
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=60)
    for y in range(250, SCAN[1] - 100, 600):
        draw.text((300, y), "cerveny pripis farare u zapisu", fill=(160, 80, 70), font=font)
        draw.text((2200, y), "modra poznamka", fill=(70, 85, 130), font=font)
    return image


@pytest.mark.parametrize("quality", [80, 90])
def test_colour_crop_only_made_smaller_is_cut_again(tmp_path: Path, quality: int) -> None:
    page, crop = reading_crop(scan_in_colour(), lambda _: None, quality)
    assert cut_again(tmp_path, page, crop)


@pytest.mark.parametrize("quality", [80, 90])
def test_covered_word_in_colour_stays_covered(tmp_path: Path, quality: int) -> None:
    def edit(image: Image.Image) -> None:
        ImageDraw.Draw(image).rectangle(word_box(60), fill=(228, 212, 180))

    page, crop = reading_crop(scan_in_colour(), edit, quality)
    assert not cut_again(tmp_path, page, crop)


def test_word_seen_only_by_its_colour_stays_covered(tmp_path: Path) -> None:
    paper = (228, 212, 180)  # brightness 213, the ink has the same
    ink = (255, 197, 180)
    scan = Image.new("RGB", SCAN, paper)
    ImageDraw.Draw(scan).text(WORD, "Tajemny", fill=ink, font=ImageFont.load_default(size=90))

    def edit(image: Image.Image) -> None:
        ImageDraw.Draw(image).rectangle(word_box(90), fill=paper)

    page, crop = reading_crop(scan, edit, 90)
    assert not cut_again(tmp_path, page, crop)


def test_page_of_more_crops_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    page, crop = reading_crop(scan_with_writing(60), lambda _: None, 90)
    real, read = ops.load, list[str]()

    def load(src: Path, *, upright: bool = False) -> ops.Picture:
        read.append(src.name)
        return real(src, upright=upright)

    monkeypatch.setattr(ops, "load", load)
    (tmp_path / "page.jpg").write_bytes(page)
    (tmp_path / "crop.jpg").write_bytes(crop)
    full = FullCrop(original="page.jpg", sha256=hashlib.sha256(page).hexdigest(), region=WRITTEN)
    cropper = FullCropper(tmp_path)
    assert all(cropper.cut(full, tmp_path / "crop.jpg", tmp_path / f"{i}.jpg") for i in range(2))
    assert read.count("page.jpg") == 1


def test_area_outside_the_page_or_missing_page(store: Store, root: Path, tmp_path: Path) -> None:
    small = add_crop(store, root, small_crop(), region=Region(x=900, y=700, width=600, height=400))
    assert exported_crop(store, tmp_path / "ven").read_bytes() == small
    small = add_crop(store, root, small_crop())
    (root / "media/obrazek-11.jpg").unlink()
    assert exported_crop(store, tmp_path / "ven2").read_bytes() == small


def test_original_as_large_as_the_crop_changes_nothing(store: Store, root: Path, tmp_path: Path) -> None:
    box = (AREA.x, AREA.y, AREA.x + AREA.width, AREA.y + AREA.height)
    small = add_crop(store, root, page_image().crop(box))
    assert exported_crop(store, tmp_path / "ven").read_bytes() == small


# --- missing files and an existing folder ---


def test_missing_files(store: Store, root: Path, tmp_path: Path) -> None:
    put(store, evolve(entity(fx.GRANDFATHER), media=("so-000005", "so-000007")))
    build = built(store)
    (root / "media/obrazek-5.jpg").unlink()  # lost between building and writing
    result = write_folder(build, tmp_path / "ven", absolute_paths=True)
    assert result.missing == ("media/obrazek-5.jpg", "media/obrazek-7.jpg") and result.media_count == 1
    text = result.ged.read_text(encoding="utf-8")
    assert "so-000005" not in text and "so-000007" not in text
    assert text.count(" OBJE") == text.count(" _FILESIZE ") > 0


def foreign(out: Path) -> dict[str, bytes]:
    return {str(p.relative_to(out)): p.read_bytes() for p in out.rglob("*") if p.is_file()}


def test_overwrite_replaces_only_its_own(store: Store, tmp_path: Path) -> None:
    out = tmp_path / "ven"
    written(store, out)
    (out / "media/stary.jpg").write_bytes(b"x")
    with pytest.raises(RodokmenError) as err:
        written(store, out)
    assert err.value.code == "file_exists" and (out / "media/stary.jpg").exists()
    write_folder(built(store), out, absolute_paths=True, overwrite=True)
    assert "media/stary.jpg" not in files_in(out) and (out / "rodokmen.ged").is_file()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


def test_finder_file_is_not_somebody_elses(store: Store, tmp_path: Path) -> None:
    out = tmp_path / "ven"
    out.mkdir()
    (out / ".DS_Store").write_bytes(b"finder")
    written(store, out)
    write_folder(built(store), out, absolute_paths=True, overwrite=True)
    assert (out / ".DS_Store").read_bytes() == b"finder" and (out / "rodokmen.ged").is_file()


@pytest.mark.parametrize("name", [".DS_Store2", "muj.txt", "rodokmen.ged/x", "media/foto.jpg"])
def test_folder_with_something_else_is_never_touched(store: Store, tmp_path: Path, name: str) -> None:
    out = tmp_path / "ven"
    (out / name).parent.mkdir(parents=True)
    (out / name).write_bytes(b"moje")  # `media` without `rodokmen.ged` is not a previous export either
    before = foreign(out)
    with pytest.raises(RodokmenError) as err:
        write_folder(built(store), out, absolute_paths=True, overwrite=True)
    assert err.value.code == "folder_not_export" and err.value.hint
    assert foreign(out) == before


def test_links_are_replaced_not_followed(store: Store, tmp_path: Path) -> None:
    elsewhere, out = tmp_path / "jinde", tmp_path / "ven"
    elsewhere.mkdir()
    out.mkdir()
    (elsewhere / "foto.jpg").write_bytes(b"moje")
    (elsewhere / "strom.ged").write_bytes(b"moje")
    (out / "media").symlink_to(elsewhere)
    (out / "rodokmen.ged").symlink_to(elsewhere / "strom.ged")
    write_folder(built(store), out, absolute_paths=True, overwrite=True)
    assert foreign(elsewhere) == {"foto.jpg": b"moje", "strom.ged": b"moje"}
    assert not (out / "media").is_symlink() and not (out / "rodokmen.ged").is_symlink()


@pytest.mark.parametrize("fails_at", range(1, 5))
def test_failed_replacement_leaves_the_old_export(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails_at: int
) -> None:
    out = tmp_path / "ven"
    written(store, out)
    (out / "media/stary.jpg").write_bytes(b"x")
    before = foreign(out)
    build = built(store, root=fx.GRANDMOTHER)
    real, calls = Path.rename, 0

    def rename(self: Path, target: Path) -> Path:
        nonlocal calls
        calls += 1
        if calls == fails_at:
            raise OSError("disk")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(RodokmenError) as err:
        write_folder(build, out, absolute_paths=True, overwrite=True)
    assert err.value.code == "cannot_write" and calls >= fails_at
    assert foreign(out) == before
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


def test_two_exports_at_once(store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second one ends with a clear error, changes nothing and the first one finishes."""
    out, build = tmp_path / "ven", built(store)
    written(store, out)
    real, second = Path.rename, list[str]()

    def rename(self: Path, target: Path) -> Path:
        if not second:
            second.append("runs")
            with pytest.raises(RodokmenError) as err:
                write_folder(build, out, absolute_paths=True, overwrite=True)
            second.append(err.value.code)
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    write_folder(build, out, absolute_paths=True, overwrite=True)
    assert second == ["runs", "export_running"]
    assert sorted(p.name for p in out.iterdir()) == ["media", "rodokmen.ged"]
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []
    write_folder(build, out, absolute_paths=True, overwrite=True)  # the lock is gone


def do_nothing(*_: object, **__: object) -> None: ...


def test_leftover_of_a_killed_export_is_named_and_kept(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out, build = tmp_path / "ven", built(store)
    written(store, out)
    with monkeypatch.context() as m:  # nothing is tidied up, as after a kill in the middle of the swap
        m.setattr("shutil.rmtree", do_nothing)
        write_folder(build, out, absolute_paths=True, overwrite=True)
    (left,) = [p for p in tmp_path.iterdir() if p.name.startswith(".")]
    before = foreign(left)
    assert before  # the previous export
    (warning,) = write_folder(build, out, absolute_paths=True, overwrite=True).warnings
    assert str(left) in warning and foreign(left) == before
    assert write_folder(build, tmp_path / "jinam", absolute_paths=True).warnings == ()  # another target


def test_path_the_program_may_not_read(store: Store, tmp_path: Path) -> None:
    build = built(store)
    assert write_folder(build, tmp_path / "ven", absolute_paths=True).warnings == ()
    (at,) = write_folder(build, tmp_path / "ja@doma", absolute_paths=True).warnings
    assert "@" in at and "--out" in at
    deep = tmp_path / ("a" * 120) / ("b" * 120)
    deep.parent.mkdir()
    (long,) = write_folder(build, deep, absolute_paths=True).warnings
    assert "dlouh" in long and "--out" in long
    assert write_folder(build, deep, absolute_paths=False, overwrite=True).warnings == ()


# --- command ---


def test_cli_passes_on_the_warning_about_the_path(cli: Cli, root: Path) -> None:
    r = cli(["export", "gedcom", "--target", "ftb", "--out", "ja@doma"])
    assert any("@" in w for w in json.loads(r.stdout)["warnings"])


def test_cli_writes_the_folder(cli: Cli, root: Path, store: Store) -> None:
    r = cli(["export", "gedcom", "--target", "ftb"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    folder = root / "pracovni" / "rodokmen"
    assert out["out"] == folder.resolve().as_posix() and out["media"] == 4 and out["missing"] == []
    assert "Import GEDCOM" in out["next_step"]
    assert sorted(p.name for p in folder.iterdir()) == ["media", "rodokmen.ged"]
    assert [p.name for p in (root / "pracovni").iterdir()] == ["rodokmen"]
    assert error(cli(["export", "gedcom", "--target", "ftb"])) == "file_exists"
    assert cli(["export", "gedcom", "--target", "ftb", "--overwrite"]).exit_code == 0


def test_cli_refuses_what_does_not_fit(cli: Cli, root: Path) -> None:
    (root / "web").mkdir()
    ftb = ["export", "gedcom", "--target", "ftb"]
    assert error(cli(["export", "gedcom", "--target", "gramps"])) == "usage"
    assert error(cli([*ftb, "--version", "7"])) == "usage"
    assert error(cli([*ftb, "--no-media"])) == "usage"
    assert error(cli([*ftb, "--out", "x.ged"])) == "usage"
    assert error(cli([*ftb, "--out", "neni/x"])) == "not_a_directory"
    assert error(cli([*ftb, "--out", "web/x"])) == "forbidden_path"
    assert error(cli([*ftb, "--out", "rodokmen.toml"])) == "not_a_directory"
    assert error(cli([*ftb, "--out", ".", "--overwrite"])) == "folder_not_export"
    assert not (root / "pracovni").exists()


def test_only_a_known_life_makes_a_portrait_public(store: Store, tmp_path: Path) -> None:
    put(store, evolve(fx.human(fx.GRANDFATHER, Sex.M, LifeStatus.LIVING), media=(MediaId("so-000009"),)))
    out = tmp_path / "ven"
    written(store, out)
    assert not any("so-000009" in name for name in files_in(out))
