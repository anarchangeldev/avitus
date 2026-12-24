"""The whole website of the sample, made by the export, as data; the build itself is in `test_bundle`."""

from datetime import date
from pathlib import Path

import pytest

from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import NameFact, NameValue
from rodokmen.model.ids import MediaId
from rodokmen.model.lists import Ledger
from rodokmen.model.values import PersonName
from rodokmen.site import build
from rodokmen.site.build import build_both, build_site
from rodokmen.site.exceptions import EXCEPTIONS_FILE, exception_block
from rodokmen.site.model import Edition
from rodokmen.site.release import media_folder
from rodokmen.storage.lists import write_ledger
from tests.site.family import PEOPLE, pid
from tests.site.project import TODAY, note, sampled, site_project
from tests.site.sample import sample_site

LIVING_IN_STORY = ("living_text", "za-0001")  # the root remembers the mill
RELEASE = "20261222T181800Z"


@pytest.mark.parametrize("edition", list(Edition))
def test_sample_makes_a_clean_release(tmp_path: Path, edition: Edition) -> None:
    project = site_project(tmp_path)
    write_ledger(tmp_path, Ledger(baseline=date(2026, 12, 1)))
    made = build_site(project, edition, RELEASE, TODAY)
    assert made.problems == () and [(p.rule, p.entity) for p in made.review] == [LIVING_IN_STORY]
    assert made.data is not None
    expected = sample_site(edition)
    assert made.data.ancestors == expected.ancestors
    assert [p.id for p in made.data.persons] == [p.id for p in expected.persons]
    assert made.data.news and made.keys
    assert (made.data.release, made.data.built) == (RELEASE, TODAY)
    assert set(made.personal) == {"vychozi", *(a.id for a in made.accounts)}


def test_first_release_has_no_news(tmp_path: Path) -> None:
    made = build_site(site_project(tmp_path), Edition.VSE, RELEASE, TODAY)
    assert made.data is not None and made.data.news == ()


def test_overview_says_nothing_of_the_living(tmp_path: Path) -> None:
    made = build_site(site_project(tmp_path), Edition.PREHLED, RELEASE, TODAY)
    assert made.data is not None
    text = made.data.model_dump_json()
    dead = {who.name for who in PEOPLE.values() if not who.private}
    for n, who in PEOPLE.items():
        if who.private:
            assert pid(n) not in text
            assert who.name in dead or who.name not in text
    assert made.media == frozenset() and not media_folder(tmp_path).exists()


def test_pictures_of_the_pages_are_prepared(tmp_path: Path) -> None:
    made = build_site(site_project(tmp_path), Edition.VSE, RELEASE, TODAY)
    assert made.data is not None
    assert {p.name for p in media_folder(tmp_path).iterdir()} == made.media
    urls = {url for m in made.data.media for url in (m.url, m.thumb) if url is not None}
    assert urls == {f"/media/{name}" for name in made.media}
    assert [m.side for m in made.data.media][:2] == ["front", "back"]


def test_picture_no_page_shows_stays_here(tmp_path: Path) -> None:
    unused = sampled(MediaFile, MediaId("so-000005"), publish=True)
    made = build_site(site_project(tmp_path, unused), Edition.VSE, RELEASE, TODAY)
    assert made.problems == () and [(p.rule, p.entity) for p in made.review] == [
        ("media_unused", "so-000005"),
        LIVING_IN_STORY,
    ]
    assert not [name for name in made.media if name.startswith(unused.sha256)]


def test_missing_picture_does_not_hide_other_findings(tmp_path: Path) -> None:
    project = site_project(tmp_path, note("Eva Nováková, 1983"))
    (tmp_path / "dokumenty/foto/dilna-lic.png").unlink()
    made = build_site(project, Edition.VSE, RELEASE, TODAY)
    assert made.data is None
    assert {(p.rule, p.entity) for p in made.problems} == {("detail", "po-0001"), ("media_missing", "so-000001")}


def test_scan_kept_elsewhere_is_left_out_and_said(tmp_path: Path) -> None:
    """A clone without the scans that are not in git still makes the website."""
    scan = sampled(MediaFile, MediaId("so-000003"), disk_only=True, origin="https://archiv.example/d/1/2")
    project = site_project(tmp_path, scan)
    (tmp_path / scan.path).unlink()
    made = build_site(project, Edition.VSE, RELEASE, TODAY)
    assert made.problems == () and made.data is not None
    assert scan.id not in made.data.model_dump_json()
    assert [p.entity for p in made.review if p.rule == "media_elsewhere"] == [scan.id]
    assert not [p for p in made.review if p.rule == "media_unused"]


def test_people_nobody_can_look_for_are_listed(tmp_path: Path) -> None:
    name = sampled(NameFact, "tv-000020", value=NameValue(name=PersonName(given="Eva")))
    made = build_both(site_project(tmp_path, name, note("Pekla Eva.")), RELEASE, TODAY)
    assert made.problems == ()
    [nameless] = [p for p in made.review if p.rule == "nameless"]
    assert "os-0020" in nameless.message and "Eva" not in nameless.message
    assert ("lone_name", "po-0001") in {(p.rule, p.entity) for p in made.review}


def test_caption_is_searched(tmp_path: Path) -> None:
    picture = sampled(MediaFile, MediaId("so-000001"), caption="Eva Nováková, 1987")
    made = build_site(site_project(tmp_path, picture), Edition.VSE, RELEASE, TODAY)
    assert [(p.rule, p.entity, p.field) for p in made.problems] == [("detail", "so-000001", "caption")]


def test_finding_of_both_editions_is_said_once_with_a_ready_exception(tmp_path: Path) -> None:
    project = site_project(tmp_path, note("Eva Nováková, 1983"))
    found = build_both(project, RELEASE, TODAY).problems
    assert len({(p.entity, p.field, p.rule) for p in found}) == len(found)
    [detail] = [p for p in found if p.rule == "detail"]
    block = exception_block("po-0001", detail.field, "detail", "Eva Nováková, 1983")
    assert detail.hint.endswith(block)
    (tmp_path / EXCEPTIONS_FILE).write_text(block.replace('reason = ""', 'reason = "jiná Eva"'), encoding="utf-8")
    full = build_site(project, Edition.VSE, RELEASE, TODAY)
    assert full.problems == () and "Eva Nováková, 1983" in "".join(full.excused)


def test_refused_edition_is_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The validator of the data is the last to see them; what it refuses must not end as an unexpected error."""
    project = site_project(tmp_path)
    full = build_site(project, Edition.VSE, RELEASE, TODAY)
    assert full.data is not None
    persons = full.data.persons
    monkeypatch.setattr(build, "person_pages", lambda _ctx: persons)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    made = build_site(project, Edition.PREHLED, RELEASE, TODAY)
    assert made.data is None and {p.rule for p in made.problems} == {"edition"}


def test_dates_of_the_dead_next_to_a_living_person_pass_the_check(tmp_path: Path) -> None:
    """In the database there is no date, only the mark; the page has the years."""
    project = site_project(tmp_path, note("Mlynář ({os-0004:roky}), děda {os-0001|Honzíka}."))
    made = build_site(project, Edition.VSE, RELEASE, TODAY)
    assert made.problems == ()
    assert [text for text in made.excused if "1920" in text]
