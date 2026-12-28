"""The PreToolUse guard: what may run, what must go through the brake, and that its own failure never blocks work."""

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from rodokmen.net.guard import GuardSites, HookPayload, decide, load_sites, serve
from rodokmen.net.rules import load_rules

ARON = "https://aron.vychodoceskearchivy.cz/x"
SITES = load_sites(None)


def reason(command: str, cwd: Path | None = None, tool: str = "Bash") -> str | None:
    return decide(HookPayload(tool=tool, command=command, cwd=str(cwd) if cwd else "."), SITES)


def web_fetch(url: str) -> str | None:
    return decide(HookPayload(tool="WebFetch", url=url), SITES)


@pytest.mark.parametrize(
    "command",
    [
        f"curl {ARON}",
        f"cd x && curl -s '{ARON}?a=1&b=2'",
        f"wget {ARON}",
        "curl https://neznamy.example.org/",  # everything but the free sites
        'curl "$URL"',
        f"curl https://pypi.org {ARON}",
        "curl 'https://aron.vychodoceskearchivy.cz?next=.pypi.org'",
        f"curl -s \\\n  {ARON}",
        f"for i in 1 2; do curl {ARON}/$i; done",
        f'x="$(curl {ARON})"',
        f'echo "`curl {ARON}`"',
        f'bash -c "curl {ARON}"',
        f"eval 'curl {ARON}'",
        f"env curl {ARON}",
        f"/usr/bin/curl -s {ARON}",
        f'"curl" {ARON}',
        f"'/usr/bin/curl' {ARON}",
        f"\\curl {ARON}",
        f"command curl {ARON}",
        f"A=1 curl {ARON}",
        f"A=1 B='x y' /opt/homebrew/bin/wget {ARON}",
        f"bash -c '/usr/bin/curl {ARON}'",
        f"aria2c {ARON}",
        'python3 -c "import requests; requests.get(1)"',
        "python3 -I -X utf8 -c 'import json, urllib.request'",
        'python3.11 -c "from urllib import request"',
        f"python3 - <<'EOF'\nimport json, http.client\nx('{ARON}')\nEOF",
        f"cat <<'EOF' > x.py\nimport requests\nrequests.get('{ARON}')\nEOF\npython3 x.py",  # the file is not there yet
        f"echo \"import requests; requests.get('{ARON}')\" | python3 -",
    ],
)
def test_denied(command: str) -> None:
    assert reason(command) is not None
    assert reason(command, tool="Monitor") is not None  # runs in bash too


@pytest.mark.parametrize(
    "command",
    [
        "",
        "ls -l",
        "curl https://pypi.org/simple",
        "curl http://localhost:8000/$X",
        "curl 'http://[::1]:8000/x'",
        "curl --version",
        f'git commit -m "oprava; curl {ARON}"',
        f"grep 'curl {ARON}' x.txt",
        f"echo {ARON}",
        f"grep 'curl' x.txt {ARON}",
        f"ls /usr/bin/curl {ARON}",
        "/usr/bin/curl https://pypi.org/simple",
        "python3 -m pytest",
        "python3 neexistuje.py",
        'python3 -c "print(1)"',
        "python3 -c \"import requests; requests.get('https://pypi.org/simple')\"",
        "python3 - <<'EOF'\nx = 'import http.client'\nEOF",  # only a text in the code
        "python3 x.py -c 'import requests'",  # -c of the script, not of Python
    ],
)
def test_allowed(command: str) -> None:
    assert reason(command) is None


@pytest.mark.parametrize(
    "brake",
    [
        "rodokmen brake",
        "uv run rodokmen --text brake",
        "/x/bin/python3 -I -X utf8 -m rodokmen brake",
        '"$HOME/bin/rodokmen" brake',
        "'/a b/rodokmen' brake",
    ],
)
@pytest.mark.parametrize(
    "arguments",
    [
        f"curl -s '{ARON}?a=1&b=2' -o x",
        f'bash -c "curl {ARON}"',
        f'bash -c "cd x; curl {ARON} -o \\$(date) $(date)"',
        "bash prace/x.sh",
        "run prace/x.py a",
        "run -c 'import requests; requests.get(1)'",
        f"run - 2>&1 <<'EOF' | head\nimport requests, os\nos.system('''\ncurl {ARON}\n''')\nEOF\npython3 clean.py",
        f"bash /dev/stdin <<EOF\ncurl {ARON}\nEOF",
        f"bash -c 'x=$(rodokmen brake curl \"$(curl {ARON})\")'",  # a call inside a call
        "wait digi.archives.cz",
        "status",
    ],
)
def test_brake_commands_pass(brake: str, arguments: str) -> None:
    assert reason(f"{brake} {arguments}") is None


