from pathlib import Path, PurePosixPath

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.kinds import EntityKind
from rodokmen.storage.layout import ID_REDIRECTS, OLD_URLS, entity_path, iter_entity_files, parse_entity_path
from tests.rights import can_be_denied


def test_entity_path_round_trip() -> None:
    p = entity_path(EntityKind.PARENT_CHILD, "vz-000001")
    assert str(p) == "data/parent_child/vz-000001.json"
    assert parse_entity_path(p) == (EntityKind.PARENT_CHILD, "vz-000001")
    assert parse_entity_path(PurePosixPath("data/person/.os-0001.json.tmp")) is None
    assert parse_entity_path(PurePosixPath("data/person/.os-0001.json")) is None
    assert parse_entity_path(PurePosixPath("data/old_urls.json")) is None
    assert parse_entity_path(PurePosixPath("data/unknown/x.json")) is None
    assert parse_entity_path(PurePosixPath("other/person/os-0001.json")) is None


def test_list_files() -> None:
    assert str(OLD_URLS) == "data/old_urls.json"
    assert str(ID_REDIRECTS) == "data/id_redirects.json"


def test_iter_entity_files_sorted_and_filtered(tmp_path: Path) -> None:
    for rel in ("data/person/os-0002.json", "data/person/os-0001.json", "data/place/mi-0001.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("{}")
    (tmp_path / "data/person/.os-0003.json.tmp").write_text("{}")
    (tmp_path / "data/old_urls.json").write_text("[]")
    assert [str(p) for p in iter_entity_files(tmp_path)] == [
        "data/person/os-0001.json",
        "data/person/os-0002.json",
        "data/place/mi-0001.json",
    ]


def test_iter_entity_files_without_data_dir(tmp_path: Path) -> None:
    assert list(iter_entity_files(tmp_path)) == []


def _touch(root: Path, *rels: str) -> None:
    for rel in rels:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("{}")


def test_entity_files_in_numeric_order(tmp_path: Path) -> None:
    """An ID that outgrew its width still sorts by number; a site text has no number."""
    _touch(tmp_path, "data/person/os-10000.json", "data/person/os-2000.json", "data/site_text/intro.json")
    assert [p.stem for p in iter_entity_files(tmp_path)] == ["os-2000", "os-10000", "intro"]


@pytest.mark.parametrize("rel", ["data", "data/loop", "data/person/loop"])
def test_symlink_loop_is_reported(tmp_path: Path, rel: str) -> None:
    """A folder skipped silently would look like deleted entities."""
    if rel != "data":
        _touch(tmp_path, "data/person/os-0001.json")
    (tmp_path / rel).symlink_to(tmp_path / rel)
    with pytest.raises(RodokmenError) as e:
        list(iter_entity_files(tmp_path))
    assert e.value.code == "storage_unreadable"
    assert f"{rel} nejde" in e.value.message


def test_folder_without_rights_is_reported(tmp_path: Path) -> None:
    if not can_be_denied():
        pytest.skip("this user reads any folder")
    _touch(tmp_path, "data/person/os-0001.json")
    folder = tmp_path / "data/person"
    folder.chmod(0)
    try:
        with pytest.raises(RodokmenError) as e:
            list(iter_entity_files(tmp_path))
    finally:
        folder.chmod(0o755)
    assert e.value.code == "storage_unreadable"
    assert "data/person" in e.value.message


def test_dangling_symlink_is_not_an_error(tmp_path: Path) -> None:
    _touch(tmp_path, "data/person/os-0001.json")
    (tmp_path / "data/person/gone").symlink_to(tmp_path / "nowhere")
    (tmp_path / "data/gone").symlink_to(tmp_path / "nowhere")
    assert [p.stem for p in iter_entity_files(tmp_path)] == ["os-0001"]
