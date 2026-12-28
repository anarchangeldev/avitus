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
from rodokmen.model.config import Access, Pace, SiteOverride, compile_ban_text
from rodokmen.project import CONFIG_FILE, Project

__all__ = ["Access", "Licence403", "Rules", "SiteGroup", "SiteOverride", "SiteRule", "load_rules"]

_NEW_SITE_REQUIRED = ("name", "access", "checked")
# what an override may not touch on a packaged site: it could only lift a ban or blind the block detection
_PACKAGED_ONLY = ("access", "message", "script_paths", "ban_text")
# a scheme counts only at the start; curl also takes "http:/host" and "http:///host"
_ADDRESS_PREFIX = re.compile(r"(?:(?:[a-z][a-z0-9+.-]*://|https?:/)/*|//+)", re.I)


class SiteRule(Pace):
    """Its pace may be missing in part; what holds for the site says `Rules.limits`."""

    suffix: str
    name: str
    access: Access
    floor: Pace | None = None  # what a project may not go below; None = the common one. For packaged sites only
    from_project: tuple[str, ...] = ()  # fields of the pace set in rodokmen.toml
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


class Limits(Frozen):
    """The pace that holds, with every field decided."""

    request_s: float
    image_s: float
    browser_s: float
    views_per_day: int | None  # images and pages in the browser; None = no limit
    stops_s: tuple[int, int, int]
    connect_timeout_s: float
    read_timeout_s: float


