"""The brake: one rate of requests per archive for every process on this computer, and a stop once an archive refuses.

Archives block the whole IP address after a series of fast requests. The behaviour and the messages are those of
`tools/slusne.py`; both brakes run over the same state (net/state.py), so change neither here alone."""

import contextlib
import sys
import threading
import time
from collections.abc import Generator
from typing import Literal, NoReturn, TextIO

from rodokmen.errors import RodokmenError
from rodokmen.model.base import FilePath, Frozen, evolve
from rodokmen.model.config import Pace
from rodokmen.net.clock import Clock
from rodokmen.net.rules import Access, Limits, Rules, SiteGroup, SiteRule
from rodokmen.net.state import BrakeState, StateHandle, StateStore

_STATUS_COMMAND = "rodokmen brake status"
_NO_CONNECTION = "– vázne naše připojení, archiv neodpovídá, nebo nás zablokoval"
_FAILURES_TO_STOP = 3
_FAILURES_EXPIRE_S = 1800  # only on the disk
_READING_S = 1200  # since the last page: enough to read a difficult one and write it down
_LONG_WAIT_S = 60  # a longer one is reported, so that it does not look like a hang
_MAX_AHEAD_S = 3600  # besides the spacing of the site; a later slot is a damaged state, not a queue
_MB = 1024**2
INVALID_TIME = "neplatného času"  # for a time in the state that the computer cannot show

# Per process, as in slusne.py: connections failed in a row and the sites whose stop has already been announced;
# and stops that could not be written to the state, which hold at least here.
_lock = threading.Lock()
_failures: dict[str, int] = {}
_announced: set[str] = set()
_unsaved_stops: dict[str, BrakeState] = {}


def reset_process_state() -> None:
    """For tests: forget the failed connections and unsaved stops and announce every stop again."""
    with _lock:
        _failures.clear()
        _announced.clear()
        _unsaved_stops.clear()


def is_own_connection(reason: str) -> bool:
    """Whether a stop came from connections that failed, not from an answer of the archive."""
    return reason.endswith(_NO_CONNECTION)


class Stopped(SystemExit):
    """The site must not be asked now. A SystemExit, so that loops with `except Exception` do not swallow it."""

    hint = _STATUS_COMMAND

    def __init__(self, site: str, message: str) -> None:
        super().__init__(3)
        self.site = site
        self.message = message

    def __reduce__(self) -> tuple[type["Stopped"], tuple[str, str]]:
        return type(self), (self.site, self.message)  # by default it would be rebuilt from the exit code


class SiteLimit(Limits):
    site: str
    from_project: tuple[str, ...]  # fields set for this site in rodokmen.toml
    raised: tuple[str, ...]  # fields where the site keeps its own value or floor against [brake] of the project


class DailyViews(Frozen):
    """A site with a limit of images and pages in the browser per day."""

    site: str
    seen: int
    limit: int


class StoppedSite(Frozen):
    site: str
    until: float
    until_text: str  # local time as in the messages
    reason: str
    since: str | None
    order: int  # which refusal within the window it was


class RecentSite(Frozen):
    """A site that is not stopped, but its refusals still prolong the next stop."""

    site: str
    refusals: int
    last: float
    last_text: str
    next_stop_s: int


class UnreadableSite(Frozen):
    """A site whose state cannot be read; it may be stopped."""

    site: str
    reason: str


class CacheStat(Frozen):
    site: str
    since: str | None
    downloaded: int
    downloaded_mb: float
    from_cache: int
    saved_mb: float
    saved_share: float  # 0-1: downloads the archive was spared


class BrakeStatus(Limits):
    hook_timeout_s: int
    from_project: tuple[str, ...]  # common fields set in rodokmen.toml
    limits: tuple[SiteLimit, ...]  # sites with limits of their own
    daily: tuple[DailyViews, ...]
    forbidden: tuple[str, ...]  # sites closed to scripts, wholly or but for some paths
    stopped: tuple[StoppedSite, ...]
    recent: tuple[RecentSite, ...]
    unreadable: tuple[UnreadableSite, ...]
    cache: tuple[CacheStat, ...]
    state_dir: FilePath | None  # None = only in the memory of this process


