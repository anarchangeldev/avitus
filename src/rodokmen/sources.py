"""Where to look for what: the sites of the skill (`reference/zdroje.toml`) and the tips by who a person was
(`tips.toml`).

Claude reads the sites itself; the application reads them here, so a site is described in one place only."""

import re
import tomllib
from datetime import date
from functools import cache
from importlib import resources
from typing import Any, Final, Literal, Self

from pydantic import Field, model_validator

import rodokmen
from rodokmen.model.base import Frozen

FILE: Final = "skill/reference/zdroje.toml"
TIPS: Final = "tips.toml"
REGISTERS: Final = "matriky"  # topic of the archives with parish registers
OWN_ARCHIVE: Final = "archiv"  # as a source of a tip: the archive the records of the person come from
DISTRICT_ARCHIVE: Final = "okresní archiv"  # as a source of a tip: the study room of the district, whichever it is


class SourceSite(Frozen):
    id: str
    topic: str  # what a person looks for, not whose site it is
    name: str
    url: str = Field(pattern=r"^https?://[^/\s]+")
    holds: str  # what it really has, with years and area
    about: Literal["člověk", "místo"] = "člověk"  # names people, or only says what the place and the time were like
    access: Literal["příkaz", "prohlížeč", "badatelna"] = "prohlížeč"
    lands: tuple[str, ...] = ()  # countries of today it is limited to; empty = no such limit
    towns: tuple[str, ...] = ()  # the only towns it has anything of; empty = no such limit
    guide: str | None = None  # in reference/
    care: str | None = None
    checked: date | None = None  # when the site was last opened; None = not verified, `care` says why

    @model_validator(mode="after")
    def _unverified_says_why(self) -> Self:
        if self.checked is None and self.care is None:
            raise ValueError(f"{self.id}: neověřený zdroj musí říct proč (care)")
        return self


type Years = tuple[int, int]


class Tip(Frozen):
    """What may still be found of a person of the role. A condition the data cannot answer is not met."""

    id: str = Field(pattern=r"^[a-z0-9-]+$")
    find: str
    seen: str  # regex: a lead, search or request with such words already deals with it
    sources: tuple[str, ...] = Field(min_length=1)
    years: Years | None = None  # they were grown up in some of them
    born: Years | None = None
    died: Years | None = None
    book: str | None = None  # a book of the whole town, so looking into it once serves all its people

    @model_validator(mode="after")
    def _taken_is_seen(self) -> Self:
        if not re.search(self.seen, self.find.casefold()):  # else a lead made of the tip would not hide it
            raise ValueError(f"{self.id}: seen nenajde vlastní find")
        return self


class Role(Frozen):
    who: str
    words: str  # regex: how words of the recorded facts begin
    tips: tuple[Tip, ...] = Field(min_length=1)


class Signpost(Frozen):
    sources: tuple[SourceSite, ...]
    roles: tuple[Role, ...]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [s.id for s in self.sources]
        if twice := {i for i in ids if ids.count(i) > 1}:
            raise ValueError(f"zdroj je v rozcestníku dvakrát: {', '.join(sorted(twice))}")
        if unknown := {i for r in self.roles for t in r.tips for i in t.sources} - {
            *ids,
            OWN_ARCHIVE,
            DISTRICT_ARCHIVE,
        }:
            raise ValueError(f"neznámý zdroj: {', '.join(sorted(unknown))}")
        tips = [t.id for r in self.roles for t in r.tips]
        if twice := {i for i in tips if tips.count(i) > 1}:
            raise ValueError(f"tip je v rozcestníku dvakrát: {', '.join(sorted(twice))}")
        return self


@cache
def load_signpost() -> Signpost:
    data, tips = _read(FILE), _read(TIPS)
    sites = [
        {"checked": data["checked"], **site, "topic": topic}
        for topic, group in data["sources"].items()
        for site in group
    ]
    return Signpost.model_validate(
        {"sources": [s | {"checked": s["checked"] or None} for s in sites], "roles": tips["roles"]}
    )


def _read(file: str) -> dict[str, Any]:
    return tomllib.loads(resources.files(rodokmen).joinpath(file).read_text(encoding="utf-8"))
