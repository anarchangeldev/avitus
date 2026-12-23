"""`image crop` and `image frame` return a finding that `rodokmen write` takes as it is."""

import hashlib
import json
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw
from pydantic import JsonValue
from typer.testing import Result

from rodokmen.commands.check import run_check_integrity
from rodokmen.commands.image import ImagesOutput, run_crop, run_frame, run_overview
from rodokmen.commands.image_draft import media_concept
from rodokmen.errors import RodokmenError
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind, SearchResult
from rodokmen.model.ids import Agent, MediaId, SearchId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.lists import IdRedirect
from rodokmen.model.research import Search
from rodokmen.model.values import Region
from rodokmen.project import load_project
from rodokmen.research.current import CURRENT_PATH, SEARCH_ENV, set_current_search
from rodokmen.storage.store import Store
from rodokmen.write.apply import FindingResult, apply_finding, parse_finding
from rodokmen.write.edit import Update
from rodokmen.write.finding import Finding
from rodokmen.write.media import add_media
from tests.factories import search
from tests.project import make_project

NOW = datetime(2026, 3, 4, 12, 0, tzinfo=UTC)
CLAUDE = Agent("claude")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv(SEARCH_ENV, raising=False)
    return make_project(tmp_path / "project", search("hl-0001"), search("hl-0002", SearchResult.NOT_FOUND)).root


def scan(path: Path, size: tuple[int, int] = (1000, 800), colour: int = 128) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("L", size, colour).save(path)
    return path


def store(root: Path) -> closing[Store]:
    return closing(Store.open(load_project(root)))


def written(root: Path, draft: Finding | None) -> FindingResult:
    """The draft as printed, through the same door as `rodokmen write`."""
    assert draft is not None
    with store(root) as open_:
        return apply_finding(open_, parse_finding(draft.model_dump_json().encode()), CLAUDE, NOW)


def media(root: Path, id: str) -> MediaFile:
    with store(root) as open_:
        return open_.get_as(MediaFile, MediaId(id))


def attached(root: Path) -> tuple[str, ...]:
    with store(root) as open_:
        return tuple(str(m) for m in open_.get_as(Search, SearchId("hl-0001")).media)


def stored_media(root: Path) -> list[Path]:
    return sorted((root / "data" / "media").glob("*.json"))


def stored(root: Path, path: Path, kind: MediaKind = MediaKind.SCAN) -> MediaId:
    with store(root) as open_:
        return add_media(
            open_,
            path,
            kind,
            found=None,
            why=None,
            derived_from=None,
            region=None,
            publish=False,
            by=CLAUDE,
            now=NOW,
        )


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_crop_draft_is_written_and_attached_to_the_running_search(root: Path) -> None:
    set_current_search(root, SearchId("hl-0001"))
    src = scan(root / "pracovni" / "page.jpg", (4000, 3000))
    page = stored(root, src)

    out = run_crop(root, src, "k", "0,0,0.5,0.75", False)

    assert len(stored_media(root)) == 1  # drafts are only printed
    result = written(root, out.draft)
    assert list(result.created) == ["@crop_full", "@crop_web"]
    for id, path in zip(result.created.values(), ["zdroje/k.jpg", "vyrezy/k.jpg"], strict=True):
        record = media(root, id)
        assert (record.path, record.kind, record.sha256) == (path, MediaKind.CROP, sha(root / path))
        assert record.region == Region(x=0, y=0, width=2000, height=2250)
        assert (record.derived_from, record.origin, record.publish) == (page, None, False)
    assert attached(root) == (str(page), *result.created.values())  # `media add` attached the page itself
    assert out.note and f"v projektu jako {page}" in out.note


