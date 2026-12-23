"""Log of network requests: one `network` entry in the log of the project for each of them."""

import sys
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlunsplit
from zoneinfo import ZoneInfo

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import SearchId
from rodokmen.model.log import NetworkLog
from rodokmen.net.clock import Clock
from rodokmen.net.rules import split_address
from rodokmen.research.current import current_search
from rodokmen.storage.log import append_log

_ZONE = ZoneInfo("Europe/Prague")
_URL_SAFE = "!#$%&'()*+,/:;=?@[]"  # besides letters, digits and _.-~; a space and the like get encoded

_lock = threading.Lock()
_reported: set[str] = set()  # kinds of problems already printed


def log_network(root: Path | None, url: str, clock: Clock) -> None:
    """Log the request in the project at `root`; without a project nothing.

    The log must never stop a download: an error is only printed, each kind once per process."""
    if root is None:
        return
    try:
        at = datetime.fromtimestamp(clock.now(), _ZONE)
        append_log(root, NetworkLog(event="network", at=at, url=url, search=_search(root)))
    except Exception as exc:  # not BaseException: a stop of the brake (SystemExit) has to get through
        _report("Deník síťových dotazů se nepodařilo zapsat", "stahování pokračuje", exc)


def loggable_url(address: str) -> str:
    """The whole address of what the user typed (with or without a scheme), rebuilt from its parts so that a user name
    or password never gets to the log. ValueError for a malformed one."""
    parts = split_address(address)
    host = (parts.hostname or "").rstrip(".")
    scheme = "http" if address.strip().lower().startswith("http:/") else "https"
    netloc = f"[{host}]" if ":" in host else host
    if parts.port is not None:
        netloc += f":{parts.port}"
    url = urlunsplit((scheme, netloc, parts.path or "/", parts.query, parts.fragment))
    return quote(url, safe=_URL_SAFE)


def reset_process_state() -> None:
    """For tests: print the next error again."""
    with _lock:
        _reported.clear()


def _search(root: Path) -> SearchId | None:
    """The current search; when it cannot be told, the request is logged without it."""
    try:
        return current_search(root)
    except (RodokmenError, OSError) as exc:
        _report("Aktuální hledání se nepodařilo zjistit", "dotaz se do deníku píše bez něj", exc)
        return None


def _report(problem: str, outcome: str, exc: Exception) -> None:
    with _lock:
        if problem in _reported:
            return
        _reported.add(problem)
    hint = f" Rada: {exc.hint}" if isinstance(exc, RodokmenError) and exc.hint else ""
    print(f"{problem} ({_reason(exc)}), {outcome}.{hint}", file=sys.stderr)


def _reason(exc: Exception) -> str:
    """One line: a validation error has several."""
    match exc:
        case RodokmenError():
            return exc.message
        case OSError(strerror=str(text)):
            return text
        case _:
            return type(exc).__name__
