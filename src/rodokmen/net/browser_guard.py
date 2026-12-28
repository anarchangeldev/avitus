"""Browser guard: a hook of Claude Code that brakes archives read in the browser (`rodokmen brake guard --browser`).

Before a step that loads something from an archive (PreToolUse) it waits for a free slot, exactly like
`rodokmen brake wait`, and refuses the step on a stopped archive, over the daily limit, on an archive another session
reads and when the wait would not fit into the time of the hook. Only a navigation has an address; for a click the
guard remembers what each tab shows, told by the results of the previous steps (PostToolUse).

Unlike the guard of commands (net/guard.py) it fails closed: Claude Code lets a step run when its hook crashes or
runs out of time, so every error here refuses the step, and an alarm of our own comes before the one of Claude Code.
"""

import contextlib
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, TextIO, cast

from rodokmen.net.guard import is_under, load_sites

FLAG = "--browser"
_FAMILIES = ("claude-in-chrome", "Claude_Browser")  # their tools and results are known here
_MARGIN_S = 5  # to answer before Claude Code gives the hook up
_START_S = 15  # until the real limit is known
_HOOK_COMMAND = f"brake guard {FLAG}"

_ALWAYS_LOAD = ("form_input", "javascript_tool", "file_upload", "upload_image")
_CLICKS = ("left_click", "double_click", "triple_click")
_MOVES = ("scroll", "scroll_to", "left_click_drag")
# keys that only edit a field; any other one may turn the page or send the form
_EDITING = ("backspace", "delete", "escape", "tab", "shift+tab", "cmd+a", "ctrl+a")

_TAB_LINE = re.compile(r'^\s*•\s*tabId (\S+): .*\("([^"\n]*)"\)\s*$', re.M)
_EXECUTED = re.compile(r"^- Executed on tabId: (\S+)\s*$", re.M)
_TAB_JSON = re.compile(r'"tabId":\s*"?([\w-]+)"?,(?:\s*"title":\s*"(?:[^"\\]|\\.)*",)?\s*"(?:origin|url)":\s*"([^"]*)"')
_CURRENT = ""  # the tab of a call that names none
_timer: threading.Timer | None = None

_ADVICE = "Brzda proti zablokování čeká před krokem na archivu sama, neobcházej ji (jiný nástroj, prohlížeč, postup)."


class Refused(Exception):
    """Why the step must not run."""


@dataclass(frozen=True)
class Step:
    tool: str  # without the name of the server
    input: dict[str, Any]

    @property
    def tab(self) -> str:
        return str(self.input.get("tabId") or _CURRENT)

    @property
    def action(self) -> str:
        """What a step of `computer` does; the name of the tool otherwise."""
        return str(self.input.get("action") or "") if self.tool == "computer" else self.tool

    @property
    def address(self) -> str:
        """Where the step goes, if it says so; "back" and "forward" stay in the tab."""
        url = str(self.input.get("url") or "").strip()
        return "" if url.lower() in ("back", "forward", "reload") else url


@dataclass
class Tabs:
    """The hosts shown by the tabs of one session, by the family of tools and the tab."""

    family: str
    hosts: dict[str, str] = field(default_factory=dict[str, str])

    def get(self, tab: str) -> str | None:
        return self.hosts.get(f"{self.family}|{tab}")

    def set(self, tab: str, address: str) -> None:
        self.hosts[f"{self.family}|{tab}"] = _host_of(address)


def main() -> None:
    """One call of the hook. Exit 2 refuses the step too, for the errors that leave no answer."""
    started = time.monotonic()
    _alarm(_START_S)
    try:
        code = serve(sys.stdin.buffer, sys.stdout, started)
        sys.stdout.flush()
    except BaseException as exc:
        _print_error(f"Hlídač prohlížeče selhal ({type(exc).__name__}), krok proto neproběhl.")
        code = 2
    _alarm(None)
    sys.exit(code)


