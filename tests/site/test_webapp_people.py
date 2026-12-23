import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.web

EDITIONS = ("prehled", "vse")


def html(dist: Path, page: str) -> str:
    return (dist / page / "index.html").read_text(encoding="utf-8")


def data_file(dist: Path, stem: str) -> Path:
    found = list((dist / "_astro").glob(f"{stem}.*.json"))
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize("edition", EDITIONS)
def test_tree_and_fans_are_files_loaded_on_demand(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    page = html(dist, "lide")
    tree = data_file(dist, "tree")
    assert f"/_astro/{tree.name}" in page
    assert json.loads(tree.read_text(encoding="utf-8"))["tree"]["persons"]
    assert json.loads(data_file(dist, "fans").read_text(encoding="utf-8"))
    # the library of the tree comes only when the tree is shown
    scripts = re.findall(r'(?:src|href)="(/_astro/[^"]+\.js)"', page)
    assert scripts
    assert not [script for script in scripts if "tree-view" in script]
    assert list((dist / "_astro").glob("tree-view.*.js"))


@pytest.mark.parametrize("edition", EDITIONS)
def test_list_has_a_row_for_every_card_of_the_edition(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    rows = set(re.findall(r'<tr data-id="(os-\d+)"', html(dist, "lide")))
    assert rows == set(json.loads(data_file(dist, "fans").read_text(encoding="utf-8")))


def test_overview_data_have_no_card_of_a_living_person(built_site: dict[str, Path]) -> None:
    tree = json.loads(data_file(built_site["prehled"], "tree").read_text(encoding="utf-8"))["tree"]
    living = [person for person in tree["persons"] if person["living"]]
    assert living
    assert {(person["name"], person["years"]) for person in living} == {("žijící osoba", "")}
    assert not [person for person in living if person["id"].startswith("os-")]


@pytest.mark.parametrize("edition", EDITIONS)
def test_river_has_everybody_of_the_tree_and_nothing_more(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    page = html(dist, "lide")
    file = data_file(dist, "river")
    assert f"/_astro/{file.name}" in page
    river = json.loads(file.read_text(encoding="utf-8"))
    tree = json.loads(data_file(dist, "tree").read_text(encoding="utf-8"))["tree"]
    assert sorted(point["id"] for point in river["points"]) == sorted(person["id"] for person in tree["persons"])
    assert {key for point in river["points"] for key in point} == {"id", "x", "y", "stream"}
    # drawn only when shown, as the tree is
    assert not [script for script in re.findall(r'(?:src|href)="(/_astro/[^"]+\.js)"', page) if "river-view" in script]
    assert list((dist / "_astro").glob("river-view.*.js"))


def test_river_of_the_overview_names_no_stream_after_the_living(built_site: dict[str, Path]) -> None:
    dist = built_site["prehled"]
    river = json.loads(data_file(dist, "river").read_text(encoding="utf-8"))
    tree = json.loads(data_file(dist, "tree").read_text(encoding="utf-8"))["tree"]
    names = " ".join(person["name"] for person in tree["persons"] if not person["living"])
    lines = {line["label"] for line in json.loads(data_file(dist, "tree").read_text(encoding="utf-8"))["lines"]}
    labels = {stream["label"] for stream in river["streams"]} - {None} - lines
    assert labels
    assert not [label for label in labels if label not in names]
