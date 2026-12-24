"""Archive rules: the packaged archives.toml with the project's overrides (design § 8)."""

import functools
import re
import tomllib
from datetime import date
from importlib import resources
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.config import Access, SiteOverride, compile_ban_text
from rodokmen.project import CONFIG_FILE, Project

__all__ = ["Access", "Licence403", "Rules", "SiteGroup", "SiteOverride", "SiteRule", "load_rules"]

_NEW_SITE_REQUIRED = ("name", "access", "checked")
# what an override may not touch on a packaged site: it could only lift a ban or blind the block detection
_PACKAGED_ONLY = ("access", "message", "script_paths", "ban_text")
# a scheme counts only at the start; curl also takes "http:/host" and "http:///host"
_ADDRESS_PREFIX = re.compile(r"(?:(?:[a-z][a-z0-9+.-]*://|https?:/)/*|//+)", re.I)


class SiteRule(Frozen):
    suffix: str
    name: str
    access: Access
    request_s: float | None = None
    image_s: float | None = None
    browser_s: float | None = None
    views_per_day: int | None = None  # images and pages in the browser; None = no limit
    # Braked under the suffix (one state for all its hosts) instead of under each whole host. Only for packaged sites
    # with request_s: the old brake, other projects and the packaged rules know no other, and all share one state.
    suffix_group: bool = False
    hosts: tuple[str, ...] = ()  # known hosts under the suffix that are braked each on its own
    script_paths: str | None = None  # regex of paths a script may read; with `message`, the others are banned
    message: str | None = None
    ban_text: str | None = None
    image_403_stops: bool = False  # a 403 on an image is a refusal too, not a missing or licensed picture
    permalink: str | None = None
    volume_pattern: str | None = None  # regex of a whole volume id in `permalink`, for sites without an adapter
    procedure: str | None = None
    extra_ca: str | None = None
    checked: date

    @property
    def bans_scripts(self) -> bool:
        return self.message is not None or self.access is Access.FORBIDDEN

    def ban_pattern(self) -> re.Pattern[bytes] | None:
        return None if self.ban_text is None else compile_ban_text(self.ban_text)


class Licence403(Frozen):
    host: str
    path: str


class SiteGroup(Frozen):
    key: str  # name of the state file
    request_s: float
    image_s: float
    browser_s: float
    rule: SiteRule | None


def _host(host: str) -> str:
    return host.lower().strip("[]").rstrip(".")


