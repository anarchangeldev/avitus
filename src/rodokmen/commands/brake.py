"""rodokmen brake: status and manual control of the brake that all processes on this computer share."""

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from rodokmen.errors import RodokmenError
from rodokmen.net.brake import Brake, BrakeStatus, CacheStat, SiteLimit, Stopped, UnreadableSite
from rodokmen.net.browser_guard import hooks_in_settings
from rodokmen.net.cache import ImageCache, cache_limit, cache_root
from rodokmen.net.clock import Clock, SystemClock
from rodokmen.net.netlog import log_network, loggable_url
from rodokmen.net.rules import Rules, load_rules, split_address
from rodokmen.net.runner import run_bash, run_curl, run_python
from rodokmen.net.script_guard import Gate, install_script_guards
from rodokmen.net.state import StateStore
from rodokmen.output import Output
from rodokmen.project import Project, find_config, load_project
from rodokmen.research.current import session_id

_HOST = re.compile(r"[\w-]+(\.[\w-]+)*|[0-9a-f:.]*:[0-9a-f:.]*")


@dataclass(frozen=True)
class BrakeContext:
    """What a command of the brake works with."""

    project: Project | None
    rules: Rules
    store: StateStore
    clock: Clock
    brake: Brake


def open_brake(
    start: Path | None, *, packaged_fallback: bool = False, clock: Clock | None = None, store: StateStore | None = None
) -> BrakeContext:
    """The brake with the rules of the project at `start`, if there is one; None = the real clock and state.

    With `packaged_fallback` a project that cannot be read only costs a warning: a stop has to be written and seen
    whatever state the project is in. Without it the error stands, the packaged rules could wait less than it wants."""
    try:
        project, rules = _project_rules(start)
    except (RodokmenError, OSError, UnicodeDecodeError) as exc:
        if not packaged_fallback:
            raise
        reason = exc.message if isinstance(exc, RodokmenError) else str(exc)
        print(
            f"Pozor: konfiguraci projektu nejde načíst, vlastní nastavení webů z projektu se neberou v úvahu. {reason}",
            file=sys.stderr,
        )
        project, rules = None, load_rules(None)
    store = store or StateStore.default()
    clock = clock or SystemClock()
    return BrakeContext(project=project, rules=rules, store=store, clock=clock, brake=Brake(rules, store, clock))


def _project_rules(start: Path | None) -> tuple[Project | None, Rules]:
    project = load_project(start) if start and find_config(start) else None
    return project, load_rules(project)


_HOOK_TEXT = {
    "on": "Prohlížeč: před krokem na archivu čeká hook sám.",
    "unsafe": 'Prohlížeč: hook čeká sám, ale chybí mu "onFailure": "block" – při chybě by krok pustil bez brzdy.',
    "off": "Prohlížeč: hook není zapnutý, před každou stránkou archivu volej rodokmen brake wait WEB.",
}


class BrakeStatusOutput(BrakeStatus, Output):
    browser_hook: Literal["on", "unsafe", "off"]  # unsafe: when it fails, the step goes on

    def as_text(self) -> str:
        own = [
            f"{limit.site} {limit.request_s:g}/{limit.image_s:g} s"
            + (f" (prohlížeč {limit.browser_s:g} s)" if limit.browser_s != self.browser_s else "")
            for limit in self.limits
            if (limit.request_s, limit.image_s, limit.browser_s) != (self.request_s, self.image_s, self.browser_s)
        ]
        seen = ", ".join(f"{d.site} {d.seen} z {d.limit}" for d in self.daily)
        daily = f"; dnes snímků a stránek: {seen}" if seen else ""
        lines = [
            f"Limity: dotaz 1 za {self.request_s:g} s, obrázek 1 za {self.image_s:g} s, "
            f"stránka v prohlížeči 1 za {self.browser_s:g} s; zvlášť: {', '.join(own)}{daily}",
            *self._origin_lines(),
            f"Skripty nepovolují: {', '.join(self.forbidden)} "
            "(jen prohlížeč; u MZA skriptem hledání knih, viz rodokmen brake --help)",
            _HOOK_TEXT[self.browser_hook],
            f"Stav: {self.state_dir or 'jen v paměti procesu (do složky nejde zapisovat)'}",
        ]
        for s in self.stopped:
            lines.append(
                f"  ZASTAVENO {s.site} do {s.until_text} – {s.reason} "
                f"(od {s.since or '?'}, {s.order}. odmítnutí za 24 h)"
            )
        for r in self.recent:
            length = f"{r.next_stop_s // 60} min" if r.next_stop_s < 3600 else f"{r.next_stop_s // 3600} h"
            lines.append(
                f"  {r.site}: odmítnutí za 24 h {r.refusals} (poslední {r.last_text}), další stopka by trvala {length}"
            )
        lines += unreadable_lines(self.unreadable)
        if not self.stopped and not self.unreadable:
            lines.append("  žádný web není zastavený")
        return "\n".join(lines + cache_lines(self.cache))

    def _origin_lines(self) -> list[str]:
        """What the project changes; every other value comes with the application."""
        parts = [_named("společně", self, self.from_project)] if self.from_project else []
        parts += [_named(limit.site, limit, limit.from_project) for limit in self.limits if limit.from_project]
        kept = [_named(limit.site, limit, limit.raised) for limit in self.limits if limit.raised]
        lines = [f"Z rodokmen.toml: {'; '.join(parts)}. Ostatní z aplikace."] if parts else []
        if kept:
            lines.append(f"Místo společné hodnoty platí vlastní nebo nejnižší povolená: {'; '.join(kept)}.")
        return lines


