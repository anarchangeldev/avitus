from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.config import ProjectConfig, SiteConfig
from rodokmen.project import DATA_FORMAT, init_project, load_project, set_site_title


def _write(tmp_path: Path, text: str) -> None:
    (tmp_path / "rodokmen.toml").write_text(text, encoding="utf-8")


def test_newer_format_refused(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = 2\nname = "T"\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "data_format_mismatch" and "aktualizuj" in (e.value.hint or "")


def test_older_format_hints_migrate(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = 0\nname = "T"\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "data_format_mismatch"
    assert e.value.hint == "rodokmen migrate"


def test_format_check_can_be_skipped(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = 0\nname = "T"\n')
    assert load_project(tmp_path, check_format=False).config.data_format == 0


def test_missing_format_is_invalid(tmp_path: Path) -> None:
    _write(tmp_path, 'name = "T"\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "config_invalid"


def test_current_format_constant(tmp_path: Path) -> None:
    assert DATA_FORMAT == 1
    init_project(tmp_path, "T")
    assert load_project(tmp_path).config.data_format == DATA_FORMAT


def test_full_site_config(tmp_path: Path) -> None:
    _write(
        tmp_path,
        'data_format = 1\nname = "T"\nroot_person = "os-0001"\nmedia_limit_gb = 5\n'
        '[site]\ntitle = "Web"\n[site.contact]\nname = "N"\n',
    )
    cfg = load_project(tmp_path).config
    assert isinstance(cfg, ProjectConfig) and isinstance(cfg.site, SiteConfig)
    assert cfg.root_person == "os-0001" and cfg.media_limit_gb == 5


def test_retired_story_section_is_ignored(tmp_path: Path) -> None:
    head, tail = 'data_format = 1\nname = "T"\n[site]\ntitle = "Web"\n', '[site.contact]\nname = "N"\n'
    _write(tmp_path, head + tail)
    without = load_project(tmp_path).config
    _write(tmp_path, f'{head}[site.story]\nfamily = "os-0002"\nmenu_label = "Rod"\nbutton_label = "Číst"\n{tail}')
    assert load_project(tmp_path).config == without
    set_site_title(tmp_path, "Jiný")  # a change of the file leaves the section alone
    site = load_project(tmp_path).config.site
    assert site is not None and site.title == "Jiný"
    assert "[site.story]" in (tmp_path / "rodokmen.toml").read_text(encoding="utf-8")


def test_bad_root_person_is_invalid(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = 1\nname = "T"\nroot_person = "xx-1"\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "config_invalid"


def test_newer_format_with_unknown_key_is_mismatch(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = 2\nname = "T"\nbrand_new = 1\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "data_format_mismatch" and "aktualizuj" in (e.value.hint or "")


def test_older_format_with_unknown_key_is_mismatch(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = 0\nname = "T"\nold_key = 1\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "data_format_mismatch" and e.value.hint == "rodokmen migrate"


def test_skipped_check_still_validates_strictly(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = 0\nname = "T"\nold_key = 1\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path, check_format=False)
    assert e.value.code == "config_invalid"


def test_non_integer_format_is_invalid(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = "1"\nname = "T"\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "config_invalid"


def test_missing_format_hint_names_the_line(tmp_path: Path) -> None:
    """A plan-1 rodokmen.toml has no data_format; the hint says exactly what to add."""
    _write(tmp_path, 'name = "T"\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.code == "config_invalid"
    assert e.value.hint == f"přidej `data_format = 1` jako první řádek {tmp_path.resolve() / 'rodokmen.toml'}"


def test_non_integer_format_hint_stays_generic(tmp_path: Path) -> None:
    _write(tmp_path, 'data_format = "1"\nname = "T"\n')
    with pytest.raises(RodokmenError) as e:
        load_project(tmp_path)
    assert e.value.hint == f"oprav {tmp_path.resolve() / 'rodokmen.toml'}"