def _under(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith("." + suffix)


def split_address(url: str) -> SplitResult:
    """Split an address with or without a scheme, so that the host is never mistaken for a path."""
    url = url.strip()
    prefix = _ADDRESS_PREFIX.match(url)
    return urlsplit("http://" + url[prefix.end() if prefix else 0 :])


class Rules(Frozen):
    request_s: float = 2.0
    image_s: float = 0.1
    browser_s: float = 10.0
    stops_s: tuple[int, ...] = (1800, 7200, 28800)
    window_s: int = 86400
    user_agent: str = "Mozilla/5.0 (rodokmen)"
    free: tuple[str, ...]
    guarded: tuple[str, ...] = ()  # only for the guard hook (net/guard.py reads them)
    image_pattern: str
    sites: tuple[SiteRule, ...]  # from load_rules: longer suffixes first, so none shadows a more specific one
    licences_403: tuple[Licence403, ...]

    def group_for(self, host: str) -> SiteGroup | None:
        """How `host` is braked; None = not at all."""
        host = _host(host)
        if not host or any(_under(host, suffix) for suffix in self.free):
            return None
        matching = [site for site in self.sites if _under(host, site.suffix)]
        grouped = next((site for site in matching if site.suffix_group), None)
        rule = grouped or next(iter(matching), None)
        return SiteGroup(
            key=grouped.suffix if grouped else host,
            request_s=(rule and rule.request_s) or self.request_s,
            image_s=(rule and rule.image_s) or self.image_s,
            browser_s=(rule and rule.browser_s) or self.browser_s,
            rule=rule,
        )

    def is_image(self, url: str) -> bool:
        return re.search(self.image_pattern, url, re.I) is not None

    def check_ban(self, url: str) -> SiteRule | None:
        """The rule that forbids a script to read `url`, or None."""
        parts = split_address(url)
        host = _host(parts.hostname or "")
        for site in self.sites:
            if not site.bans_scripts or not _under(host, site.suffix):
                continue
            if site.script_paths is None or not re.match(site.script_paths, parts.path or "/"):
                return site
        return None

    def licence_403(self, host: str, path: str) -> bool:
        """Whether a 403 only says that the work is not public."""
        return any(re.search(r.host, host, re.I) and re.search(r.path, path, re.I) for r in self.licences_403)


@functools.cache
def _packaged() -> Rules:
    text = resources.files("rodokmen.net").joinpath("archives.toml").read_text(encoding="utf-8")
    rules = Rules.model_validate(tomllib.loads(text))
    sites = tuple(evolve(site, suffix_group=site.request_s is not None) for site in rules.sites)
    return evolve(rules, sites=_most_specific_first(sites))


def _most_specific_first(sites: tuple[SiteRule, ...]) -> tuple[SiteRule, ...]:
    return tuple(sorted(sites, key=lambda site: -len(site.suffix)))


def load_rules(project: Project | None) -> Rules:
    """The packaged rules with the project's `[archives."<suffix>"]` tables.

    A project may make a packaged site stricter, or add a site unrelated to the packaged ones.
    """
    rules = _packaged()
    if project is None or not project.config.archives:
        return rules
    path = project.root / CONFIG_FILE
    packaged = {site.suffix: site for site in rules.sites}
    sites = dict(packaged)
    for written, override in project.config.archives.items():
        suffix = _host(written)
        changes = override.model_dump(exclude_none=True)
        table = f'{path}: [archives."{written}"]'
        if suffix in packaged:
            _require_stricter(rules, sites[suffix], changes, table, path)
            sites[suffix] = evolve(sites[suffix], **changes)
        else:
            _require_unrelated(suffix, packaged, table, path)
            sites[suffix] = _new_site(suffix, changes, table, path)
    return evolve(rules, sites=_most_specific_first(tuple(sites.values())))


def _require_stricter(rules: Rules, site: SiteRule, changes: dict[str, object], table: str, path: Path) -> None:
    hint = f"uprav {path}"
    views = changes.get("views_per_day")
    if site.views_per_day is not None and isinstance(views, int) and views > site.views_per_day:
        message = f"{table}: views_per_day u webu {site.suffix} smí být jen přísnější, nejvýš {site.views_per_day}."
        raise RodokmenError("config_invalid", message, hint)
    forbidden = [field for field in _PACKAGED_ONLY if field in changes]
    if forbidden:
        message = f"{table}: u webu {site.suffix} z balíčku nejde přepsat {', '.join(forbidden)}."
        raise RodokmenError("config_invalid", message, hint)
    floors = {
        "request_s": site.request_s or rules.request_s,
        "image_s": site.image_s or rules.image_s,
        "browser_s": site.browser_s or rules.browser_s,
    }
    for field, floor in floors.items():
        value = changes.get(field)
        if isinstance(value, float) and value < floor:
            message = f"{table}: {field} u webu {site.suffix} smí být jen přísnější, nejméně {floor:g} s."
            raise RodokmenError("config_invalid", message, hint)


def _require_unrelated(suffix: str, packaged: dict[str, SiteRule], table: str, path: Path) -> None:
    """A site above or below a packaged one would move its hosts to another state file and lose their rules."""
    if not suffix:
        raise RodokmenError("config_invalid", f"{table} nemá název webu.", f"uprav {path}")
    related = [other for other in packaged if _under(suffix, other) or _under(other, suffix)]
    if related:
        raise RodokmenError(
            "config_invalid",
            f"{table} je nad nebo pod webem z balíčku ({', '.join(related)}).",
            f'přepiš místo toho [archives."{related[0]}"] v {path}',
        )


def _new_site(suffix: str, changes: dict[str, object], table: str, path: Path) -> SiteRule:
    missing = [field for field in _NEW_SITE_REQUIRED if field not in changes]
    if missing:
        message = f"{table} je nový web a chybí mu {', '.join(missing)}."
        raise RodokmenError("config_invalid", message, f"doplň je do {path}")
    # images of an unknown archive are asked no faster than its pages, unless the project says otherwise
    defaults = {"image_s": changes.get("request_s")}
    fixed = {"suffix": suffix, "suffix_group": False}
    return SiteRule.model_validate(defaults | changes | fixed)