def _named(where: str, values: BrakeStatus | SiteLimit, fields: Sequence[str]) -> str:
    return f"{where} " + ", ".join(f"{field} {_value(getattr(values, field))}" for field in fields)


def _value(value: object) -> str:
    if isinstance(value, tuple):
        return "/".join(str(part) for part in cast("tuple[int, ...]", value))
    return f"{value:g}" if isinstance(value, float) else str(value)


def unreadable_lines(sites: Sequence[UnreadableSite]) -> list[str]:
    return [f"  NEJDE PŘEČÍST {site.site} ({site.reason}) – web může být zastavený" for site in sites]


def cache_lines(stats: Sequence[CacheStat]) -> list[str]:
    """How many images came from the archive and how many from disk instead; nothing without any."""
    if not stats:
        return []
    since = min(s.since or "?" for s in stats)
    lines = [f"Mezipaměť obrázků (rodokmen cache status), počítáno od {since}:"]
    lines += [_shares(s.site, s.downloaded, s.downloaded_mb, s.from_cache, s.saved_mb) for s in stats]
    if len(stats) > 1:
        lines.append(
            _shares(
                "celkem",
                sum(s.downloaded for s in stats),
                sum(s.downloaded_mb for s in stats),
                sum(s.from_cache for s in stats),
                sum(s.saved_mb for s in stats),
            )
        )
    return lines


def _shares(name: str, downloaded: int, downloaded_mb: float, from_cache: int, saved_mb: float) -> str:
    images = downloaded + from_cache
    share = f" – ušetřeno {100 * from_cache / images:.0f} % stažení" if images else ""
    return f"  {name}: z archivu {downloaded}× ({_mb(downloaded_mb)}), z disku {from_cache}× ({_mb(saved_mb)}){share}"


def _mb(size: float) -> str:
    return f"{size:.0f} MB" if size >= 10 else f"{size:.1f} MB"


class UnblockOutput(Output):
    unblocked: tuple[str, ...]

    def as_text(self) -> str:
        return "\n".join(f"odblokováno: {site}" for site in self.unblocked) or "nic k odblokování"


class ReleaseOutput(Output):
    site: str
    released: bool

    def as_text(self) -> str:
        return f"{self.site} je volný." if self.released else f"{self.site} tahle session nečte, není co uvolnit."


class WaitOutput(Output):
    site: str
    waited_s: float


def host_of(address: str, rules: Rules) -> str:
    """The host of what the user typed (a host or an address, with or without a scheme).

    Anything else is refused: it would get a state file of its own, and the archive would not be braked."""
    try:
        parts = split_address(address)
        _ = parts.port  # raises on a port that is not a number
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        host = ""
    # a single word is a typo, unless it is a host that is never braked (localhost)
    if not _HOST.fullmatch(host) or ("." not in host and ":" not in host and rules.group_for(host) is not None):
        raise RodokmenError("usage", f"„{address}“ není web ani adresa.", "zadej např. www.mza.cz nebo celou adresu")
    return host


