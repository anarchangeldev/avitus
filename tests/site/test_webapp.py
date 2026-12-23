import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

import pytest

pytestmark = pytest.mark.web

EDITIONS = ("prehled", "vse")
LOADED = {"script": "src", "img": "src", "iframe": "src", "source": "src", "link": "href", "image": "href"}
FOREIGN = re.compile(r"^(https?:)?//", re.IGNORECASE)
FOREIGN_CSS = re.compile(r"""(url\(|@import)\s*["']?(https?:)?//""", re.IGNORECASE)


@dataclass
class Tag:
    name: str
    attributes: dict[str, str]
    text: str = ""


class Page(HTMLParser):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.tags: list[Tag] = []
        self.open: Tag | None = None
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = Tag(tag, {name: value or "" for name, value in attrs})
        self.tags.append(found)
        if tag in ("script", "style"):
            self.open = found

    def handle_endtag(self, tag: str) -> None:
        self.open = None

    def handle_data(self, data: str) -> None:
        if self.open:
            self.open.text += data


def pages(dist: Path) -> list[tuple[str, Page]]:
    found = [(str(path.relative_to(dist)), Page(path)) for path in sorted(dist.rglob("*.html"))]
    assert found
    return found


def links(dist: Path) -> set[str]:
    return {tag.attributes.get("href", "") for _, page in pages(dist) for tag in page.tags if tag.name == "a"}


@pytest.mark.parametrize("edition", EDITIONS)
def test_shell_is_built_and_searchable(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    assert (dist / "index.html").is_file()
    assert (dist / "404.html").is_file()
    assert (dist / "pagefind").is_dir()
    assert {"/", "/lide/", "/pribehy/", "/mapa/", "/hledat/", "/ucet/", "/sprava/"} <= links(dist)


def test_overview_has_nothing_of_the_full_edition(built_site: dict[str, Path]) -> None:
    prehled, vse = built_site["prehled"], built_site["vse"]
    for folder in ("pomozte", "vyzkum", "zapis"):
        assert not (prehled / folder).exists()
    assert not [link for link in links(prehled) if link.startswith(("/pomozte", "/vyzkum", "/zapis"))]
    assert {"/pomozte/", "/vyzkum/"} <= links(vse)
    for script in prehled.rglob("*.js"):
        assert "/api/osoby" not in script.read_text(encoding="utf-8"), script.name


@pytest.mark.parametrize("edition", EDITIONS)
def test_no_page_may_be_indexed(built_site: dict[str, Path], edition: str) -> None:
    for name, page in pages(built_site[edition]):
        robots = [t.attributes["content"] for t in page.tags if t.attributes.get("name") == "robots"]
        assert robots == ["noindex, nofollow"], name


@pytest.mark.parametrize("edition", EDITIONS)
def test_no_inline_script_and_no_event_attribute(built_site: dict[str, Path], edition: str) -> None:
    for name, page in pages(built_site[edition]):
        for tag in page.tags:
            assert not [a for a in tag.attributes if a.startswith("on")], (name, tag.name)
            assert not tag.attributes.get("href", "").lower().startswith("javascript:"), name
            if tag.name != "script":
                continue
            kind = tag.attributes.get("type", "")
            if kind == "application/json":
                json.loads(tag.text)
            else:
                assert tag.attributes.get("src", "").startswith("/"), (name, tag.text[:80])
                assert not tag.text.strip(), name


@pytest.mark.parametrize("edition", EDITIONS)
def test_nothing_is_loaded_from_another_server(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    for name, page in pages(dist):
        for tag in page.tags:
            address = tag.attributes.get(LOADED.get(tag.name, ""), "")
            assert not FOREIGN.match(address), (name, address)
            assert not FOREIGN_CSS.search(tag.attributes.get("style", "")), name
            if tag.name == "style":
                assert not FOREIGN_CSS.search(tag.text), name
    for sheet in dist.rglob("*.css"):
        if "pagefind" not in sheet.parts:
            assert not FOREIGN_CSS.search(sheet.read_text(encoding="utf-8")), sheet.name


@pytest.mark.parametrize("edition", EDITIONS)
def test_edition_carries_only_the_files_it_uses(built_site: dict[str, Path], edition: str) -> None:
    """The editions are built at once; a file of the other one must not end up here."""
    dist = built_site[edition]
    texts = [
        path.read_text(encoding="utf-8")
        for path in dist.rglob("*")
        if path.suffix in {".html", ".css", ".js", ".json"} and "pagefind" not in path.parts
    ]
    for asset in (dist / "_astro").iterdir():
        assert any(asset.name in text for text in texts), asset.name