def test_without_a_stored_original_there_is_no_region(root: Path) -> None:
    out = run_crop(root, scan(root / "page.jpg"), "k", "0,0,0.5,0.5", False)

    result = written(root, out.draft)

    for id in result.created.values():
        assert (media(root, id).derived_from, media(root, id).region) == (None, None)
    assert out.note and "region" in out.note and "media add" in out.note
    assert out.files[0].region == Region(x=0, y=0, width=500, height=400)  # the command still says where it cut


def test_crop_of_the_whole_page_has_no_region(root: Path) -> None:
    out = run_crop(root, scan(root / "page.jpg"), "k", None, False)

    result = written(root, out.draft)

    assert [media(root, id).region for id in result.created.values()] == [None, None]


def test_region_of_a_rotated_scan_is_what_one_sees(root: Path) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # stored 800 x 400, looked at as 400 x 800
    image = Image.new("L", (800, 400), 255)
    ImageDraw.Draw(image).rectangle((0, 0, 399, 399), fill=0)
    image.save(root / "phone.jpg", exif=exif.tobytes())
    stored(root, root / "phone.jpg")

    out = run_crop(root, root / "phone.jpg", "k", "0,0.5,1,1", False)

    record = media(root, written(root, out.draft).created["@crop_full"])
    assert record.region == Region(x=0, y=400, width=400, height=400)


def test_from_an_id(root: Path) -> None:
    src = scan(root / "vyzkum" / "page.jpg")
    original = stored(root, src)

    crop = run_crop(root, src, "k", "0,0,0.5,0.5", False, str(original))
    frame = run_frame(root, src, "0,0,0.5,0.5", str(original))

    for out in (crop, frame):
        result = written(root, out.draft)
        assert {media(root, id).derived_from for id in result.created.values()} == {original}