@pytest.mark.parametrize(
    "arguments",
    [
        f"curl {ARON}",
        "prace/x.py a",
        f'bash -c "curl {ARON}"',
        f"- <<'EOF'\nimport requests\nrequests.get('{ARON}')\nEOF",
        "-c 'import requests'",
        "stav",
    ],
)
def test_old_brake_passes(arguments: str) -> None:
    assert reason(f"python3 -I tools/slusne.py {arguments}") is None
    assert reason(f"cd x && python3 '/a b/tools/slusne.py' {arguments}") is None


@pytest.mark.parametrize(
    "command",
    [
        f"rodokmen brake curl {ARON}; curl {ARON}",
        f"rodokmen brake run x.py && curl {ARON}",
        f"rodokmen brake run x.py\ncurl {ARON}",
        f'rodokmen brake curl "$(curl {ARON})"',  # the outer shell runs it
        f"rodokmen brake bash /dev/stdin <<EOF\n$(curl {ARON})\nEOF",
        f'bash -c "rodokmen brake run x.py"; curl {ARON} -H "A: b"',
        f"python3 -I tools/slusne.py stav; curl {ARON}",
        f'rodokmen brake run "$(echo $(date); curl {ARON})"',
        f'rodokmen brake run "$(echo "$(date)"; curl {ARON})" "a"',
        f"rodokmen brake run $(echo ')'; curl {ARON})",
        f"rodokmen brake run - <<EOF\n$(echo $(date); curl {ARON})\nEOF",
        f'"$HOME/bin/rodokmen" brake run x.py; curl {ARON} -H "A: b"',
        f'rodokmen brake run x.py # 5"\ncurl {ARON}',
        f'rodokmen brake run "`echo "b"; curl {ARON}`"',
        f'rodokmen brake run "`echo \\`date\\`; curl {ARON}`"',
        f'rodokmen brake run "$(echo `echo ")"`; curl {ARON})"',
        f"rodokmen brake\ncurl {ARON}",
        f"python3 -m rodokmen brake\ncurl {ARON}",
        f"python3 -I\ntools/slusne.py x; curl {ARON}",
        "rodokmen brake status; python3 -c 'import requests'",
    ],
)
def test_brake_does_not_cover_its_neighbours(command: str) -> None:
    assert reason(command) is not None


def test_long_commands_are_judged_quickly() -> None:
    """The guard runs before every command; a regex that backtracks would block the work."""
    code = "    x = compute('a', \"b\")\n" * 1000
    for command in (
        "echo " + "a/" * 50_000,
        "echo " + "'a' " * 10_000,
        "rodokmen brake run x 'a'\n" * 1000,
        f"rodokmen brake run - <<'EOF'\n{code}EOF",
        f"rodokmen brake run - <<EOF\n{code}EOF",
        f"python3 -I tools/slusne.py - <<'EOF'\n{code}EOF",
        "rodokmen brake run " + "$(a)" * 2000,
        "<<a\n" * 20_000,
        "uv run " + "-a b " * 20_000,
        "uv run -" + "a" * 50_000,
        "timeout " + "-k 5 " * 20_000,
        "uv run " * 10_000,
        "timeout 5 " * 10_000,
    ):
        started = time.monotonic()
        assert reason(command) is None
        assert time.monotonic() - started < 0.5, command[:40]


