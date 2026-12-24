"""Files and notes with a restriction: neither edition of the website says anything of them."""

from datetime import date
from pathlib import Path

import pytest

from rodokmen.model.common import MediaFile
from rodokmen.model.enums import Restriction
from rodokmen.model.family import Note, SiteText
from rodokmen.model.kinds import Entity
from rodokmen.site.build import build_both
from rodokmen.site.media import MediaProblems, prepare_media
from rodokmen.site.model import Edition
from tests.site.project import sampled, site_project
from tests.site.sample import sample_entities

RELEASE = "20261222T181800Z"
WITHHELD = (Restriction.CONFIDENTIAL, Restriction.PRIVACY)
FRONT = "Před dílnou"  # so-000001
MILL = "platili nájem"  # po-0001


def said(folder: Path, *changed: Entity) -> dict[Edition, str]:
    built = build_both(site_project(folder / "p", *changed), RELEASE, date(2026, 12, 22))
    texts: dict[Edition, str] = {}
    for edition, build in built.editions.items():
        assert build.data is not None, build.problems
        personal = "".join(p.model_dump_json() for p in build.personal.values())
        texts[edition] = build.data.model_dump_json() + personal + "".join(sorted(build.media))
    return texts


def test_the_sample_says_both(tmp_path: Path) -> None:
    full = said(tmp_path)[Edition.VSE]
    assert FRONT in full and "so-000001" in full and MILL in full


@pytest.mark.parametrize("restriction", WITHHELD)
def test_restricted_file_is_in_no_edition(tmp_path: Path, restriction: Restriction) -> None:
    file = sampled(MediaFile, "so-000001", restriction=restriction)
    assert file.publish
    for text in said(tmp_path, file).values():
        assert FRONT not in text and "so-000001" not in text


def test_what_was_cut_out_of_a_restricted_file_is_restricted_too(tmp_path: Path) -> None:
    whole = sampled(MediaFile, "so-000005", restriction=Restriction.CONFIDENTIAL)
    cut = sampled(MediaFile, "so-000001", derived_from="so-000005")
    for text in said(tmp_path, whole, cut).values():
        assert FRONT not in text and "so-000001" not in text


def test_restricted_picture_of_the_home_page_is_left_out(tmp_path: Path) -> None:

    intro = next(e for e in sample_entities() if isinstance(e, SiteText) and e.media is not None)
    assert intro.media is not None
    file = sampled(MediaFile, str(intro.media), restriction=Restriction.CONFIDENTIAL)
    assert str(file.id) not in said(tmp_path, file)[Edition.VSE]


def test_restricted_file_cannot_be_prepared(tmp_path: Path) -> None:
    """The last lock: also when somebody asks for it by mistake."""
    file = sampled(MediaFile, "so-000001", restriction=Restriction.CONFIDENTIAL)
    project = site_project(tmp_path / "p", file)
    with pytest.raises(MediaProblems) as caught:
        prepare_media(project, [file], tmp_path / "out")
    assert [p.rule for p in caught.value.problems] == ["media_restricted"]
    assert not list((tmp_path / "out").glob("*"))


@pytest.mark.parametrize("restriction", WITHHELD)
def test_restricted_note_is_in_no_edition(tmp_path: Path, restriction: Restriction) -> None:
    note = sampled(Note, "po-0001", restriction=restriction)
    assert note.public
    for text in said(tmp_path, note).values():
        assert MILL not in text


def test_locked_says_nothing_about_the_website(tmp_path: Path) -> None:
    file = sampled(MediaFile, "so-000001", restriction=Restriction.LOCKED)
    note = sampled(Note, "po-0001", restriction=Restriction.LOCKED)
    full = said(tmp_path, file, note)[Edition.VSE]
    assert FRONT in full and MILL in full
