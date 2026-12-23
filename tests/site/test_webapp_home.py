from pathlib import Path

import pytest

pytestmark = pytest.mark.web


def home(dist: Path) -> str:
    return (dist / "index.html").read_text(encoding="utf-8")


def scripts(dist: Path) -> str:
    return "".join(path.read_text(encoding="utf-8") for path in (dist / "_astro").glob("*.js"))


def test_overview_has_no_list_of_people_to_pick_from(built_site: dict[str, Path]) -> None:
    dist = built_site["prehled"]
    assert "data-who-text" in home(dist)
    for leak in ("data-who-list", "To jsem já", "Najdi se", "Nejsem tu"):
        assert leak not in home(dist)
        assert leak not in scripts(dist)
    assert "who-people" not in scripts(dist)


def test_full_edition_offers_the_list(built_site: dict[str, Path]) -> None:
    assert "data-who-list" in home(built_site["vse"])
    assert "/api/osoby" in scripts(built_site["vse"])


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_home_without_service_has_the_text_and_the_ancestors(built_site: dict[str, Path], edition: str) -> None:
    page = home(built_site[edition])
    assert "Vítej u nás" in page
    assert "Naši předci" in page
    assert "<svg" in page
    assert "undefined" not in page


def test_question_card_is_only_in_the_full_edition(built_site: dict[str, Path]) -> None:
    assert "home-question" in home(built_site["vse"])
    assert "home-question" not in home(built_site["prehled"])
