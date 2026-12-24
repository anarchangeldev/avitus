"""Lists of scans in a README that wait to be stored, on invented books."""

import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import Agent, MediaId
from rodokmen.model.kinds import EntityKind
from rodokmen.project import load_project
from rodokmen.storage.store import Store
from rodokmen.write.media_list import plan_listed, store_listed
from tests.project import make_project, open_store

NOW = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
FOLDER = "vyzkum/2026-01-02_lhota"
HEAD = "# Lhota\n- `lhota03_sn001_a.jpg`: mimo seznam\n\n## Čeká na registraci (jen na disku)\n\n"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    make_project(tmp_path)
    (tmp_path / FOLDER).mkdir(parents=True)
    with open_store(load_project(tmp_path)) as store:
        yield store


def files(store: Store, *names: str) -> None:
    for name in names:
        (store.root / FOLDER / name).write_bytes(name.encode())


def readme(store: Store, text: str, head: str = HEAD) -> Path:
    path = store.root / FOLDER / "README.md"
    path.write_text(head + text, encoding="utf-8")
    return path


def planned(store: Store, text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    plan = plan_listed(store, [readme(store, text)])
    return [(Path(s.path).name, s.origin, s.found) for s in plan.scans], [f"{s.what}: {s.why}" for s in plan.skipped]


def test_numbers_of_scans_under_an_address_for_all(store: Store) -> None:
    files(store, "lhota03_sn001_a.jpg", "lhota03_sn046_a.jpg", "lhota03_sn046_b.png", "lhota03_sn460_a.jpg")
    files(store, "dolnilhota03_sn046_a.jpg")
    text = "Adresa snímku je `https://archiv.example/d/ID/SNÍMEK`.\n\n- **Lhota 03** (12): 46, 47, otevřeno omylem\n"
    scans, skipped = planned(store, text)
    link = "https://archiv.example/d/12/46"
    assert scans == [
        ("lhota03_sn046_a.jpg", link, "Lhota 03, sn. 46"),
        ("lhota03_sn046_b.png", link, "Lhota 03, sn. 46"),
    ]
    assert len(skipped) == 1 and "sn. 47" in skipped[0]


def test_a_range_of_scans(store: Store) -> None:
    files(store, *(f"lhota03_sn{n:03d}.jpg" for n in range(5, 10)))
    text = "Adresa: `https://archiv.example/d/ID/SNÍMEK`\n- **Lhota 03** (12): 6–8\n"
    assert [name for name, _, _ in planned(store, text)[0]] == [f"lhota03_sn{n:03d}.jpg" for n in (6, 7, 8)]


def test_patterns_of_names_with_a_link_to_one_scan(store: Store) -> None:
    files(store, "lhota03_sn046_a.jpg", "lhota03_sn047_a.jpg", "lhota03_popis.jpg")
    text = (
        "- Lhota 03, popis knihy, https://archiv.example/kniha/12: `lhota03_popis.jpg`\n"
        "- Lhota 03, sn. 46, 47, https://archiv.example/d/12/46 (číslo na konci je snímek): `lhota03_sn046_*`, "
        "`lhota03_sn047_a.jpg`, `lhota03_sn048_*`\n"
    )
    scans, skipped = planned(store, text)
    assert scans == [
        ("lhota03_popis.jpg", "https://archiv.example/kniha/12", "Lhota 03, popis knihy"),
        ("lhota03_sn046_a.jpg", "https://archiv.example/d/12/46", "Lhota 03, sn. 46"),
        ("lhota03_sn047_a.jpg", "https://archiv.example/d/12/47", "Lhota 03, sn. 47"),
    ]
    assert len(skipped) == 1 and "lhota03_sn048_*" in skipped[0]


def test_a_link_to_the_whole_book_is_kept(store: Store) -> None:
    """Its last number is the book, not a scan."""
    files(store, "lhota03_sn046_a.jpg")
    scans, _ = planned(store, "- Lhota 03, https://archiv.example/kniha/12: `lhota03_*`\n")
    assert [origin for _, origin, _ in scans] == ["https://archiv.example/kniha/12"]


def test_what_cannot_be_stored_is_said(store: Store) -> None:
    files(store, "seznam.jpg")
    scans, skipped = planned(store, "- Seznam knih: `seznam.jpg`\n")
    assert scans == [] and len(skipped) == 1 and "odkaz" in skipped[0]


def test_a_list_ends_with_its_section(store: Store) -> None:
    files(store, "a_sn1.jpg", "b_sn1.jpg")
    text = "- A, https://archiv.example/d/1/1: `a_sn1.jpg`\n\n## Dál\n- B, https://archiv.example/d/2/1: `b_sn1.jpg`\n"
    assert [name for name, _, _ in planned(store, text)[0]] == ["a_sn1.jpg"]


def test_a_readme_without_a_list_is_refused(store: Store) -> None:
    with pytest.raises(RodokmenError) as caught:
        plan_listed(store, [readme(store, "", head="# Lhota\n")])
    assert caught.value.code == "no_list"


LIST = "- Lhota 03, https://archiv.example/d/12/46: `lhota03_*`\n"


def test_stored_scans_are_only_on_the_disk_and_a_second_run_adds_nothing(store: Store) -> None:
    files(store, "lhota03_sn046_a.jpg", "lhota03_sn047_a.jpg")
    path = readme(store, LIST)
    ids = store_listed(store, plan_listed(store, [path]), Agent("claude"), NOW)
    assert ids == (MediaId("so-000001"), MediaId("so-000002"))
    media = store.get_as(MediaFile, ids[1])
    assert (media.kind, media.disk_only, media.origin) == (MediaKind.SCAN, True, "https://archiv.example/d/12/47")
    again = plan_listed(store, [path])
    assert again.scans == () and len(again.skipped) == 2 and all("so-00000" in s.why for s in again.skipped)


def test_planning_writes_nothing(store: Store) -> None:
    files(store, "lhota03_sn046_a.jpg")
    plan_listed(store, [readme(store, LIST)])
    assert list(store.iter(EntityKind.MEDIA)) == []


def test_two_files_of_one_content_are_stored_once(store: Store) -> None:
    for name in ("lhota03_sn046_a.jpg", "lhota03_sn046_b.jpg"):
        (store.root / FOLDER / name).write_bytes(b"same")
    plan = plan_listed(store, [readme(store, LIST)])
    assert [Path(s.path).name for s in plan.scans] == ["lhota03_sn046_a.jpg"]
    assert "lhota03_sn046_a.jpg" in plan.skipped[0].why


def test_a_file_in_git_is_left_out(store: Store) -> None:
    files(store, "lhota03_sn046_a.jpg", "lhota03_sn047_a.jpg")
    path = readme(store, LIST)
    subprocess.run(["git", "init", "-q"], cwd=store.root, check=True)
    subprocess.run(["git", "add", f"{FOLDER}/lhota03_sn046_a.jpg"], cwd=store.root, check=True)
    plan = plan_listed(store, [path])
    assert [Path(s.path).name for s in plan.scans] == ["lhota03_sn047_a.jpg"]
    assert "git" in plan.skipped[0].why