def test_python_script_is_read(tmp_path: Path) -> None:
    script = tmp_path / "x.py"
    script.write_text(f"import requests\nrequests.get('{ARON}')\n", encoding="utf-8")
    found = reason("python3 x.py", tmp_path)
    assert found is not None and "Python skript x.py používá síť" in found
    assert reason(f"python3 '{script}'") is not None
    assert reason("rodokmen brake run x.py", tmp_path) is None
    for command in (
        "uv run python x.py",
        "uv run x.py a",
        "cd . && /opt/bin/uv run --with requests -q x.py",
        "uv run --with requests --python 3.13 python3 x.py",
        "timeout 5 python x.py",
        "timeout -k 2 1.5m python3 -u x.py",
        "timeout --signal=KILL 5 uv run x.py",
        "timeout 5 uv run python x.py",
    ):
        assert reason(command, tmp_path) is not None, command
        assert reason(command.replace("x.py", "other.py"), tmp_path) is None, command
    assert reason("uv run rodokmen brake run x.py", tmp_path) is None
    assert reason("timeout 5 rodokmen brake run x.py", tmp_path) is None
    script.write_text("import requests\nrequests.get('https://api.github.com/x')\n", encoding="utf-8")
    assert reason("python3 x.py", tmp_path) is None  # only free sites
    script.write_text(f"import slusne\nimport urllib.request\nx = '{ARON}'\n", encoding="utf-8")
    assert reason("python3 x.py", tmp_path) is None  # old tools brake themselves


def test_shell_script_is_read(tmp_path: Path) -> None:
    script = tmp_path / "x.sh"
    script.write_text(f"#!/bin/sh\ncurl {ARON}\n", encoding="utf-8")
    for command in ("bash x.sh", "./x.sh"):
        found = reason(command, tmp_path)
        assert found is not None and "shellový skript x.sh volá curl/wget" in found
    assert reason("cat x.sh", tmp_path) is None
    script.write_text(f"rodokmen brake curl {ARON}\nrodokmen brake bash -c 'curl {ARON}'\n", encoding="utf-8")
    assert reason("bash x.sh", tmp_path) is None
    script.write_text(f"rodokmen brake \\\n  bash -c 'curl {ARON}'\n", encoding="utf-8")
    assert reason("bash x.sh", tmp_path) is None
    script.write_text(f'B="python3 tools/slusne.py"\n$B {ARON}\ncurl --version\n', encoding="utf-8")
    assert reason("bash x.sh", tmp_path) is None
    script.write_text(f"rodokmen brake curl {ARON}\ncurl {ARON}\n", encoding="utf-8")
    assert reason("bash x.sh", tmp_path) is not None


def test_powershell() -> None:
    assert reason(f"Invoke-WebRequest {ARON}", tool="PowerShell") is not None
    assert reason(f"curl {ARON}", tool="PowerShell") is not None
    assert reason("iwr https://pypi.org/simple", tool="PowerShell") is None
    assert reason(f"rodokmen brake curl {ARON}", tool="PowerShell") is None


def test_web_fetch() -> None:
    for url in (ARON, " https://WWW.MZA.CZ/x", "https://ebadatelna.soapraha.cz/d/1", "https://www.familysearch.org/"):
        found = web_fetch(url)
        assert found is not None and "WebFetch" in found and "SKILL.md" in found
    for url in ("https://cs.wikipedia.org/wiki/Matrika", "https://nominatim.openstreetmap.org/search", "", "x"):
        assert web_fetch(url) is None


def test_web_fetch_of_hosts_only_the_guard_watches() -> None:
    for host in ("ceskearchivy.cz", "www.vychodoceskearchivy.cz", "katalog.ahmp.cz", "www.nacr.cz"):
        assert web_fetch(f"https://{host}/x") is not None, host
    assert web_fetch("https://notnacr.cz/") is None


def test_sites_are_those_of_the_brake() -> None:
    rules = load_rules(None)
    assert SITES.free == rules.free
    sites = {site.suffix for site in rules.sites if "openstreetmap" not in site.suffix}
    assert set(SITES.watched) == sites | set(rules.guarded)