def test_from_a_path_finds_the_stored_original(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = scan(root / "vyzkum" / "page.jpg")
    original = stored(root, src)

    out = run_crop(root / "vyzkum", src, "k", "0,0,0.5,0.5", False, "page.jpg")  # relative to the current folder

    result = written(root, out.draft)
    assert media(root, result.created["@crop_web"]).derived_from == original


@pytest.mark.parametrize(
    ("place", "words"), [("project", "media add"), ("cache", "mimo projekt")], ids=["not stored", "outside"]
)
def test_from_a_path_without_a_record(root: Path, tmp_path: Path, place: str, words: str) -> None:
    src = scan((root / "pracovni" if place == "project" else tmp_path / "cache") / "page.jpg")

    out = run_crop(root, src, "k", "0,0,0.5,0.5", False, str(src))

    assert out.note and words in out.note and "derived_from" in out.note
    assert media(root, written(root, out.draft).created["@crop_full"]).derived_from is None


@pytest.mark.parametrize(
    ("original", "code"), [("so-999999", "not_found"), ("so-1", "usage"), ("nothing.jpg", "usage")]
)
def test_bad_from_writes_no_picture(root: Path, original: str, code: str) -> None:
    src = scan(root / "page.jpg")

    for call in [
        lambda: run_crop(root, src, "k", None, False, original),
        lambda: run_frame(root, src, "0,0,1,1", original),
    ]:
        with pytest.raises(RodokmenError) as err:
            call()
        assert err.value.code == code
    assert not (root / "zdroje").exists() and not (root / "pracovni").exists()


def test_frame_draft(root: Path) -> None:
    src = scan(root / "vyrezy" / "k.jpg", (800, 400))
    cut = stored(root, src, MediaKind.CROP)
    set_current_search(root, SearchId("hl-0001"))

    out = run_frame(root, src, "0.25,0.25,0.75,0.75")

    result = written(root, out.draft)
    record = media(root, result.created["@frame"])
    assert (record.kind, record.path) == (MediaKind.FRAME, out.files[0].path.relative_to(root).as_posix())
    assert (record.derived_from, record.region) == (cut, Region(x=200, y=100, width=400, height=200))
    assert attached(root) == (result.created["@frame"],)


def records(root: Path) -> dict[str, MediaFile]:
    """The stored files by ID; no two may name one path, and the database has to stay sound."""
    with store(root) as open_:
        found = [m for m in open_.iter(EntityKind.MEDIA) if isinstance(m, MediaFile)]
    assert len({m.path for m in found}) == len(found)
    assert run_check_integrity(root).violations == ()
    return {str(m.id): m for m in found}


def assert_hashes_fit(root: Path) -> None:
    for record in records(root).values():
        path = root / record.path
        assert (record.sha256, record.size) == (sha(path), path.stat().st_size)


def again(root: Path, command: str, src: Path, box: str | None, original: str | None = None) -> ImagesOutput:
    if command == "crop":
        return run_crop(root, src, "k", box, False, original)
    return run_frame(root, src, box or "0,0,1,1", original)


@pytest.mark.parametrize("command", ["crop", "frame"])
def test_replacing_a_stored_file_updates_its_record(root: Path, command: str) -> None:
    src = scan(root / "vyzkum" / "page.jpg")
    old = written(root, again(root, command, src, "0,0,0.5,0.5").draft).created
    original = stored(root, src)

    out = again(root, command, src, "0,0,0.75,0.75", str(original))

    assert out.draft is not None and out.draft.drafts == ()
    assert [str(u.id) for u in out.draft.updates] == list(old.values())
    for id in old.values():
        assert out.note and f"v databázi jako {id}" in out.note and f"cituje {id}" in out.note
    result = written(root, out.draft)
    assert result.created == {}
    assert_hashes_fit(root)
    for id in old.values():
        record = records(root)[id]
        assert record.region == Region(x=0, y=0, width=750, height=600)
        assert record.derived_from == original


def test_replacing_without_box_or_from_drops_the_region_and_keeps_the_original(root: Path) -> None:
    src = scan(root / "vyzkum" / "page.jpg")
    original = stored(root, src)
    old = written(root, again(root, "crop", src, "0,0,0.5,0.5", str(original)).draft).created

    written(root, again(root, "crop", src, None).draft)

    assert_hashes_fit(root)
    assert [(records(root)[id].region, records(root)[id].derived_from) for id in old.values()] == [(None, original)] * 2


def edit(root: Path, id: str, **fields: JsonValue) -> None:
    written(root, Finding(updates=(Update(id=MediaId(id), set=fields),)))


def two_pages(root: Path) -> tuple[Path, Path]:
    return scan(root / "vyzkum" / "a.jpg", colour=60), scan(root / "vyzkum" / "b.jpg", colour=200)


@pytest.mark.parametrize("second_stored", [False, True])
def test_a_crop_from_another_scan_does_not_keep_the_old_original(root: Path, second_stored: bool) -> None:
    first, second = two_pages(root)
    page_a = stored(root, first)
    old = written(root, again(root, "crop", first, "0,0,0.5,0.5").draft).created
    page_b = stored(root, second) if second_stored else None

    out = again(root, "crop", second, "0,0,0.5,0.5")
    written(root, out.draft)

    assert out.note and f"Původní originál {page_a}" in out.note
    for id in old.values():
        record = records(root)[id]
        region = Region(x=0, y=0, width=500, height=400) if second_stored else None
        assert (record.derived_from, record.region) == (page_b, region)


@pytest.mark.parametrize("command", ["crop", "frame"])
def test_from_that_is_not_the_cut_picture_gets_no_region(root: Path, command: str) -> None:
    page = scan(root / "vyzkum" / "page.jpg", colour=60)
    cut = scan(root / "vyrezy" / "cut.jpg", (300, 200), colour=200)
    page_id, cut_id = stored(root, page), stored(root, cut, MediaKind.CROP)

    out = again(root, command, cut, "0,0,0.5,0.5", str(page_id))

    for id in written(root, out.draft).created.values():
        assert (media(root, id).derived_from, media(root, id).region) == (page_id, None)
    assert out.note and f"--from {cut_id}" in out.note and "region" in out.note


def test_replacing_with_a_from_that_is_not_the_cut_picture_drops_the_region(root: Path) -> None:
    first, second = two_pages(root)
    page_a = stored(root, first)
    old = written(root, again(root, "crop", first, "0,0,0.5,0.5").draft).created

    written(root, again(root, "crop", second, "0,0,0.5,0.5", str(page_a)).draft)

    assert_hashes_fit(root)
    assert [(records(root)[id].derived_from, records(root)[id].region) for id in old.values()] == [(page_a, None)] * 2


@pytest.mark.parametrize("command", ["crop", "frame"])
def test_a_stored_cut_picture_is_the_original_by_itself(root: Path, command: str) -> None:
    src = scan(root / "vyrezy" / "cut.jpg")
    cut_id = stored(root, src, MediaKind.CROP)

    out = again(root, command, src, "0,0,0.5,0.5")

    for id in written(root, out.draft).created.values():
        assert (media(root, id).derived_from, media(root, id).region) == (
            cut_id,
            Region(x=0, y=0, width=500, height=400),
        )
    assert out.note and f"v projektu jako {cut_id}" in out.note


@pytest.mark.parametrize("gone", [False, True], ids=["file there", "file missing"])
def test_a_photo_is_never_overwritten(root: Path, gone: bool) -> None:
    photo = scan(root / "vyrezy" / "k.jpg", colour=30)
    id = stored(root, photo, MediaKind.PHOTO)
    before = photo.read_bytes()
    if gone:
        photo.unlink()

    with pytest.raises(RodokmenError) as err:
        run_crop(root, scan(root / "page.jpg"), "k", None, False)

    assert err.value.code == "usage" and str(id) in err.value.message and err.value.hint
    assert not (root / "zdroje").exists()
    assert (not photo.exists()) if gone else photo.read_bytes() == before


KEPT: dict[str, JsonValue] = {
    "origin": "https://example.org/frame/1",
    "author": "Jan Testovský",
    "license": "CC0",
    "caption": "popisek",
    "found": "křest",
    "why": "doklad",
    "publish": True,
}


@pytest.mark.parametrize("same_source", [True, False])
def test_what_the_replaced_record_says_is_listed_and_the_source_bound_is_reset(root: Path, same_source: bool) -> None:
    first, second = two_pages(root)
    stored(root, first)
    old = written(root, again(root, "crop", first, "0,0,0.5,0.5").draft).created["@crop_full"]
    edit(root, old, **KEPT)

    out = again(root, "crop", first if same_source else second, "0,0,0.75,0.75")
    written(root, out.draft)

    record = records(root)[old]
    assert (record.author, record.license, record.caption, record.found, record.why) == (
        "Jan Testovský",
        "CC0",
        "popisek",
        "křest",
        "doklad",
    )
    assert out.note
    for text in ["author=Jan Testovský", "license=CC0", "caption=popisek", "found=křest", "why=doklad"]:
        assert text in out.note
    if same_source:
        assert (record.origin, record.publish) == (KEPT["origin"], True)
        assert "Vymazáno" not in out.note
    else:
        assert (record.origin, record.publish) == (None, False)
        assert f"Vymazáno (nejde ověřit, že je to tentýž snímek): origin={KEPT['origin']}, publish" in out.note


def test_content_already_stored_elsewhere_is_only_named(root: Path) -> None:
    src = scan(root / "page.jpg")
    first = written(root, again(root, "crop", src, "0,0,0.5,0.5").draft).created
    set_current_search(root, SearchId("hl-0001"))

    out = run_crop(root, src, "other", "0,0,0.5,0.5", False)

    assert out.draft is not None and out.draft.drafts == ()
    for id in first.values():
        assert out.note and f"stejný obsah už je jako {id} " in out.note
    written(root, out.draft)
    assert attached(root) == tuple(first.values())


def test_an_update_that_copies_another_record_is_said(root: Path) -> None:
    src = scan(root / "page.jpg")
    other = written(root, run_crop(root, src, "a", "0,0,0.5,0.5", False).draft).created["@crop_full"]
    old = written(root, again(root, "crop", src, "0,0,0.75,0.75").draft).created["@crop_full"]

    out = again(root, "crop", src, "0,0,0.5,0.5")

    assert out.note and f"{old} a {other} budou mít stejný obsah" in out.note


@pytest.mark.parametrize("by", ["id", "path"])
@pytest.mark.parametrize("command", ["crop", "frame"])
def test_from_naming_a_file_to_be_replaced_is_refused(root: Path, command: str, by: str) -> None:
    src = scan(root / "page.jpg")
    old = written(root, again(root, command, src, "0,0,0.5,0.5").draft).created
    id = next(iter(old.values()))
    target = root / media(root, id).path
    before = target.read_bytes()

    with pytest.raises(RodokmenError) as err:
        again(root, command, src, "0,0,0.75,0.75", id if by == "id" else str(target))

    assert err.value.code == "usage" and "--from" in err.value.message
    assert target.read_bytes() == before


def test_identical_content_takes_a_new_from_only_when_there_is_none(root: Path) -> None:
    src = scan(root / "vyzkum" / "page.jpg")
    old = written(root, again(root, "crop", src, "0,0,0.5,0.5").draft).created
    page = stored(root, src)

    out = again(root, "crop", src, "0,0,0.5,0.5", str(page))
    written(root, out.draft)

    for id in old.values():
        assert (records(root)[id].derived_from, records(root)[id].region) == (
            page,
            Region(x=0, y=0, width=500, height=400),
        )
    other = stored(root, scan(root / "vyzkum" / "other.jpg", colour=10))
    second = again(root, "crop", src, "0,0,0.5,0.5", str(other))
    assert second.draft is None
    assert second.note and "--from" in second.note and "nepoužil" in second.note


@pytest.mark.parametrize("command", ["crop", "frame"])
def test_identical_content_is_only_a_note(root: Path, command: str) -> None:
    src = scan(root / "page.jpg")
    old = written(root, again(root, command, src, "0,0,0.5,0.5").draft).created

    out = again(root, command, src, "0,0,0.5,0.5")

    assert out.draft is None
    for id in old.values():
        assert out.note and f"už je v projektu jako {id}" in out.note
    assert "POZOR" not in (out.note or "")


@pytest.mark.parametrize("box", ["0,0,0.5,0.5", "0,0,0.75,0.75"], ids=["identical", "replaced"])
def test_the_stored_file_joins_the_running_search_once(root: Path, box: str) -> None:
    src = scan(root / "page.jpg")
    old = written(root, again(root, "crop", src, "0,0,0.5,0.5").draft).created
    set_current_search(root, SearchId("hl-0001"))

    out = again(root, "crop", src, box)
    written(root, out.draft)

    assert attached(root) == tuple(old.values())
    second = again(root, "crop", src, box)  # already there: nothing to append
    assert second.draft is None


def test_a_new_file_beside_a_stored_one(root: Path) -> None:
    set_current_search(root, SearchId("hl-0001"))
    src = scan(root / "page.jpg")
    run_crop(root, src, "k", "0,0,0.5,0.5", False)
    full = stored(root, root / "zdroje" / "k.jpg", MediaKind.CROP)

    out = again(root, "crop", src, "0,0,0.75,0.75")
    result = written(root, out.draft)

    assert list(result.created) == ["@crop_web"]
    assert_hashes_fit(root)
    assert set(attached(root)) == {str(full), result.created["@crop_web"]}


def test_the_running_search_under_an_older_id_still_gets_the_files(root: Path) -> None:
    with store(root) as open_, open_.transaction() as tx:
        tx.add_redirect(IdRedirect(old=SearchId("hl-0009"), new=(SearchId("hl-0001"),)))
    set_current_search(root, SearchId("hl-0009"))

    out = run_crop(root, scan(root / "page.jpg"), "k", None, False)

    assert written(root, out.draft).created
    assert attached(root)


@pytest.mark.parametrize(("current", "note"), [(None, None), ("hl-0002", "hl-0002"), ("hl-0999", "hl-0999")])
def test_no_running_search_no_update(root: Path, current: str | None, note: str | None) -> None:
    if current:
        set_current_search(root, SearchId(current))

    out = run_crop(root, scan(root / "page.jpg"), "k", None, False)

    assert out.draft is not None and out.draft.updates == ()
    if note is None:
        assert out.note is None
    else:
        assert out.note and note in out.note and "neběží" in out.note
    assert written(root, out.draft).created


def test_damaged_current_search(root: Path) -> None:
    (root / CURRENT_PATH).parent.mkdir(exist_ok=True)
    (root / CURRENT_PATH).write_text("garbage\n", encoding="utf-8")

    out = run_crop(root, scan(root / "page.jpg"), "k", None, False)

    assert (root / "zdroje" / "k.jpg").is_file()
    assert out.note and f"smaž {CURRENT_PATH}" in out.note
    assert out.draft is not None and out.draft.updates == ()
    assert written(root, out.draft).created


def test_unreadable_database_keeps_the_pictures_but_makes_no_draft(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> Store:
        raise RodokmenError("lock_timeout", "Databáze je zamčená.", "zkus to znovu")

    monkeypatch.setattr(Store, "open", fail)

    out = run_crop(root, scan(root / "page.jpg"), "k", None, False)

    assert (root / "zdroje" / "k.jpg").is_file()
    assert out.draft is None  # it could make a second record of a stored file
    assert out.note and "Databáze je zamčená." in out.note and "spusť příkaz znovu" in out.note


@pytest.mark.parametrize("command", ["crop", "frame"])
def test_unreadable_database_refuses_to_overwrite(root: Path, command: str, monkeypatch: pytest.MonkeyPatch) -> None:
    src = scan(root / "page.jpg")
    target = again(root, command, src, "0,0,0.5,0.5").files[0].path
    photo = scan(target, colour=30).read_bytes()  # whatever it is: without the database nobody can tell

    def fail(*args: object, **kwargs: object) -> Store:
        raise RodokmenError("lock_timeout", "Databáze je zamčená.", "zkus to znovu")

    monkeypatch.setattr(Store, "open", fail)

    with pytest.raises(RodokmenError) as err:
        again(root, command, src, "0,0,0.75,0.75")

    assert "Databáze je zamčená." in err.value.message and err.value.hint
    assert target.read_bytes() == photo


def dependants(root: Path, ids: dict[str, str]) -> set[tuple[object, object]]:
    found = records(root)
    return {(found[id].derived_from, found[id].region) for id in ids.values()}


@pytest.mark.parametrize("command", ["crop", "frame"])
def test_a_corrected_crop_frees_what_was_cut_from_it(root: Path, command: str) -> None:
    page = scan(root / "vyzkum" / "page.jpg")
    stored(root, page)
    k = written(root, run_crop(root, page, "k", "0,0,0.5,0.5", False).draft).created
    cut = root / "vyrezy" / "k.jpg"
    if command == "crop":
        inside = written(root, run_crop(root, cut, "k2", "0,0,0.5,0.5", False).draft).created
    else:
        inside = written(root, run_frame(root, cut, "0,0,0.5,0.5").draft).created
    assert {str(origin) for origin, _ in dependants(root, inside)} == {k["@crop_web"]}

    out = run_crop(root, page, "k", "0,0,0.75,0.75", False)
    written(root, out.draft)

    assert_hashes_fit(root)
    assert dependants(root, inside) == {(None, None)}
    for id in inside.values():
        assert out.note and f"{id}: derived_from a region zrušeny" in out.note


def test_a_crop_taken_again_from_its_own_crop_leaves_no_loop(root: Path) -> None:
    page = scan(root / "vyzkum" / "page.jpg")
    stored(root, page)
    k = written(root, run_crop(root, page, "k", "0,0,0.5,0.5", False).draft).created
    k2 = written(root, run_crop(root, root / "vyrezy" / "k.jpg", "k2", "0,0,0.5,0.5", False).draft).created

    out = run_crop(root, root / "vyrezy" / "k2.jpg", "k", "0,0,0.5,0.5", False)
    written(root, out.draft)

    assert_hashes_fit(root)
    assert dependants(root, k2) == {(None, None)}
    assert {str(origin) for origin, _ in dependants(root, k)} == {k2["@crop_web"]}


def test_a_dropped_from_is_said_when_the_content_is_stored_under_another_key(root: Path) -> None:
    src = scan(root / "page.jpg")
    written(root, run_crop(root, src, "k", "0,0,0.5,0.5", False).draft)
    page = stored(root, src)

    out = run_crop(root, src, "other", "0,0,0.5,0.5", False, str(page))

    assert out.draft is None
    assert out.note and f"--from {page} se nepoužil" in out.note


def test_database_that_stops_answering_after_the_pictures(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_current_search(root, SearchId("hl-0001"))
    real = Store.open
    calls: list[int] = []

    def once(*args: Any, **kwargs: Any) -> Store:
        calls.append(1)
        if len(calls) > 1:
            raise RodokmenError("lock_timeout", "Databáze je zamčená.", "zkus to znovu")
        return real(*args, **kwargs)

    monkeypatch.setattr(Store, "open", once)

    out = run_crop(root, scan(root / "page.jpg"), "k", None, False)

    assert out.draft is not None and len(out.draft.drafts) == 2 and out.draft.updates == ()
    assert out.note and "nepřidává soubory k hledání" in out.note and "Databáze je zamčená." in out.note


def test_files_that_lead_outside_the_project_have_no_draft(root: Path, tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (root / "zdroje").symlink_to(tmp_path / "elsewhere")

    out = run_crop(root, scan(root / "page.jpg"), "k", None, False)

    assert out.draft is None
    assert out.note and "mimo projekt" in out.note
    assert (tmp_path / "elsewhere" / "k.jpg").is_file()


def test_other_commands_have_no_draft(root: Path) -> None:
    assert run_overview(root, scan(root / "page.jpg"), None).draft is None


def test_media_concept_takes_origin_and_a_local_key(root: Path) -> None:
    whole = scan(root / "vyzkum" / "a.jpg")
    part = scan(root / "vyzkum" / "b.jpg", (10, 10))
    drafts = (
        media_concept(root, whole, kind=MediaKind.SCAN, origin="https://example.org/1", key="@scan"),
        media_concept(root, part, kind=MediaKind.CROP, derived_from="@scan", key="@part"),
    )

    result = written(root, Finding(drafts=drafts))

    assert drafts[0].kind is EntityKind.MEDIA
    assert media(root, result.created["@scan"]).origin == "https://example.org/1"
    assert str(media(root, result.created["@part"]).derived_from) == result.created["@scan"]


def test_cli_from_and_text(cli: Callable[[list[str]], Result], root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(root)
    original = stored(root, scan(root / "page.jpg"))

    for args in [["crop", "page.jpg", "k"], ["frame", "page.jpg", "--box", "0,0,1,1"]]:
        result = cli(["image", *args, "--from", str(original)])
        assert result.exit_code == 0, result.stdout
        draft = json.loads(result.stdout)["draft"]
        assert {d["data"]["derived_from"] for d in draft["drafts"]} == {str(original)}

    text = cli(["--text", "image", "crop", "page.jpg", "k2"])
    line = next(line for line in text.stdout.splitlines() if line.startswith("Nález pro"))
    assert parse_finding(line.partition(": ")[2].encode()).drafts
