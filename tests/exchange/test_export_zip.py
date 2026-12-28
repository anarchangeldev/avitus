"""The generic GEDCOM export with its pictures: a ZIP with `rodokmen.ged` and `media/` (plan 7, task 15)."""

import json
import re
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import Result

from rodokmen.exchange.export import media as export_media
from rodokmen.exchange.export.build import build_export
from rodokmen.exchange.export.media import write_zip
from rodokmen.exchange.export.options import ExportOptions
from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.project import load_project
from tests.exchange import export_project as fx
from tests.exchange.test_export import TODAY, error
from tests.project import open_store

type Cli = Callable[[list[str]], Result]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = fx.export_project(tmp_path / "p").root
    monkeypatch.chdir(path)
    return path


def test_cli_writes_a_zip(cli: Cli, root: Path) -> None:
    r = cli(["export", "gedcom"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    target = root / "pracovni" / "rodokmen.zip"
    assert out["out"] == target.resolve().as_posix() and out["media"] == 2
    assert out["missing"] == ["media/obrazek-7.jpg"]
    assert out["warnings"][0] == "Obrázky, které na disku chybí, jsem vynechal: so-000007."
    with zipfile.ZipFile(target) as z:
        # nothing hidden, and no name that could tell who is in the picture
        assert sorted(z.namelist()) == ["media/so-000001.jpg", "media/so-000005.jpg", "rodokmen.ged"]
        text = z.read("rodokmen.ged").decode()
        assert z.read("media/so-000005.jpg") == fx.JPEG
    assert text.startswith("0 HEAD\n") and "TAJ" not in text
    assert set(re.findall(r"FILE (.*)", text)) == {"media/so-000001.jpg", "media/so-000005.jpg"}
    assert [p.name for p in target.parent.iterdir()] == ["rodokmen.zip"]


def test_zip_is_the_same_every_time_and_needs_overwrite(cli: Cli, root: Path) -> None:
    args = ["export", "gedcom", "--out", "x.zip"]
    assert cli(args).exit_code == 0
    first = (root / "x.zip").read_bytes()
    assert error(cli(args)) == "file_exists"
    (root / "media/obrazek-5.jpg").touch()
    assert cli([*args, "--overwrite"]).exit_code == 0
    assert (root / "x.zip").read_bytes() == first


def test_only_the_ged_on_request(cli: Cli, root: Path) -> None:
    r = cli(["export", "gedcom", "--out", "x.ged"])
    assert r.exit_code == 0, r.stdout
    assert "samotné obrázky u něj nejsou" in json.loads(r.stdout)["warnings"][-1]
    assert (root / "x.ged").read_bytes().startswith(b"0 HEAD\n")
    r = cli(["export", "gedcom", "--no-media"])
    assert Path(json.loads(r.stdout)["out"]) == root / "pracovni/rodokmen.ged"
    assert error(cli(["export", "gedcom", "--no-media", "--out", "x.zip"])) == "usage"


@pytest.mark.parametrize("version", list(GedcomVersion))
def test_file_lost_while_exporting_leaves_no_reference(root: Path, version: GedcomVersion) -> None:
    opts = ExportOptions(today=TODAY, version=version)
    with open_store(load_project(root)) as store:
        build = build_export(store, opts)
    (root / "media/obrazek-1.jpg").unlink()
    result = write_zip(build, root / "x.zip")
    assert result.missing == ("media/obrazek-1.jpg", "media/obrazek-7.jpg") and result.media_count == 1
    with zipfile.ZipFile(root / "x.zip") as z:
        data = z.read("rodokmen.ged")
        assert sorted(z.namelist()) == ["media/so-000005.jpg", "rodokmen.ged"]
    text = data.decode()
    assert "so-000001" not in text and "@O1@" not in text and "so-000005" in text
    assert parse(data).warnings == ()


def test_failed_zip_leaves_the_old_one(root: Path, monkeypatch: pytest.MonkeyPatch, cli: Cli) -> None:
    (root / "x.zip").write_bytes(b"stary")

    def fail(*_: object, **__: object) -> None:
        raise OSError("disk")

    monkeypatch.setattr("shutil.copyfileobj", fail)
    assert error(cli(["export", "gedcom", "--out", "x.zip", "--overwrite"])) == "cannot_write"
    assert (root / "x.zip").read_bytes() == b"stary"
    assert [p.name for p in root.iterdir() if p.name.endswith(".tmp")] == []


def do_nothing(*_: object, **__: object) -> None: ...


def test_leftover_of_a_killed_zip_is_named_and_kept(root: Path, monkeypatch: pytest.MonkeyPatch, cli: Cli) -> None:
    with monkeypatch.context() as m:
        m.setattr("shutil.rmtree", do_nothing)
        assert cli(["export", "gedcom", "--out", "x.zip"]).exit_code == 0
    (left,) = [p for p in root.iterdir() if p.name.startswith(".x.zip.")]
    r = cli(["export", "gedcom", "--out", "x.zip", "--overwrite"])
    assert str(left) in json.loads(r.stdout)["warnings"][-1] and (left / "media/so-000001.jpg").exists()


def test_unfinished_zip_is_inside_the_folder_a_leftover_names(
    root: Path, monkeypatch: pytest.MonkeyPatch, cli: Cli
) -> None:
    """A kill leaves everything as it is just then, so nothing may lie beside the staging folder."""
    beside: list[str] = []
    real = export_media.full_sync

    def fsync(fd: int) -> None:
        beside.extend(p.name for p in root.iterdir() if p.name.startswith(".x.zip."))
        real(fd)

    monkeypatch.setattr(export_media, "full_sync", fsync)
    assert cli(["export", "gedcom", "--out", "x.zip"]).exit_code == 0
    assert beside and all(name.startswith(".x.zip.export-") for name in beside)


def test_pictures_go_out_without_metadata(cli: Cli, root: Path) -> None:
    exif = Image.Exif()
    exif.get_ifd(0x8825)[2] = (50.0, 5.0, 0.0)
    original = root / "media/obrazek-1.jpg"
    Image.new("RGB", (16, 16), "green").save(original, "JPEG", exif=exif, comment=b"TAJ-misto")
    before = original.read_bytes()
    (root / "media/obrazek-5.jpg").write_bytes(b"not a picture")
    out = json.loads(cli(["export", "gedcom"]).stdout)
    assert out["media"] == 1 and original.read_bytes() == before
    assert any(w.startswith("media/obrazek-5.jpg jsem vynechal") for w in out["warnings"])
    with zipfile.ZipFile(out["out"]) as z:
        assert b"TAJ" not in z.read("media/so-000001.jpg")
        assert "so-000005" not in z.read("rodokmen.ged").decode()
