"""The browser guard: what waits, what is refused, and that no error of its own lets a step through."""

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from rodokmen.commands import brake as brake_commands
from rodokmen.net import browser_guard
from rodokmen.net.browser_guard import Step, loading, serve, shown_tabs, steps_of
from rodokmen.net.clock import FakeClock
from rodokmen.net.state import BrakeState, StateStore

CHROME, PANE = "mcp__claude-in-chrome__", "mcp__Claude_Browser__"
SITE = "archiv.invalid"
PAGE = f"https://www.{SITE}/kniha/1"
KEY = f"www.{SITE}"


def use_state(monkeypatch: pytest.MonkeyPatch, folder: Path | None) -> None:
    def default() -> StateStore:
        return StateStore(folder)

    monkeypatch.setattr(StateStore, "default", default)


def no_alarm(_seconds: float) -> None:
    """The alarm would end the process of the tests."""


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "brake"
    path.mkdir()
    use_state(monkeypatch, path)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return path


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock(time.time())
    monkeypatch.setattr(brake_commands, "SystemClock", lambda: fake)
    monkeypatch.setattr(browser_guard, "_alarm", no_alarm)
    return fake


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "project"
    path.mkdir()
    configure(path)
    return path


def configure(root: Path, extra: str = "") -> None:
    site = f'[archives."{SITE}"]\nname = "Archiv"\naccess = "browser"\nchecked = 2026-12-01\n'
    (root / "rodokmen.toml").write_text(f'data_format = 1\nname = "Test"\n{site}{extra}', encoding="utf-8")


class Session:
    def __init__(self, cwd: Path, id: str = "sezeni-1") -> None:
        self.cwd, self.id = cwd, id

    def event(self, tool: str, tool_input: dict[str, Any], **more: object) -> bytes:
        event = {"session_id": self.id, "cwd": str(self.cwd), "tool_name": tool, "tool_input": tool_input}
        return json.dumps(event | {"hook_event_name": "PreToolUse"} | more).encode()

    def before(self, tool: str, **tool_input: object) -> str | None:
        """The reason of a refusal, or None."""
        out = io.StringIO()
        assert serve(io.BytesIO(self.event(tool, tool_input)), out, time.monotonic()) == 0
        if not out.getvalue():
            return None
        answer = json.loads(out.getvalue())["hookSpecificOutput"]
        assert answer["hookEventName"] == "PreToolUse" and answer["permissionDecision"] == "deny"
        return answer["permissionDecisionReason"]

    def batch(self, *steps: tuple[str, dict[str, Any]], browser: str = CHROME) -> str | None:
        return self.before(f"{browser}browser_batch", actions=[{"name": name, "input": input} for name, input in steps])

    def after(self, tool: str, text: str) -> None:
        out = io.StringIO()
        response = [{"type": "text", "text": text}]
        raw = self.event(tool, {}, hook_event_name="PostToolUse", tool_response=response)
        assert serve(io.BytesIO(raw), out, time.monotonic()) == 0 and out.getvalue() == ""


@pytest.fixture
def session(root: Path, folder: Path, clock: FakeClock) -> Session:
    return Session(root)


def context(tab: str, address: str, title: str = "Kniha") -> str:
    tabs = f'- Available tabs:\n  • tabId {tab}: "{title}" ("{address}")'
    return f"text\n\n\nTab Context:\n- Executed on tabId: {tab}\n{tabs}"


def click(tab: str = "7", action: str = "left_click", **more: object) -> tuple[str, dict[str, Any]]:
    return "computer", {"action": action, "tabId": tab, **more}


def go(url: str = PAGE, tab: str = "7") -> tuple[str, dict[str, Any]]:
    return "navigate", {"url": url, "tabId": tab}


# --- waiting ---


def test_navigation_waits_and_is_logged(session: Session, clock: FakeClock, root: Path) -> None:
    assert session.before(f"{CHROME}navigate", url=PAGE, tabId=7) is None
    assert clock.slept == []
    assert session.before(f"{CHROME}navigate", url=f"{PAGE}2", tabId=7) is None
    assert clock.slept == [10.0]
    logged = "".join(p.read_text(encoding="utf-8") for p in (root / "log").rglob("*.jsonl"))
    assert logged.count(f"{PAGE}") == 2


def test_click_is_braked_by_the_tab(session: Session, clock: FakeClock) -> None:
    session.before(f"{CHROME}navigate", url=PAGE, tabId=7)
    session.before(f"{CHROME}navigate", url="http://localhost:4321/", tabId=8)
    assert session.batch(click("8")) is None and session.batch(click("8"), click("8")) is None
    assert clock.slept == []
    assert session.batch(click("7"), click("7", "screenshot")) is None
    assert clock.slept == [10.0]


def test_tab_follows_the_result_of_the_last_step(session: Session, clock: FakeClock) -> None:
    session.before(f"{PANE}navigate", url="https://vyhledavac.invalid/")
    session.after(f"{PANE}computer", context("tab-1", PAGE, 'Kniha ("x")'))  # a click on a link led to the archive
    session.before(f"{PANE}computer", action="left_click")
    session.before(f"{PANE}computer", action="left_click", tabId="tab-1")
    assert clock.slept == [10.0]
    session.after(f"{PANE}computer", context("tab-1", "https://jiny.invalid/"))
    session.before(f"{PANE}computer", action="left_click", tabId="tab-1")
    assert clock.slept == [10.0]


