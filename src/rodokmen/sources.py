"""Where to look for what: the signpost of the skill (`reference/zdroje.toml`) as data.

Claude reads the file itself; the application reads it here, so a site is described in one place only."""

import tomllib
from datetime import date
from importlib import resources
from typing import Final, Literal, Self

from pydantic import Field, model_validator

import rodokmen
from rodokmen.model.base import Frozen

FILE: Final = "skill/reference/zdroje.toml"


class SourceSite(Frozen):
    id: str
    topic: str  # what a person looks for, not whose site it is
    name: str
    url: str = Field(pattern=r"^https?://[^/\s]+")
    holds: str  # what it really has, with years and area
    about: Literal["člověk", "místo"] = "člověk"  # names people, or only says what the place and the time were like
    access: Literal["příkaz", "prohlížeč", "badatelna"] = "prohlížeč"
    guide: str | None = None  # in reference/
    care: str | None = None
    checked: date | None = None  # when the site was last opened; None = not verified, `care` says why

    @model_validator(mode="after")
    def _unverified_says_why(self) -> Self:
        if self.checked is None and self.care is None:
            raise ValueError(f"{self.id}: neověřený zdroj musí říct proč (care)")
        return self


class Tip(Frozen):
    find: str
    sources: tuple[str, ...] = Field(min_length=1)


class Role(Frozen):
    who: str
    tips: tuple[Tip, ...] = Field(min_length=1)


class Signpost(Frozen):
    sources: tuple[SourceSite, ...]
    roles: tuple[Role, ...]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [s.id for s in self.sources]
        if twice := {i for i in ids if ids.count(i) > 1}:
            raise ValueError(f"zdroj je v rozcestníku dvakrát: {', '.join(sorted(twice))}")
        if unknown := {i for r in self.roles for t in r.tips for i in t.sources} - set(ids):
            raise ValueError(f"neznámý zdroj: {', '.join(sorted(unknown))}")
        return self


def load_signpost() -> Signpost:
    text = resources.files(rodokmen).joinpath(FILE).read_text(encoding="utf-8")
    data = tomllib.loads(text)
    sites = [
        {"checked": data["checked"], **site, "topic": topic}
        for topic, group in data["sources"].items()
        for site in group
    ]
    return Signpost.model_validate(
        {"sources": [s | {"checked": s["checked"] or None} for s in sites], "roles": data["roles"]}
    )