def test_sites_decide() -> None:
    sites = GuardSites(free=("volny.example.org",), watched=("archiv.example.org",))
    fetch = HookPayload(tool="WebFetch", url="https://www.archiv.example.org/")
    assert decide(fetch, sites) is not None and decide(fetch, SITES) is None
    command = HookPayload(tool="Bash", command="curl https://volny.example.org")
    assert decide(command, sites) is None and decide(command, SITES) is not None


def test_project_adds_its_sites(tmp_path: Path) -> None:
    below = tmp_path / "a" / "b"
    below.mkdir(parents=True)
    config = tmp_path / "rodokmen.toml"
    config.write_text('[archives."Archiv.Example.org"]\nname = "x"\n', encoding="utf-8")
    assert load_sites(below).watched == (*SITES.watched, "archiv.example.org")
    for broken in (b"x = ", b"\xff", b"archives = 1\n"):
        config.write_bytes(broken)
        assert load_sites(below) == SITES


def test_guard_command_is_light(tmp_path: Path) -> None:
    """It runs before every command, so it must not load the application."""
    code = """
import atexit, runpy, sys
def loaded():
    heavy = ("PIL", "importlib.metadata", "pydantic", "typer")
    heavy += ("rodokmen.cli", "rodokmen.model", "rodokmen.project", "rodokmen.commands")
    print([name for name in heavy if name in sys.modules], file=sys.stderr)
atexit.register(loaded)
sys.argv = ["rodokmen", "brake", "guard"]
runpy.run_module("rodokmen", run_name="__main__", alter_sys=True)
"""
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": f"curl {ARON}"}})
    done = subprocess.run([sys.executable, "-c", code], input=event, capture_output=True, text=True, cwd=tmp_path)
    assert done.returncode == 0 and '"deny"' in done.stdout and done.stderr == "[]\n"


def test_other_tools_are_left_alone() -> None:
    assert reason(f"curl {ARON}", tool="Read") is None


def test_advice_shows_the_new_commands() -> None:
    found = reason(f"curl {ARON}")
    assert found is not None and found.startswith("Hlídač sítě: curl přímo na web.\n")
    for command in ("rodokmen brake curl", "rodokmen brake run", "rodokmen brake bash"):
        assert command in found
    assert "slusne" not in found


def served(raw: bytes) -> str:
    out = io.StringIO()
    serve(io.BytesIO(raw), out, lambda: SITES)
    return out.getvalue()


def test_serve_denies_in_the_hook_format() -> None:
    event = {
        "session_id": "s",
        "tool_name": "Bash",
        "tool_input": {"command": f"curl {ARON}", "timeout": 5},
        "cwd": "/",
    }
    for raw in (json.dumps(event).encode(), b"\xef\xbb\xbf" + json.dumps(event).encode()):
        text = served(raw)
        assert text.isascii()
        answer = json.loads(text)["hookSpecificOutput"]
        assert answer["hookEventName"] == "PreToolUse" and answer["permissionDecision"] == "deny"
        assert answer["permissionDecisionReason"].startswith("Hlídač sítě: curl přímo na web.")


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b"\xff\xfe",
        b"[]",
        b"null",
        b'{"tool_name": "Bash"}',
        b'{"tool_name": "Bash", "tool_input": null}',
        b'{"tool_name": "Bash", "tool_input": {"command": null}}',
        b'{"tool_name": "Bash", "tool_input": {"command": ["curl"]}}',
        b'{"tool_name": "Bash", "tool_input": {"command": "ls"}}',
    ],
)
def test_serve_is_silent_when_allowed_or_broken(raw: bytes) -> None:
    assert served(raw) == ""


def test_serve_allows_when_sites_fail() -> None:
    def broken() -> GuardSites:
        raise RuntimeError("config")

    out = io.StringIO()
    event = {"tool_name": "Bash", "tool_input": {"command": f"curl {ARON}"}}
    serve(io.BytesIO(json.dumps(event).encode()), out, broken)
    assert out.getvalue() == ""


@pytest.mark.parametrize("name", ["rodokmen", "avitus"])
def test_both_names_of_the_command_brake(name: str) -> None:
    assert reason(f"{name} brake curl {ARON}") is None
    assert reason(f"{name} brake curl {ARON}; curl {ARON}") is not None