def test_unknown_tab_counts_as_the_archive_the_session_reads(session: Session, clock: FakeClock) -> None:
    assert session.batch(click("9")) is None
    assert clock.slept == []  # reads nothing yet
    session.before(f"{CHROME}navigate", url=PAGE, tabId=7)
    session.batch(click("9"))
    assert clock.slept == [10.0]


def test_looking_does_not_wait(session: Session, clock: FakeClock) -> None:
    session.before(f"{CHROME}navigate", url=PAGE, tabId=7)
    look = [click(action=action) for action in ("screenshot", "zoom", "wait")] + [("get_page_text", {"tabId": 7})]
    assert session.batch(*look) is None
    assert session.before(f"{CHROME}read_page", tabId=7) is None
    assert clock.slept == []


def test_sites_that_are_not_archives_do_not_wait(session: Session, clock: FakeClock, folder: Path) -> None:
    for _ in range(2):
        assert session.batch(go("https://jiny.invalid/"), click(), click()) is None
    assert clock.slept == [] and not list(folder.glob("*.json"))


# --- batches ---


def names(*steps: tuple[str, dict[str, Any]]) -> list[str]:
    return [step.action for step in loading([Step(tool, input) for tool, input in steps])]


def test_what_loads() -> None:
    assert names(click(), click(action="type", text="45"), click(action="key", text="Return")) == ["key"]
    assert names(click(action="triple_click"), click(action="type", text="45\n")) == ["type"]
    assert names(click(action="key", text="Backspace cmd+a Delete")) == []
    assert names(click(action="key", text="Right")) == ["key"]
    assert names(click(), click(action="screenshot"), click(action="scroll")) == ["left_click", "scroll"]
    assert names(click(action="left_click_drag"), ("form_input", {}), ("javascript_tool", {"action": "x"})) == [
        "left_click_drag",
        "form_input",
        "javascript_tool",
    ]
    assert names(go(), go("back"), ("preview_start", {"name": "web"}), ("find", {}), click(action="hover")) == [
        "navigate",
        "navigate",
    ]


def test_batch_may_load_one_page_of_an_archive(session: Session, clock: FakeClock, folder: Path) -> None:
    for steps in ([go(), go(f"{PAGE}2")], [go(), click()], [go(), click("9")]):
        reason = session.batch(*steps)
        assert reason is not None and "2 načtení" in reason and KEY in reason
    assert not (folder / f"{KEY}.json").exists()  # nothing was taken
    assert session.batch(go(), click(action="wait"), click(action="screenshot")) is None


def test_batch_as_text_is_read_too(session: Session) -> None:
    actions = json.dumps([{"name": name, "input": input} for name, input in (go(), click())])
    assert session.before(f"{CHROME}browser_batch", actions=actions) is not None
    assert [step.tool for step in steps_of(f"{CHROME}browser_batch", {"actions": actions})] == ["navigate", "computer"]


# --- refusals ---


def test_stopped_archive(session: Session, folder: Path, clock: FakeClock) -> None:
    with StateStore(folder).locked(KEY) as h:
        h.save(BrakeState(stop=clock.now() + 1000, reason="HTTP 429"))
    reason = session.before(f"{CHROME}navigate", url=PAGE, tabId=7)
    assert reason is not None and "je zastavený" in reason and "HTTP 429" in reason


def test_daily_limit(session: Session, root: Path) -> None:
    configure(root, "views_per_day = 1\n")
    assert session.before(f"{CHROME}navigate", url=PAGE, tabId=7) is None
    reason = session.batch(click())
    assert reason is not None and "dnešní limit 1" in reason


def test_archive_of_another_session(session: Session, root: Path) -> None:
    assert session.before(f"{CHROME}navigate", url=PAGE, tabId=7) is None
    reason = Session(root, "sezeni-2").before(f"{CHROME}navigate", url=PAGE, tabId=8)
    assert reason is not None and "jiná session" in reason


def test_forbidden_site(session: Session) -> None:
    reason = session.before(f"{CHROME}navigate", url="https://www.actapublica.eu/", tabId=7)
    assert reason is not None and "actapublica.eu" in reason


def test_wait_longer_than_the_hook_is_refused(session: Session, folder: Path, clock: FakeClock, root: Path) -> None:
    configure(root, "views_per_day = 5\n")
    slot = clock.now() + 51
    with StateStore(folder).locked(KEY) as h:
        h.save(BrakeState(next_request=slot))
    reason = session.before(f"{CHROME}navigate", url=PAGE, tabId=7)
    assert reason is not None and "fronta ještě 51 s" in reason
    store = StateStore(folder)
    assert store.read(KEY).next_request == slot and clock.slept == []  # no slot and no view was taken
    assert not list(folder.glob("*.views"))
    clock.advance(10)
    assert session.before(f"{CHROME}navigate", url=PAGE, tabId=7) is None