class Brake:
    """Safe to share between threads."""

    def __init__(self, rules: Rules, store: StateStore, clock: Clock, err: TextIO | None = None) -> None:
        self._rules = rules
        self._store = store
        self._clock = clock
        self._err = err  # None = sys.stderr at the time of the message

    # --- before a request ---

    def wait(self, target: str, *, image: bool | None = None) -> None:
        """Wait for a free slot; `target` is a URL or a bare host. A banned URL or a stopped site raises Stopped."""
        if "://" in target:
            self._check_ban(target)
        group = self._rules.group_for(target)
        if group is None:
            return
        if self._rules.is_image(target) if image is None else image:
            self._count_view(group)
            self._wait_for_slot(group, "next_image", group.image_s)
        else:
            self._wait_for_slot(group, "next_request", group.request_s)

    def wait_browser(self, target: str, reader: str | None = None, *, max_wait_s: float | None = None) -> None:
        """Before a page in the browser: also for sites closed to scripts, but never on a forbidden or stopped one.

        A site is read by one `reader` at a time, and every page holds it for them again; None = nobody to tell apart,
        such as a person in the terminal. A wait over `max_wait_s` is refused before it takes a slot or a view."""
        group = self._rules.group_for(target)
        if group is None:
            return
        if group.rule is not None and group.rule.access is Access.FORBIDDEN:
            self._raise_banned(group.rule)
        self._check_stop(group.key)
        if reader is not None:
            self._claim(group.key, reader)
        if max_wait_s is not None:
            with self._locked(group.key) as h:
                self._check_queue(group, h.state.next_request, max_wait_s)
        self._count_view(group)
        self._wait_for_slot(group, "next_request", max(group.browser_s, group.request_s), max_wait_s)

    def _check_queue(self, group: SiteGroup, slot: float, max_wait_s: float) -> None:
        wait = slot - self._clock.now()
        if max_wait_s < wait <= _MAX_AHEAD_S:  # a later one is a damaged state, which the wait takes care of
            raise RodokmenError(
                "queue", f"Na {group.key} je fronta ještě {wait:.0f} s.", "zkus tentýž krok až potom, nic jiného neměň."
            )

    def _claim(self, key: str, reader: str) -> None:
        try:
            other = self._store.claim(key, reader, self._clock.now(), _READING_S)
        except OSError as exc:
            raise self._unusable(key, exc) from exc
        if other is not None:
            who, last = other
            raise RodokmenError(
                "being_read",
                f"{key} teď čte jiná session ({who[:8]}), poslední stránku otevřela v {self._time_text(last)}.",
                "dělej zatím jinou práci; když žádnou další neotevře, bude volno v "
                f"{self._time_text(last + _READING_S)}. Kdo dočetl dřív, uvolní web: rodokmen brake release {key}",
            )

    def release(self, host: str, reader: str) -> bool:
        """`reader` has finished with the site; returns whether it was theirs."""
        group = self._rules.group_for(host)
        return group is not None and self._store.release(group.key, reader)

    def _count_view(self, group: SiteGroup) -> None:
        """Before the wait: whoever is refused for the day does not take a slot. A stopped site counts nothing."""
        limit = group.views_per_day
        if limit is None:
            return
        self._check_stop(group.key)
        try:
            is_free = self._store.add_view(group.key, self._local("%Y-%m-%d"), limit)
        except OSError as exc:
            raise self._unusable(group.key, exc) from exc
        if not is_free:
            message = (
                f"slusne: {group.key}: dnešní limit {limit} snímků a stránek je vyčerpaný, další až zítra. "
                "Archiv po větším počtu blokuje celou síť.\n"
                "Neobcházej to (jiný nástroj, prohlížeč, jiný postup) a dělej zatím jinou práci. "
                f"Stav: {_STATUS_COMMAND}"
            )
            self._print(message)
            raise Stopped(group.key, message)

    def _check_ban(self, url: str) -> None:
        rule = self._rules.check_ban(url)
        if rule is not None:
            self._raise_banned(rule)

    def _raise_banned(self, rule: SiteRule) -> NoReturn:
        message = f"slusne: {rule.message or f'{rule.name} ({rule.suffix}) – tenhle web nepoužívej.'}"
        self._print(message)
        raise Stopped(rule.suffix, message)

    def _wait_for_slot(
        self,
        group: SiteGroup,
        field: Literal["next_request", "next_image"],
        spacing: float,
        max_wait_s: float | None = None,
    ) -> None:
        self._check_stop_elsewhere(group.key)
        with self._locked(group.key) as h:
            state, now = h.state, self._clock.now()
            stopped = _is_stopped(state, now)
            reserved = state.next_request if field == "next_request" else state.next_image
            damaged = reserved > now + _MAX_AHEAD_S + max(group.request_s, group.image_s, group.browser_s)
            slot = now if damaged else max(now, reserved)
            if not stopped:
                if max_wait_s is not None:
                    self._check_queue(group, slot, max_wait_s)
                h.save(evolve(state, **{field: slot + spacing}, stop=None))
        if stopped:
            self._raise_stopped(group.key, state)
        if damaged:
            self._print(
                f"slusne: stav webu {group.key} je poškozený: další dotaz by směl jít až od "
                f"{self._time_text(reserved)}. Ten čas neberu v úvahu."
            )
        if slot - now > _LONG_WAIT_S:
            self._print(f"slusne: na {group.key} se čeká ve frontě do {self._time_text(slot)} ({slot - now:.0f} s).")
        if slot > now:  # without the lock: the slot is ours and the others may reserve the next ones
            self._clock.sleep(slot - now)
            self._check_stop(group.key)  # another thread or process may have been refused meanwhile

    def _check_stop(self, key: str) -> None:
        self._check_stop_elsewhere(key)
        with self._locked(key) as h:
            state = h.state
        if _is_stopped(state, self._clock.now()):
            self._raise_stopped(key, state)

    def _check_stop_elsewhere(self, key: str) -> None:
        stopped = self._stop_elsewhere(key)
        if stopped is not None:
            self._raise_stopped(key, stopped)

    def _stop_elsewhere(self, key: str) -> BrakeState | None:
        """A running stop which our own state does not hold: an unsaved one, one that we can only read, or one of
        the original skill."""
        now = self._clock.now()
        others = (self._store.read_shared(key), self._store.read_skill(key))
        return self._unsaved_stop(key) or next((state for state in others if _is_stopped(state, now)), None)

    def _unsaved_stop(self, key: str) -> BrakeState | None:
        with _lock:
            state = _unsaved_stops.get(key)
        return state if state is not None and _is_stopped(state, self._clock.now()) else None

    # --- after a request ---

    def check_response(
        self, host: str, status: int, *, image: bool, body: bytes | None, path: str | None, complete: bool = True
    ) -> None:
        """Stop the site when the response is a refusal. `body` only for a page that may announce a block.

        `complete=False`: the connection broke after the headers, so it does not end the row of failed ones."""
        group = self._rules.group_for(host)
        if group is None:
            return
        if complete:
            self._forget_failures(group.key)
        if status == 403 and path and self._rules.licence_403(host, path):
            self._print(
                f"slusne: HTTP 403 u {host} – dílo není veřejně dostupné (licence), nejde o blokaci; web nezastavuji. "
                "Neveřejná díla jdou číst jen v badatelně knihovny."
            )
            return
        image_403_stops = group.rule is not None and group.rule.image_403_stops
        if status in (429, 503) or (status == 403 and (not image or image_403_stops)):
            self.stop(host, f"HTTP {status}")
        ban = group.rule.ban_pattern() if group.rule else None
        if ban and body and ban.search(body):
            self.stop(host, "stránka hlásí zablokování")

    def connection_failed(self, host: str, exc: BaseException) -> None:
        """Count a failed connection; the third in a row stops the site.

        Counted on the disk, because many commands make one request and end; in the process too, if that fails."""
        group = self._rules.group_for(host)
        if group is None:
            return
        with _lock:
            failures = _failures[group.key] = _failures.get(group.key, 0) + 1
        with contextlib.suppress(OSError):  # then at least the count of this process
            failures = max(failures, self._store.add_failure(group.key, self._clock.now(), _FAILURES_EXPIRE_S))
        if failures >= _FAILURES_TO_STOP:
            self.stop(
                host,
                f"3 nepovedená spojení za sebou ({type(exc).__name__}) {_NO_CONNECTION}",
            )

    def _forget_failures(self, key: str | None) -> None:
        with _lock:
            if key is None:
                _failures.clear()
            else:
                _failures.pop(key, None)
        with contextlib.suppress(OSError):
            self._store.forget_failures(key)

    def count(self, host: str, size: int, *, from_disk: bool) -> None:
        """Statistics: an image taken from the cache, or downloaded and stored there."""
        group = self._rules.group_for(host)
        if group is None:
            return
        with contextlib.suppress(OSError), self._store.locked(group.key) as h:
            s = h.state
            if from_disk:
                s = evolve(s, from_cache=s.from_cache + 1, saved_mb=round(s.saved_mb + size / _MB, 2))
            else:
                s = evolve(s, downloaded=s.downloaded + 1, downloaded_mb=round(s.downloaded_mb + size / _MB, 2))
            h.save(evolve(s, counted_since=s.counted_since or self._local("%Y-%m-%d")))

    # --- stops ---

    def stop(self, host: str, reason: str) -> NoReturn:
        """Stop the site for all processes, longer with every refusal within the window."""
        group = self._rules.group_for(host)
        if group is None:
            raise RodokmenError(
                "not_braked", f"{host} brzda nehlídá (vlastní web, localhost…) – není co zastavit.", _STATUS_COMMAND
            )
        self._forget_failures(group.key)  # after the stop the site gets three attempts again
        state = self._refused(BrakeState(), reason, group)
        try:
            with self._store.locked(group.key) as h:
                if _is_stopped(h.state, self._clock.now()):
                    state = h.state  # the answer to a parallel request, not another refusal
                else:
                    state = self._refused(h.state, reason, group)
                    h.save(state)
        except OSError as exc:  # this process has to stop even so
            unsaved = self._unsaved_stop(group.key)
            if unsaved is None:
                with _lock:
                    _unsaved_stops[group.key] = state
                self._print(f"slusne: Stopku se nepodařilo zapsat ({_reason(exc)}), ostatní procesy o ní nevědí.")
            state = unsaved or state
        self._store.tell_skill(group.key, lambda known: _with_stop(known, state))
        self._raise_stopped(group.key, state)

    def _refused(self, state: BrakeState, reason: str, group: SiteGroup) -> BrakeState:
        now = self._clock.now()
        refusals = (*self._recent(state, now), now)
        return evolve(
            state,
            stop=now + _stop_length(group, len(refusals)),
            reason=reason,
            when=self._local("%Y-%m-%d %H:%M"),
            refusals=refusals,
            order=len(refusals),
        )

    def unblock(self, site: str | None) -> list[str]:
        """Cancel the stop of `site` (None = of all) and return the unblocked sites. The last refusal is forgotten:
        it was our mistake and must not prolong the next stop."""
        group = self._rules.group_for(site) if site is not None else None
        names = None if site is None else {site, group.key if group else site}
        with _lock:
            unblocked = {key for key in _unsaved_stops if names is None or key in names}
            for key in unblocked:
                del _unsaved_stops[key]
        for name in names or (None,):
            self._forget_failures(name)
        keys = self._store.keys()
        problems: list[str] = []
        for key in keys if names is None else sorted(names.intersection(keys)):
            try:
                with self._store.locked(key) as h:
                    if h.state.stop:
                        h.save(_unblocked(h.state))
                        unblocked.add(key)
            except OSError as exc:  # the other sites do not wait for this one
                problems.append(f"{key} ({_reason(exc)})")
        skill = self._store.skill.keys() if self._store.skill else []
        for key in skill if names is None else sorted(names.intersection(skill)):
            if self._store.read_skill(key).stop:
                self._store.tell_skill(key, _unblocked)
                if self._store.read_skill(key).stop:
                    problems.append(f"{key} (stopka původního skillu)")
                else:
                    unblocked.add(key)
        shared = self._store.shared_keys()
        for key in shared if names is None else sorted(names.intersection(shared)):
            if _is_stopped(self._store.read_shared(key), self._clock.now()):
                problems.append(f"{key} (stopka je v {self._store.shared}, kam tenhle proces nemůže zapisovat)")
        if problems:
            done = f" Odblokováno: {', '.join(sorted(unblocked))}." if unblocked else ""
            raise RodokmenError(
                "brake_state",
                f"Stav brzdy nejde změnit: {', '.join(problems)}.{done}",
                f"Zkontroluj složku {self._store.shared or self._store.folder} (práva, místo na disku).",
            )
        return sorted(unblocked)

    # --- status ---

    def status(self) -> BrakeStatus:
        now, own, shared = self._clock.now(), self._store.keys(), self._store.shared_keys()
        with _lock:
            keys = sorted({*own, *shared, *(self._store.skill.keys() if self._store.skill else ()), *_unsaved_stops})
        stopped: list[StoppedSite] = []
        recent: list[RecentSite] = []
        unreadable: list[UnreadableSite] = []
        cache: list[CacheStat] = []
        for key in keys:
            if key in shared:
                try:
                    self._store.check_shared(key)
                except OSError as exc:
                    unreadable.append(UnreadableSite(site=key, reason=_reason(exc)))
                    if key not in own:
                        continue
            state = self._stop_elsewhere(key)
            try:
                state = state or (self._store.read(key) if key in own else self._store.read_shared(key))
            except OSError as exc:
                unreadable.append(UnreadableSite(site=key, reason=_reason(exc)))
                continue
            refusals = self._recent(state, now)
            if state.stop is not None and state.stop > now:
                stopped.append(
                    StoppedSite(
                        site=key,
                        until=state.stop,
                        until_text=self._time_text(state.stop),
                        reason=state.reason or "",
                        since=state.when,
                        order=state.order or 1,
                    )
                )
            elif refusals:
                recent.append(
                    RecentSite(
                        site=key,
                        refusals=len(refusals),
                        last=refusals[-1],
                        last_text=self._time_text(refusals[-1]),
                        next_stop_s=_stop_length(self._rules.group_for(key) or self._rules.limits(), len(refusals) + 1),
                    )
                )
            images = state.downloaded + state.from_cache
            if images:
                cache.append(
                    CacheStat(
                        site=key,
                        since=state.counted_since,
                        downloaded=state.downloaded,
                        downloaded_mb=state.downloaded_mb,
                        from_cache=state.from_cache,
                        saved_mb=state.saved_mb,
                        saved_share=state.from_cache / images,
                    )
                )
        return BrakeStatus(
            **self._rules.limits().model_dump(),
            hook_timeout_s=self._rules.hook_timeout_s,
            from_project=self._rules.from_project,
            limits=self._limits(),
            daily=self._daily(),
            forbidden=tuple(site.suffix for site in self._rules.sites if site.bans_scripts),
            stopped=tuple(stopped),
            recent=tuple(recent),
            unreadable=tuple(unreadable),
            cache=tuple(cache),
            state_dir=self._store.folder,
        )

    def _limits(self) -> tuple[SiteLimit, ...]:
        """Only sites where something differs from the common pace."""
        common = self._rules.limits()
        found: list[SiteLimit] = []
        for site in self._rules.sites:
            limits = self._rules.limits(site)
            raised = tuple(
                field
                for field in self._rules.from_project
                if field in Pace.model_fields
                and field not in site.from_project
                and getattr(limits, field) != getattr(common, field)
            )
            if limits != common or site.from_project:
                found.append(
                    SiteLimit(site=site.suffix, from_project=site.from_project, raised=raised, **limits.model_dump())
                )
        return tuple(found)

    def _daily(self) -> tuple[DailyViews, ...]:
        """By the state file: a site without a group has one for every host, so each known host stands alone.

        A common limit of the project is shown only where something was seen."""
        found: list[DailyViews] = []
        for site in self._rules.sites:
            limit = self._rules.limits(site).views_per_day
            if limit is None:
                continue
            for key in (site.suffix,) if site.suffix_group else (site.hosts or (site.suffix,)):
                try:
                    seen = self._store.views(key, self._local("%Y-%m-%d"))
                except OSError:  # `unreadable` tells about the folder
                    seen = 0
                if seen or site.views_per_day is not None:
                    found.append(DailyViews(site=key, seen=seen, limit=limit))
        return tuple(found)

    # --- helpers ---

    @contextlib.contextmanager
    def _locked(self, key: str) -> Generator[StateHandle]:
        """A failure of the state is not an OSError: loops that retry connections would take it for one of theirs."""
        try:
            with self._store.locked(key) as h:
                yield h
        except OSError as exc:
            raise self._unusable(key, exc) from exc

    def _unusable(self, key: str, exc: OSError) -> RodokmenError:
        return RodokmenError(
            "brake_state",
            f"Stav brzdy pro {key} nejde přečíst nebo zapsat, proto se na web nic neposlalo. ({_reason(exc)})",
            f"Zkontroluj složku {self._store.folder} (práva, místo na disku).",
        )

    def _recent(self, state: BrakeState, now: float) -> tuple[float, ...]:
        return tuple(t for t in state.refusals if t > now - self._rules.window_s)

    def _raise_stopped(self, site: str, state: BrakeState) -> NoReturn:
        message = self._stop_message(site, state)
        with _lock:
            _failures.pop(site, None)  # also when another process has stopped the site
            announce = site not in _announced
            _announced.add(site)
        if announce:  # once, not from every thread of a download
            self._print(message)
        raise Stopped(site, message)

    def _stop_message(self, site: str, state: BrakeState) -> str:
        order = state.order or 1
        repeated = f", {order}. odmítnutí za 24 h" if order > 1 else ""
        # a site that did not answer has not refused us: our own connection may be down
        refusal = "" if is_own_connection(state.reason or "") else " Archiv dává najevo, že ho zatěžujeme."
        return (
            f"slusne: {site} je zastavený do {self._time_text(state.stop or 0)} ({state.reason or ''}{repeated})."
            f"{refusal}\n"
            "Nezkoušej to znovu dřív a nic neobcházej (jiný nástroj, prohlížeč, jiný postup). "
            "Do té doby dělej jinou práci.\n"
            f"Uživateli řekni, co se stalo. Stav: {_STATUS_COMMAND}"
        )

    def _time_text(self, t: float) -> str:
        """`HH:MM` today, otherwise with the date."""
        today = self._clock.local(self._clock.now())
        try:
            at = self._clock.local(t)
        except (OverflowError, ValueError, OSError):
            return INVALID_TIME
        if at[:3] == today[:3]:
            return time.strftime("%H:%M", at)
        return f"{at.tm_mday}. {at.tm_mon}. {at.tm_hour}:{at.tm_min:02d}"

    def _local(self, fmt: str) -> str:
        return time.strftime(fmt, self._clock.local(self._clock.now()))

    def _print(self, message: str) -> None:
        with contextlib.suppress(OSError, ValueError):  # a closed stderr must not replace the Stopped that follows
            print(message, file=sys.stderr if self._err is None else self._err)


def _with_stop(state: BrakeState, stopped: BrakeState) -> BrakeState:
    """`state` with the stop of `stopped`, unless its own is longer."""
    if (state.stop or 0) >= (stopped.stop or 0):
        return state
    return evolve(state, **{name: getattr(stopped, name) for name in ("stop", "reason", "when", "refusals", "order")})


def _unblocked(state: BrakeState) -> BrakeState:
    return evolve(state, stop=None, refusals=state.refusals[:-1])


def _is_stopped(state: BrakeState, now: float) -> bool:
    return state.stop is not None and state.stop > now


def _reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def _stop_length(limits: Limits, refusals: int) -> int:
    return limits.stops_s[min(refusals, len(limits.stops_s)) - 1]