class SiteGroup(Limits):
    key: str  # name of the state file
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
    views_per_day: int | None = None
    stops_s: tuple[int, int, int] = (1800, 7200, 28800)
    connect_timeout_s: float = 90
    read_timeout_s: float = 90
    hook_timeout_s: int = 60
    floor: Pace = Pace()  # what no project may go below, unless the site says otherwise
    from_project: tuple[str, ...] = ()  # common fields set in rodokmen.toml
    window_s: int = 86400
    user_agent: str = "Mozilla/5.0 (rodokmen)"
    free: tuple[str, ...]
    guarded: tuple[str, ...] = ()  # only for the guard hook (net/guard.py reads them)
    image_pattern: str
    sites: tuple[SiteRule, ...]  # from load_rules: longer suffixes first, so none shadows a more specific one
    licences_403: tuple[Licence403, ...]

    def group_for(self, target: str) -> SiteGroup | None:
        """How `target` (a host or a whole address) is braked; None = not at all. The one place that says it."""
        host = _host((split_address(target).hostname or "") if "://" in target else target)
        if not host or any(_under(host, suffix) for suffix in self.free):
            return None
        matching = [site for site in self.sites if _under(host, site.suffix)]
        grouped = next((site for site in matching if site.suffix_group), None)
        rule = grouped or next(iter(matching), None)
        limits = self.limits(rule)
        return SiteGroup(key=grouped.suffix if grouped else host, rule=rule, **limits.model_dump())

    def limits(self, rule: SiteRule | None = None) -> Limits:
        """The pace of a site, or the common one. The value of the site wins over the common one; the floor of the
        site holds even when a common value of the project is below it."""
        own, floor = rule or Pace(), (rule and rule.floor) or self.floor
        views = own.views_per_day or self.views_per_day
        return Limits(
            request_s=max(own.request_s or self.request_s, floor.request_s or 0),
            image_s=max(own.image_s or self.image_s, floor.image_s or 0),
            browser_s=max(own.browser_s or self.browser_s, floor.browser_s or 0),
            views_per_day=min(views, floor.views_per_day or views) if views else floor.views_per_day,
            stops_s=_longer(own.stops_s or self.stops_s, floor.stops_s),
            connect_timeout_s=own.connect_timeout_s or self.connect_timeout_s,
            read_timeout_s=own.read_timeout_s or self.read_timeout_s,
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


def _longer(stops: tuple[int, int, int], floor: tuple[int, int, int] | None) -> tuple[int, int, int]:
    return stops if floor is None else (max(stops[0], floor[0]), max(stops[1], floor[1]), max(stops[2], floor[2]))


@functools.cache
def _packaged() -> Rules:
    text = resources.files("rodokmen.net").joinpath("archives.toml").read_text(encoding="utf-8")
    rules = Rules.model_validate(tomllib.loads(text))
    sites = tuple(
        evolve(site, suffix_group=site.request_s is not None, floor=_floor(site, rules.floor)) for site in rules.sites
    )
    return evolve(rules, sites=_most_specific_first(sites))


def _floor(site: SiteRule, common: Pace) -> Pace:
    """By fields: the floor the site names, else its own packaged value (it has a reason), else the common floor."""
    own = {field: getattr(site, field) for field in Pace.model_fields if not field.endswith("timeout_s")}
    said = site.floor.model_dump(exclude_none=True) if site.floor else {}
    given = {field: value for field, value in own.items() if value is not None}
    return Pace.model_validate(common.model_dump(exclude_none=True) | given | said)


def _most_specific_first(sites: tuple[SiteRule, ...]) -> tuple[SiteRule, ...]:
    return tuple(sorted(sites, key=lambda site: -len(site.suffix)))


def load_rules(project: Project | None) -> Rules:
    """The packaged rules with the `[brake]` and `[archives."<suffix>"]` tables of the project.

    A project may ask a packaged site faster or slower, but not below the floor; it may not lift a ban. It may add
    a site unrelated to the packaged ones.
    """
    rules = _packaged()
    if project is None or not (project.config.archives or project.config.brake):
        return rules
    path = project.root / CONFIG_FILE
    if project.config.brake is not None:
        common = project.config.brake.model_dump(exclude_none=True)
        _require_floor(rules.floor, common, f"{path}: [brake]", path)
        rules = evolve(rules, **common, from_project=tuple(common))
    packaged = {site.suffix: site for site in rules.sites}
    sites = dict(packaged)
    for written, override in project.config.archives.items():
        suffix = _host(written)
        changes = override.model_dump(exclude_none=True)
        table = f'{path}: [archives."{written}"]'
        pace = tuple(field for field in changes if field in Pace.model_fields)
        if suffix in packaged:
            site = sites[suffix]
            _require_no_lifted_ban(suffix, changes, table, path)
            _require_floor(site.floor or rules.floor, changes, f"{table}: web {suffix}", path)
            sites[suffix] = evolve(site, **changes, from_project=pace)
        else:
            _require_unrelated(suffix, packaged, table, path)
            _require_floor(rules.floor, changes, table, path)
            sites[suffix] = evolve(_new_site(suffix, changes, table, path), from_project=pace)
    return evolve(rules, sites=_most_specific_first(tuple(sites.values())))


def _require_no_lifted_ban(suffix: str, changes: dict[str, object], table: str, path: Path) -> None:
    forbidden = [field for field in _PACKAGED_ONLY if field in changes]
    if forbidden:
        message = f"{table}: u webu {suffix} z balíčku nejde přepsat {', '.join(forbidden)}."
        raise RodokmenError("config_invalid", message, f"uprav {path}")


def _require_floor(floor: Pace, changes: dict[str, object], where: str, path: Path) -> None:
    """A value below the floor is an error, not silently raised: the user should learn that it does not hold."""
    asked = Pace.model_validate({field: value for field, value in changes.items() if field in Pace.model_fields})
    problems = [
        f"{field} smí být nejméně {least:g} s"
        for field, value, least in (
            ("request_s", asked.request_s, floor.request_s),
            ("image_s", asked.image_s, floor.image_s),
            ("browser_s", asked.browser_s, floor.browser_s),
        )
        if value is not None and least is not None and value < least
    ]
    if asked.views_per_day and floor.views_per_day and asked.views_per_day > floor.views_per_day:
        problems.append(f"views_per_day smí být nejvýš {floor.views_per_day}")
    if asked.stops_s and _longer(asked.stops_s, floor.stops_s) != asked.stops_s:
        problems.append(f"stops_s smí být nejméně {list(floor.stops_s or ())} s")
    if asked.stops_s and list(asked.stops_s) != sorted(asked.stops_s):
        problems.append("stops_s se nesmí s dalším odmítnutím zkracovat")
    if problems:
        raise RodokmenError("config_invalid", f"{where}: {', '.join(problems)}.", f"uprav {path}")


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