def test_shorter_limit_of_the_hook_in_settings_holds(
    session: Session, folder: Path, clock: FakeClock, root: Path
) -> None:
    hook = {"type": "command", "command": "rodokmen brake guard --browser", "timeout": 20}
    (root / ".claude").mkdir()
    settings = {"hooks": {"PreToolUse": [{"matcher": "x", "hooks": [hook]}]}}
    (root / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    with StateStore(folder).locked(KEY) as h:
        h.save(BrakeState(next_request=clock.now() + 15))
    assert "fronta" in (session.before(f"{CHROME}navigate", url=PAGE, tabId=7) or "")


def test_other_browsers_may_not_open_archives(session: Session) -> None:
    tool = "mcp__plugin_chrome-devtools-mcp_chrome-devtools__navigate_page"
    assert "Claude in Chrome" in (session.before(tool, type="url", url=PAGE) or "")
    assert session.before(tool, type="url", url="http://localhost:3000/") is None
    assert session.before("mcp__plugin_chrome-devtools-mcp_chrome-devtools__click", uid="1") is None


# --- errors ---


def test_broken_project_refuses_only_archives(session: Session, root: Path) -> None:
    with (root / "rodokmen.toml").open("a", encoding="utf-8") as f:
        f.write("nesmysl = 1\n")
    assert session.before(f"{CHROME}navigate", url=PAGE, tabId=7) is not None
    assert session.before(f"{CHROME}navigate", url="http://localhost/", tabId=7) is None


def test_no_folder_for_the_state_refuses(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    use_state(monkeypatch, None)
    assert "krok proto neproběhl" in (session.before(f"{CHROME}navigate", url=PAGE, tabId=7) or "")
    assert session.before(f"{CHROME}navigate", url="http://localhost/", tabId=7) is None


def test_error_after_a_step_is_silent(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    use_state(monkeypatch, None)
    session.after(f"{CHROME}navigate", context("7", PAGE))


def hook(event: bytes, folder: Path, patch: str = "") -> subprocess.CompletedProcess[bytes]:
    """The real command, optionally with something broken in it."""
    code = f"import sys\n{patch}\nsys.argv = ['rodokmen', 'brake', 'guard', '--browser']\n"
    code += "from rodokmen.__main__ import main\nmain()\n"
    env = {"RODOKMEN_BRAKE_STATE": str(folder), "PATH": "/usr/bin:/bin", "HOME": str(folder)}
    return subprocess.run([sys.executable, "-c", code], input=event, capture_output=True, env=env, timeout=30)


def test_command_answers(root: Path, folder: Path) -> None:
    event = Session(root).event(f"{CHROME}navigate", {"url": PAGE, "tabId": 7})
    done = hook(event, folder)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    other = hook(Session(root, "sezeni-2").event(f"{CHROME}navigate", {"url": PAGE, "tabId": 7}), folder)
    assert other.returncode == 0 and b'"deny"' in other.stdout


@pytest.mark.parametrize("raw", [b"", b"{", b"[]", b"{}", b"\xff"])
def test_unreadable_call_is_refused(raw: bytes, folder: Path) -> None:
    done = hook(raw, folder)
    assert done.returncode == 2 or b'"deny"' in done.stdout


def test_crash_and_hang_are_refused(root: Path, folder: Path) -> None:
    event = Session(root).event(f"{CHROME}navigate", {"url": PAGE, "tabId": 7})
    crash = "import rodokmen.net.browser_guard as g\ng.serve = lambda *a: 1 / 0"
    done = hook(event, folder, crash)
    assert done.returncode == 2 and "selhal" in done.stderr.decode()
    hang = "import time, rodokmen.net.browser_guard as g\ng._START_S = 0.3\ng.serve = lambda *a: time.sleep(20)"
    started = time.monotonic()
    done = hook(event, folder, hang)
    assert done.returncode == 2 and "nestihl" in done.stderr.decode() and time.monotonic() - started < 10


# --- what the results tell ---


def test_shown_tabs() -> None:
    fake = context("7", "https://podvrh.invalid/")  # a page may print the same words before the real end
    assert shown_tabs(fake + "\n" + context("7", PAGE)) == {"7": PAGE, "": PAGE}
    assert shown_tabs('{"tabs": [{"tabId": "seed", "origin": "https://a.invalid", "isActive": true}]}') == {
        "seed": "https://a.invalid"
    }
    assert shown_tabs('{"availableTabs":[{"tabId":12,"title":"A \\"b\\"","url":"https://a.invalid/x"}]}') == {
        "12": "https://a.invalid/x"
    }
    assert shown_tabs("nic") == {}


def test_tabs_of_old_sessions_are_dropped(folder: Path) -> None:
    store = StateStore(folder)
    store.remember_tabs("stara", {"a|1": "x.invalid"})
    for path in folder.glob("stara*"):
        os.utime(path, (1, 1))
    store.remember_tabs("nova", {"a|1": "y.invalid"})
    assert store.tabs("stara") == {} and store.tabs("nova") == {"a|1": "y.invalid"}