def serve(stdin: BinaryIO, stdout: TextIO, started: float) -> int:
    event: dict[str, Any] = json.loads(stdin.read().decode("utf-8-sig"))
    if event.get("hook_event_name") == "PostToolUse":
        with contextlib.suppress(Exception):  # the step is over, there is nothing to refuse
            _remember(event)
        return 0
    try:
        _before(event, started)
    except Refused as exc:
        reason = str(exc)
    except Exception as exc:  # fails closed, see the module
        reason = f"chyba hlídače ({type(exc).__name__}: {exc}), krok proto neproběhl"
    else:
        return 0
    answer = {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"Hlídač prohlížeče: {reason}\n{_ADVICE}",
    }
    stdout.write(json.dumps({"hookSpecificOutput": answer}) + "\n")
    return 0


def steps_of(tool: str, tool_input: dict[str, Any]) -> list[Step]:
    name = tool.rsplit("__", 1)[-1]
    if name != "browser_batch":
        return [Step(name, tool_input)]
    actions: Any = tool_input.get("actions") or []
    if isinstance(actions, str):  # the browser takes the list written as text too
        actions = json.loads(actions)
    return [Step(str(a["name"]).rsplit("__", 1)[-1], a.get("input") or {}) for a in actions]


def loading(steps: list[Step]) -> list[Step]:
    """The steps that make the page ask its server; looking at it (a screenshot, zoom, text) does not."""
    return [step for i, step in enumerate(steps) if _loads(step, steps[i + 1 :])]


def _loads(step: Step, following: list[Step]) -> bool:
    action = step.action
    if action in _CLICKS:
        # a click into a field that is filled at once only puts the cursor there
        return next((after.action for after in following if after.action != "screenshot"), None) != "type"
    if action == "type":
        return "\n" in str(step.input.get("text") or "")
    if action == "key":
        return any(key.lower() not in _EDITING for key in str(step.input.get("text") or "").split())
    return action in _ALWAYS_LOAD or action in _MOVES or bool(step.input.get("url"))


def _before(event: dict[str, Any], started: float) -> None:
    tool = str(event["tool_name"])
    tool_input: dict[str, Any] = event.get("tool_input") or {}
    cwd = Path(event.get("cwd") or ".")
    watched = load_sites(cwd).watched
    family = tool.split("__")[1] if tool.count("__") >= 2 else ""
    if family not in _FAMILIES:
        _refuse_unknown_browser(tool_input, watched)
        return
    steps = loading(steps_of(tool, tool_input))
    if not steps or all(step.address and not is_under(_host_of(step.address), watched) for step in steps):
        _note_addresses(event, family, steps)
        return

    from rodokmen.net.state import StateStore

    store, session = StateStore.default(), _session(event)
    tabs = Tabs(family, store.tabs(session))
    targets: list[str] = []
    for step in steps:
        if step.address:
            tabs.set(step.tab, step.address)
        host = tabs.get(step.tab)
        if host is None:  # a tab nobody has told us about: the archive this session reads, if any
            host = store.read_by(session, time.time()) or (_host_of(targets[-1]) if targets else None)
        if host is not None and is_under(host, watched):
            targets.append(step.address or host)
    if len(targets) > 1:
        raise Refused(
            f"dávka má {len(targets)} načtení z archivu ({', '.join(_host_of(target) for target in targets)}), "
            "smí mít jedno. Rozděl ji: v každé dávce jedno otevření, klik, posun, klávesa, formulář nebo skript, "
            "k tomu kolik chceš snímků obrazovky, přiblížení (zoom) a čtení textu."
        )
    if targets:
        _wait(targets[0], cwd, session, started)
    store.remember_tabs(session, tabs.hosts)


def _wait(target: str, cwd: Path, session: str, started: float) -> None:
    from rodokmen.commands.brake import open_brake, run_brake_wait
    from rodokmen.errors import RodokmenError
    from rodokmen.net.brake import Stopped

    try:
        configured = open_brake(cwd).rules.hook_timeout_s
        limit = min([configured, *_limits_in_settings(cwd)]) - _MARGIN_S
        left = limit - (time.monotonic() - started)
        _alarm(max(left, 0.1))
        run_brake_wait(cwd, target, reader=session, max_wait_s=max(left - _MARGIN_S, 0))
    except Stopped as exc:
        raise Refused(exc.message) from exc
    except RodokmenError as exc:
        raise Refused(f"{exc.message} {exc.hint or ''}".strip()) from exc