def run_brake_status(
    start: Path | None, *, clock: Clock | None = None, store: StateStore | None = None
) -> BrakeStatusOutput:
    status = open_brake(start, packaged_fallback=True, clock=clock, store=store).brake.status()
    hooks = hooks_in_settings(start) if start else []
    is_safe = all(hook.get("onFailure") == "block" for hook in hooks)
    state = ("on" if is_safe else "unsafe") if hooks else "off"
    return BrakeStatusOutput.model_validate(status.model_dump() | {"browser_hook": state})


def run_brake_unblock(
    start: Path, web: str | None, *, clock: Clock | None = None, store: StateStore | None = None
) -> UnblockOutput:
    context = open_brake(start, clock=clock, store=store)
    names = context.store.keys()
    if web is not None and web not in names:  # a name shown by status is taken as it is
        web = host_of(web, context.rules)
    return UnblockOutput(unblocked=tuple(context.brake.unblock(web)))


def run_brake_stop(
    start: Path | None, web: str, reason: list[str], *, clock: Clock | None = None, store: StateStore | None = None
) -> Output:
    """Always raises: Stopped, or not_braked for a host the brake does not watch."""
    context = open_brake(start, packaged_fallback=True, clock=clock, store=store)
    host = host_of(web, context.rules)
    try:
        context.brake.stop(host, "ručně: " + (" ".join(reason) or "archiv odmítl prohlížeč"))
    except Stopped:
        for line in _not_covered(context, host):
            print(line, file=sys.stderr)
        raise


def _not_covered(context: BrakeContext, host: str) -> list[str]:
    """Hosts of the same archive which the stop of `host` does not cover, for they are braked each on its own."""
    group = context.rules.group_for(host)
    if group is None or group.rule is None or group.rule.suffix_group:
        return []
    suffix, saved = group.rule.suffix, context.store.keys()
    known = {name for name in saved if name == suffix or name.endswith("." + suffix)}
    stopped = {site.site for site in context.brake.status().stopped}
    others = sorted({*group.rule.hosts, *known} - stopped - {group.key})
    if not others:
        return []
    return [
        f"Stopka platí jen pro {group.key}, ostatní weby {suffix} se brzdí zvlášť. Když odmítají taky, zastav i je:",
        *(f"  rodokmen brake stop {other}" for other in others),
    ]


def run_brake_wait(
    start: Path,
    web: str,
    *,
    reader: str | None = None,
    max_wait_s: float | None = None,
    clock: Clock | None = None,
    store: StateStore | None = None,
) -> WaitOutput:
    """`reader`: who reads, when it is not the session of this process. `max_wait_s`: rather refuse than wait longer."""
    context = open_brake(start, clock=clock, store=store)
    host = host_of(web, context.rules)
    group = context.rules.group_for(host)
    if group is None:
        return WaitOutput(site=host, waited_s=0)
    before = context.clock.now()
    context.brake.wait_browser(host, reader or session_id(), max_wait_s=max_wait_s)
    waited = round(context.clock.now() - before, 3)
    root = context.project.root if context.project else None
    log_network(root, loggable_url(web), context.clock)
    return WaitOutput(site=group.key, waited_s=waited)


def run_brake_release(
    start: Path | None, web: str, *, clock: Clock | None = None, store: StateStore | None = None
) -> ReleaseOutput:
    context = open_brake(start, packaged_fallback=True, clock=clock, store=store)
    host, reader = host_of(web, context.rules), session_id()
    group = context.rules.group_for(host)
    released = reader is not None and context.brake.release(host, reader)
    return ReleaseOutput(site=group.key if group else host, released=released)


# --- wrappers; they return the exit code, because stdout belongs to the program that runs ---


def _gate(context: BrakeContext) -> Gate:
    root = context.project.root if context.project else None
    return Gate(rules=context.rules, brake=context.brake, root=root, clock=context.clock)


def run_brake_curl(start: Path, args: Sequence[str]) -> int:
    return run_curl(args, _gate(open_brake(start)))


def run_brake_bash(args: Sequence[str]) -> int:
    return run_bash(args)


def run_brake_run(start: Path, args: Sequence[str]) -> int:
    install_script_guards(_gate(open_brake(start)), ImageCache(cache_root(), cache_limit()))
    return run_python(args)
