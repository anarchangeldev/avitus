"""Project configuration (rodokmen.toml), typy.md 5.6: settings, not entities."""

import re
from datetime import date
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field

from rodokmen.model.base import Frozen
from rodokmen.model.ids import PersonId
from rodokmen.model.text import Url


class Access(StrEnum):
    """Who may read an archive site: scripts, only the user's browser, or nobody."""

    SCRIPT = "script"
    BROWSER = "browser"
    FORBIDDEN = "forbidden"


def compile_ban_text(pattern: str) -> re.Pattern[bytes]:
    """A block notice is searched in the raw bytes of a response, so the pattern is ASCII with \\xNN escapes."""
    return re.compile(pattern.encode("ascii"), re.I)


def _not_empty(pattern: str) -> str:
    if not pattern:
        raise ValueError("prázdný regulární výraz by platil pro všechno")
    return pattern


def _regex(pattern: str) -> str:
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"neplatný regulární výraz: {exc}") from exc
    return pattern


def _ban_regex(pattern: str) -> str:
    try:
        compile_ban_text(pattern)
    except (re.error, UnicodeEncodeError) as exc:
        raise ValueError(f"neplatný regulární výraz (jen ASCII, ostatní bajty jako \\xNN): {exc}") from exc
    return pattern


Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
TimeoutSeconds = Annotated[float, Field(ge=5, le=600)]
StopSeconds = Annotated[int, Field(gt=0, le=7 * 86400)]
Regex = Annotated[str, AfterValidator(_not_empty), AfterValidator(_regex)]
BanRegex = Annotated[str, AfterValidator(_not_empty), AfterValidator(_ban_regex)]


class Pace(Frozen):
    """How fast and how patiently an archive is asked; None = not said here, the less exact place decides."""

    request_s: Seconds | None = None
    image_s: Seconds | None = None
    browser_s: Seconds | None = None
    views_per_day: Annotated[int, Field(gt=0)] | None = None  # images and pages in the browser
    stops_s: tuple[StopSeconds, StopSeconds, StopSeconds] | None = None  # after the 1st, 2nd and every further refusal
    connect_timeout_s: TimeoutSeconds | None = None
    read_timeout_s: TimeoutSeconds | None = None  # the longest silence of the archive during an answer


class BrakeConfig(Pace):
    """`[brake]` in rodokmen.toml: for every site that has no value of its own."""

    hook_timeout_s: Annotated[int, Field(ge=20, le=600)] | None = None  # as `timeout` of the hook in settings.json


class SiteOverride(Pace):
    """`[archives."<suffix>"]` in rodokmen.toml: fields of a site rule that replace the packaged ones."""

    name: str | None = None
    access: Access | None = None
    script_paths: Regex | None = None
    message: str | None = None
    ban_text: BanRegex | None = None
    image_403_stops: Literal[True] | None = None  # a project may only make it stricter
    permalink: str | None = None
    procedure: str | None = None
    extra_ca: str | None = None
    checked: date | None = None


class ContactConfig(Frozen):
    name: str
    email: str | None = None


def _server_path(path: str) -> str:
    parts = path.split("/")
    if not path.startswith("/") or ".." in parts or not any(p.strip(". ") for p in parts) or not path.isprintable():
        raise ValueError(f"{path!r} není absolutní cesta ke složce webu na serveru (bez „..“, ne kořen)")
    return path


class DeployConfig(Frozen):
    """Where `rodokmen web deploy` puts the website."""

    host: Annotated[str, Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.@:-]*$")]  # as for ssh; never read as its option
    path: Annotated[str, AfterValidator(_server_path)] = "/var/lib/rodokmen-web"
    url: Url


class SiteConfig(Frozen):
    title: str
    description: str | None = None
    contact: ContactConfig | None = None
    confidential: bool = False  # also make the confidential part; the server has to know who may see it
    deploy: DeployConfig | None = None


class ProjectConfig(Frozen):
    data_format: int
    name: str
    uid_namespace: UUID | None = None  # see model/uids.py
    root_person: PersonId | None = None
    privacy_born_from: int = 1915
    media_limit_gb: int = 10
    site: SiteConfig | None = None
    brake: BrakeConfig | None = None
    archives: dict[str, SiteOverride] = Field(default_factory=dict[str, SiteOverride])