def _refuse_unknown_browser(tool_input: dict[str, Any], watched: tuple[str, ...]) -> None:
    """Another browser: its tabs are not known here, so an archive is not to be opened there at all."""
    for address in re.findall(r"https?://[^\s\"'<>]+", json.dumps(tool_input)):
        if is_under(_host_of(address), watched):
            raise Refused(
                f"{_host_of(address)} čti jen v Claude in Chrome nebo ve vestavěném prohlížeči, jinde brzda nečeká."
            )


def _note_addresses(event: dict[str, Any], family: str, steps: list[Step]) -> None:
    """Of sites that are not archives; an error here must not stop the work on them."""
    addressed = [step for step in steps if step.address]
    if not addressed:
        return
    with contextlib.suppress(Exception):
        from rodokmen.net.state import StateStore

        store, session = StateStore.default(), _session(event)
        tabs = Tabs(family, store.tabs(session))
        for step in addressed:
            tabs.set(step.tab, step.address)
        store.remember_tabs(session, tabs.hosts)


# --- after a step ---


def _remember(event: dict[str, Any]) -> None:
    family = str(event["tool_name"]).split("__")[1]
    shown = shown_tabs(_text_of(event.get("tool_response")))
    if family not in _FAMILIES or not shown:
        return
    from rodokmen.net.state import StateStore

    store, session = StateStore.default(), _session(event)
    tabs = Tabs(family, store.tabs(session))
    for tab, address in shown.items():
        tabs.set(tab, address)
    store.remember_tabs(session, tabs.hosts)


def shown_tabs(text: str) -> dict[str, str]:
    """Addresses by tab from the end of a result; the tab the step ran in also as the one of a call without a tab."""
    start = text.rfind("Tab Context:")
    if start < 0:
        return {tab: address for tab, address in _TAB_JSON.findall(text) if address}
    context = text[start:]
    tabs: dict[str, str] = dict(_TAB_LINE.findall(context))
    executed = _EXECUTED.search(context)
    if executed and executed[1] in tabs:
        tabs[_CURRENT] = tabs[executed[1]]
    return tabs


def _text_of(response: object) -> str:
    if isinstance(response, str):
        return response
    if isinstance(response, list):
        return "\n".join(_text_of(part) for part in cast("list[object]", response))
    if isinstance(response, dict):
        parts = cast("dict[str, object]", response)
        return _text_of(parts.get("text") or parts.get("content") or "")
    return ""


# --- helpers ---


def _host_of(address: str) -> str:
    from rodokmen.net.rules import split_address

    return (split_address(address).hostname or "").rstrip(".")


def _session(event: dict[str, Any]) -> str:
    """The same as CLAUDE_CODE_SESSION_ID of its commands, so that `rodokmen brake release` finds the reading."""
    session = str(event.get("session_id") or "")
    if not session:
        raise ValueError("chybí session_id")
    return session


def hooks_in_settings(cwd: Path) -> list[dict[str, Any]]:
    """This hook as the project has it in its settings, before a step."""
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    folders = [Path(project)] if project else [cwd, *cwd.resolve().parents]
    found: list[dict[str, Any]] = []
    for path in (folder / ".claude" / name for folder in folders for name in ("settings.json", "settings.local.json")):
        with contextlib.suppress(Exception):
            groups: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
            found += [hook for group in groups for hook in group["hooks"] if _HOOK_COMMAND in hook.get("command", "")]
    return found


def _limits_in_settings(cwd: Path) -> list[float]:
    """A `timeout` shorter than the one in rodokmen.toml would end the hook before it answers."""
    timeouts: list[Any] = [hook.get("timeout") for hook in hooks_in_settings(cwd)]
    return [float(timeout) for timeout in timeouts if isinstance(timeout, int | float)]


def _alarm(seconds: float | None) -> None:
    """End the hook after so many seconds from now, whatever was set before; `None` lets it be."""
    global _timer
    if _timer is not None:
        _timer.cancel()
    _timer = None if seconds is None else threading.Timer(seconds, _out_of_time)
    if _timer is not None:
        _timer.daemon = True
        _timer.start()


def _out_of_time() -> None:
    _print_error("Hlídač prohlížeče nestihl odpovědět, krok proto neproběhl. Zkus ho za chvíli znovu.")
    os._exit(2)


def _print_error(message: str, write: Callable[[int, bytes], int] = os.write) -> None:
    with contextlib.suppress(OSError):
        write(2, f"{message}\n{_ADVICE}\n".encode())
