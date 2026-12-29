from pathlib import Path

from rodokmen.site.bundle import drop_finder_files


def test_files_of_finder_do_not_go_out(tmp_path: Path) -> None:
    (tmp_path / "osoba").mkdir()
    for name in (".DS_Store", "osoba/.DS_Store", "osoba/index.html"):
        (tmp_path / name).write_bytes(b"x")

    assert drop_finder_files(tmp_path)
    assert not drop_finder_files(tmp_path)
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["index.html"]
