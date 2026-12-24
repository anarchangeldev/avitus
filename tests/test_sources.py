"""The signpost of sources in the skill: `reference/zdroje.toml` is data, so what it says can be checked."""

import re
from urllib.parse import urlsplit

import pytest
from pydantic import ValidationError

from rodokmen.commands.skill import PACKAGED
from rodokmen.net.rules import load_rules
from rodokmen.sources import Signpost, load_signpost

REFERENCE = PACKAGED / "reference"
PAGES = sorted(PACKAGED.rglob("*.md"))
SOURCE = {"id": "a", "topic": "noviny", "name": "A", "url": "https://a.cz", "holds": "x", "about": "člověk"}

TIP = {"id": "pluk", "find": "Pluk", "seen": "pluk", "sources": ["a"]}
ROLE = {"who": "voják", "words": "voj", "tips": [TIP]}


def test_the_signpost_is_complete() -> None:
    signpost = load_signpost()
    assert len(signpost.sources) > 40
    assert {"rytíř", "voják", "mistr", "sedlák", "rychtář", "učitel", "umělec", "železničář", "nádeník"} <= {
        r.who for r in signpost.roles
    }


def test_every_guide_exists() -> None:
    assert [s.id for s in load_signpost().sources if s.guide and not (REFERENCE / s.guide).is_file()] == []


def test_access_agrees_with_the_archive_rules() -> None:
    """A site closed to scripts must not be offered for a command."""
    closed = [r.suffix for r in load_rules(None).sites if r.access != "script"]
    offered = [
        s.id
        for s in load_signpost().sources
        if s.access == "příkaz" and any((urlsplit(s.url).hostname or "").endswith(c) for c in closed)
    ]
    assert offered == []


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"sources": [SOURCE | {"checked": "2026-12-24"}] * 2}, "dvakrát"),
        ({"roles": [ROLE | {"tips": [TIP | {"sources": ["b"]}]}]}, "neznámý zdroj"),
        ({"roles": [ROLE | {"tips": [TIP, TIP]}]}, "tip je v rozcestníku dvakrát"),
        ({"roles": [ROLE | {"tips": [TIP | {"seen": "erb"}]}]}, "seen nenajde vlastní find"),
        ({"sources": [SOURCE | {"checked": None}]}, "neověřený"),
        ({"sources": [SOURCE | {"url": "http://"}]}, "url"),
    ],
)
def test_a_broken_signpost_is_refused(change: dict[str, object], words: str) -> None:
    good: dict[str, object] = {"sources": [SOURCE | {"checked": "2026-12-24"}], "roles": []}
    Signpost.model_validate(good)
    with pytest.raises(ValidationError, match=words):
        Signpost.model_validate(good | change)


REFERENCED = re.compile(r"`(?:reference/)?((?:\.\./)?(?:archivy/)?[\w-]+\.(?:md|toml))`")
OF_A_PROJECT = ("rodokmen.toml", "web_exceptions.toml", "CLAUDE.md", "README.md")


def test_references_between_the_guides_lead_somewhere() -> None:
    broken: list[str] = []
    for page in PAGES:
        for name in REFERENCED.findall(page.read_text("utf-8")):
            places = (page.parent / name, REFERENCE / name, PACKAGED / name)
            if name not in OF_A_PROJECT and not any(p.is_file() for p in places):
                broken.append(f"{page.name}: {name}")
    assert broken == []
