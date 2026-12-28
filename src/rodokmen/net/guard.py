"""Network guard: a PreToolUse hook of Claude Code that refuses commands going to an archive around the brake.

It looks for curl/wget with an address, a Python script with a network import, a shell script with curl, downloads in
PowerShell and WebFetch of an archive site. It downloads and sends nothing itself. It is a text heuristic, not an
airtight protection, and on any error of its own it lets the command run: a broken guard must not block work.

Known gaps: a script written by a heredoc is refused even if the same command then runs it through the brake
(cat <<'EOF' > x.sh … rodokmen brake bash x.sh; write the file by another tool), and a stray apostrophe earlier in the
command pairs the quotes after it wrongly. A quoted '<<X' among the arguments of the brake is taken for a heredoc.

It runs before every command of Claude, so it imports only the standard library, not the models of the application.
"""

import json
import re
import sys
import tomllib
from bisect import bisect_left
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, BinaryIO, TextIO

# switches of a program that starts another one, with their values
_SWITCHES = r"(?:\s+-[^\s\x00]+(?:\s+[^\s\x00-][^\s\x00]*)??)*"
# where a command may start
_CMD = (
    r"(?:^|[;&|(\n`]|\$\(|\b(?:then|do|else|exec|env|time|nohup|xargs|sudo|command|nice)\s"
    rf"|\buv\s+run{_SWITCHES}\s|\btimeout{_SWITCHES}\s+\d[\d.]*[smhd]?\s"
    r"|\b(?:bash|sh|zsh)\s+-c\s+[\"']|\beval\s+[\"']?)\s*"
)
# also with variables set for it, with a path, quoted or escaped: A=1 /usr/bin/curl, "curl", \curl
_CURL = re.compile(
    _CMD + r"(?:[a-z_]\w*=(?:\"[^\"]*\"|'[^']*'|[^\s;&|()\"'])*\s+)*"
    r"[\"'\\]?(?:[^\s\x00\"'=;&|()]*/)?(curl|wget|aria2c)(?:\.exe)?[\"']?(?=\s|$)",
    re.I,
)
_CURL_WORD = re.compile(r"[\"'](?:[^\s\"']*/)?(?:curl|wget|aria2c)(?:\.exe)?[\"']", re.I)
_PYTHON = re.compile(
    _CMD + r"(?:[^\s\x00]*/)?(?:(?:python(?:3(?:\.\d+)?)?|py)(?:\.exe)?(?:\s+-3)?(?=\s|$)"
    rf"|uv\s+run{_SWITCHES}(?=\s+[\"']?[^\s\x00-][^\s\x00]*\.py[\"']?(?:\s|$)))",
    re.I,
)
_SHELL = re.compile(_CMD + r"(?:(?:bash|sh|zsh)\s+|\./)([^\s\x00]+\.sh)\b")
_POWERSHELL = re.compile(
    r"\b(Invoke-WebRequest|Invoke-RestMethod|iwr|irm|curl\.exe|wget|Start-BitsTransfer|Net\.WebClient|"
    r"HttpClient|DownloadString|DownloadFile)\b",
    re.I,
)
_URL = re.compile(r"https?://(\[[^\]\s]*\]|[^/\s\"'`:;)?#]+)", re.I)

_NETWORK_MODULE = r"(?:requests|httpx|aiohttp|urllib3|pycurl|socket|urllib\.request|http\.client)\b"


def _network_code(start: str) -> re.Pattern[str]:
    return re.compile(
        rf"{start}from\s+{_NETWORK_MODULE}"
        rf"|{start}import\s+(?:[\w.]+(?:\s+as\s+\w+)?\s*,\s*)*{_NETWORK_MODULE}"  # also "import json, urllib.request"
        rf"|{start}from\s+urllib\s+import\s+.*\brequest\b|urllib\.request\.|urlopen\(",
        re.M,
    )


_NETWORK_PY = _network_code(r"(?:^|[;\"'])\s*")  # start of a line, after a semicolon or of the code in python -c "…"
_NETWORK_PY_LINE = _network_code(r"(?:^|;)\s*")  # code in a heredoc: not "import http.client" inside a string

_STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'[^\']*\'')
_RUNS_STRING = re.compile(r"(?:-c|\beval)\s*$")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)['\"]?[^\n]*\n(.*?)^\s*\2\s*$", re.S | re.M)
_PY_C = re.compile(r"""^((?:\s+-[IuBEsSOqvbdx]+|\s+-X\s+\S+|\s+-W\s+\S+)*)\s+-c\s*("(?:[^"\\]|\\.)*"|'[^']*'|\S+)""")
_PY_SWITCHES = ("-I", "-u", "-X", "utf8", "-B", "-E", "-s")

# commands that brake everything they start: the new ones and the old slusne.py; a new line would end the command
_PY_START = (
    r"(?<![^\s\"';&|()`])(?:[^\s\"';&|()`]*/)?python[\d.]*"
    r"(?:[ \t]+-[IuBEsSOqvbdx]+|[ \t]+-X[ \t]+\S+|[ \t]+-W[ \t]+\S+)*[ \t]+"
)
_NAMES = "(?:rodokmen|avitus)"  # the command has two names
_BRAKED = re.compile(
    rf"(?:{_PY_START}-m[ \t]+rodokmen|\"[^\"\n]*{_NAMES}\"|'[^'\n]*{_NAMES}'|(?<![\w.-]){_NAMES})"
    r"(?:[ \t]+--text)?[ \t]+brake[ \t]+(?:curl|bash|run)(?=\s|$)"
    rf"|{_PY_START}(?:\"[^\"\n]*slusne\.py\"|'[^'\n]*slusne\.py'|[^\s\"';&|()`]*slusne\.py)(?=[\s\"';&|)]|$)"
)
_PLAIN = re.compile(r"""[^\\$`"';&|()\n]+""")
_SPECIAL = re.compile(r"[$`\\]")
_NESTING = re.compile(r"""[\\'"()`]""")
# replaces blanked text; not a space, because runs of whitespace make _CMD slow, and it cannot occur in a command
_FILLER = "\0"

_TOOLS = ("WebFetch", "Bash", "Monitor", "PowerShell")  # Monitor runs its command in bash too
_CONFIG_FILE = "rodokmen.toml"  # as in project.py, which would load the models
_NOT_ARCHIVES = ("openstreetmap",)  # braked, but reading it by WebFetch is fine

_ADVICE = (
    "Síť na weby archivů jen přes brzdu proti zablokování (rodokmen brake), i u pomocníků:\n"
    "  rodokmen brake curl …                místo curl/wget\n"
    "  rodokmen brake run pracovni/x.py …   místo python3 pracovni/x.py (skript se sítí)\n"
    "  rodokmen brake bash pracovni/x.sh …\n"
    "Příkazy aplikace rodokmen brzdu mají samy, spouštěj je normálně. Brzdu neobcházej (jiný příkaz, prohlížeč)."
)
_ADVICE_WEB_FETCH = (
    "Weby archivů nečti přes WebFetch – jde mimo brzdu proti zablokování a některé archivy automatické "
    "stahování zakazují. Použij příkazy aplikace rodokmen (přes brzdu), nebo prohlížeč podle reference/archivy/ "
    "(SKILL.md – Šetrně k archivům). Brzdu neobcházej."
)


@dataclass(frozen=True)
class GuardSites:
    """Host suffixes from archives.toml and the project."""

    free: tuple[str, ...]  # never braked
    watched: tuple[str, ...]  # archives


@dataclass(frozen=True)
class HookPayload:
    tool: str
    command: str = ""
    url: str = ""
    cwd: str = "."


def main() -> None:
    """`rodokmen brake guard`: one call of the hook."""
    serve(sys.stdin.buffer, sys.stdout, lambda: load_sites(Path(".")))


def serve(stdin: BinaryIO, stdout: TextIO, load: Callable[[], GuardSites]) -> None:
    """Answer one hook call; no output means that the command may run."""
    with suppress(Exception):
        payload = _payload(json.loads(stdin.read().decode("utf-8-sig")))
        reason = decide(payload, load())
        if reason is None:
            return
        answer = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
        stdout.write(json.dumps({"hookSpecificOutput": answer}) + "\n")


def decide(payload: HookPayload, sites: GuardSites) -> str | None:
    """Why the tool call is denied, with the advice; None = let it run. Scripts named in the command are read from the
    disk, nothing is run."""
    if payload.tool == "WebFetch":
        found, advice = _judge_web_fetch(payload.url, sites), _ADVICE_WEB_FETCH
    else:
        found, advice = _judge_command(payload.tool, payload.command, payload.cwd, sites), _ADVICE
    return found and f"Hlídač sítě: {found}.\n{advice}"


def load_sites(start: Path | None) -> GuardSites:
    """The packaged sites and those added by the project at `start` (None = no project). A project that cannot be read
    adds none: it must not turn the guard off."""
    packaged = tomllib.loads(resources.files("rodokmen.net").joinpath("archives.toml").read_text(encoding="utf-8"))
    sites: list[str] = [site["suffix"] for site in packaged["sites"]]
    watched = [*(site for site in sites if not any(name in site for name in _NOT_ARCHIVES)), *packaged["guarded"]]
    with suppress(Exception):
        added = [_host(site) for site in _project_sites(start)] if start else []
        watched += [site for site in added if site and site not in sites]
    return GuardSites(free=tuple(packaged["free"]), watched=tuple(watched))


def _project_sites(start: Path) -> list[str]:
    folder = start.resolve()
    config = next(path for parent in (folder, *folder.parents) if (path := parent / _CONFIG_FILE).is_file())
    return list(tomllib.loads(config.read_text(encoding="utf-8"))["archives"].keys())


def _payload(event: dict[str, Any]) -> HookPayload:
    """Claude Code sends more and may add fields."""
    tool_input: dict[str, Any] = event.get("tool_input") or {}
    return HookPayload(
        tool=event.get("tool_name") or "",
        command=tool_input.get("command") or "",
        url=tool_input.get("url") or "",
        cwd=event.get("cwd") or ".",
    )


def _host(host: str) -> str:
    return host.lower().strip("[]").rstrip(".")


def is_under(host: str, suffixes: tuple[str, ...]) -> bool:
    """Whether `host` is one of the sites or below it."""
    return any(_host(host) == suffix or _host(host).endswith("." + suffix) for suffix in suffixes)


def _judge_web_fetch(url: str, sites: GuardSites) -> str | None:
    match = _URL.match(url.strip())
    if match and is_under(match[1], sites.watched) and not is_under(match[1], sites.free):
        return f"WebFetch na web archivu ({match[1]})"
    return None


def _judge_command(tool: str, command: str, cwd: str, sites: GuardSites) -> str | None:
    if tool not in _TOOLS:
        return None
    command = _without_braked(command)
    if tool == "PowerShell" and _POWERSHELL.search(command) and not _only_free(command, sites):
        return "PowerShell stahuje z webu mimo brzdu"
    bare = _without_strings(command)
    return (
        _judge_curl(command, bare, sites)
        or _judge_python(command, cwd, sites)
        or _judge_shell_scripts(bare, cwd, sites)
    )


def _judge_curl(command: str, bare: str, sites: GuardSites) -> str | None:
    for match in _CURL.finditer(bare):
        rest = re.split(r"[;&|\n]", command[match.end() :], maxsplit=1)[0]
        if (_URL.search(rest) or "$" in rest) and not _only_free(rest, sites):
            return f"{match[1]} přímo na web"
    return None


def _judge_python(command: str, cwd: str, sites: GuardSites) -> str | None:
    heredocs: list[str] | None = None
    for match in _PYTHON.finditer(command):
        if heredocs is None:  # only now: the scan is slow in a command with many of them
            heredocs = [body[3] for body in _HEREDOC.finditer(command)]
        after = command[match.end() :]
        args = [a for a in re.split(r"[;&|]", after, maxsplit=1)[0].split() if a not in _PY_SWITCHES]
        first = args[0].strip("\"'") if args else ""
        if first == "-m":
            continue
        if first.endswith(".py"):
            text = _read(first, cwd)
            if "import slusne" in text:  # the old tools brake themselves
                continue
            if _NETWORK_PY.search(text) and not _only_free(text, sites):
                return f"Python skript {args[0]} používá síť"
        # only code that Python really runs: the text after -c and heredocs, also one that is yet to write the script
        inline = _PY_C.match(after)
        codes = [inline[2].strip("\"'")] if inline else []
        if first == "-" and not heredocs:  # code from a pipe
            codes.append(command)
        if any(_NETWORK_PY.search(code) and not _only_free(code, sites) for code in codes) or any(
            _NETWORK_PY_LINE.search(body) and not _only_free(body, sites) for body in heredocs
        ):
            return "Python se síťovým importem přímo v příkazu"
    return None


def _judge_shell_scripts(bare: str, cwd: str, sites: GuardSites) -> str | None:
    for match in _SHELL.finditer(bare):
        text = _read(match[1], cwd)
        if "slusne.py" in text:
            continue
        text = _without_braked(text)
        if _CURL.search(text) and not _only_free(text, sites):
            return f"shellový skript {match[1]} volá curl/wget"
    return None


def _only_free(text: str, sites: GuardSites) -> bool:
    hosts: list[str] = _URL.findall(text)
    return bool(hosts) and all(not _host(host) or is_under(host, sites.free) for host in hosts)


def _read(path: str, cwd: str) -> str:
    try:
        with (Path(cwd) / Path(path).expanduser()).open(encoding="utf-8", errors="replace") as file:
            return file.read(500_000)
    except (OSError, ValueError):  # ValueError: a path with a filler in it
        return ""


def _without_strings(command: str) -> str:
    """The command with quoted texts blanked ("git commit -m '…; curl …'" starts nothing), except those that do run:
    after -c or eval, and in double quotes with $(…) or `…` inside. A quoted name of a downloader stays too."""

    def replace(match: re.Match[str]) -> str:
        text = match[0]
        if (
            _RUNS_STRING.search(command[max(0, match.start() - 20) : match.start()])
            or (text[0] == '"' and ("$(" in text or "`" in text))
            or _CURL_WORD.fullmatch(text)
        ):
            return text
        return text[0] + " " * (len(text) - 2) + text[-1]

    return _STRING.sub(replace, command)


def _without_braked(command: str) -> str:
    """The command with calls of the brake blanked, their arguments and heredocs included; what the outer shell
    substitutes into them stays. The length does not change."""
    command = command.replace("\\\n", "  ")  # a continued line
    result = list(command)
    strings = [match.span() for match in _STRING.finditer(command)]
    for match in _BRAKED.finditer(command):
        start, end = match.span()
        if result[start] == _FILLER:  # inside the arguments of a previous call
            continue
        # a call inside a quoted text ends with it
        before = bisect_left(strings, (start, 0)) - 1
        limit = strings[before][1] - 1 if before >= 0 and end < strings[before][1] else len(command)
        result[start:end] = _FILLER * (end - start)
        blanked = _blank_arguments(command, end, limit)
        result[end : end + len(blanked)] = blanked
        end += len(blanked)
        while (start := command.find("<<", start, end)) >= 0:
            heredoc = _HEREDOC.match(command, start)
            if heredoc:
                body = heredoc[3]
                result[slice(*heredoc.span(3))] = _FILLER * len(body) if heredoc[1] else _blank_text(body)
            start += 2
    return "".join(result)


def _blank_arguments(command: str, start: int, limit: int) -> str:
    """The rest of a simple command blanked, up to ; & | ( ) or a new line; $(…) and `…` outside single quotes stay."""
    parts: list[str] = []
    pos = start
    while pos < limit:
        char = command[pos]
        if plain := _PLAIN.match(command, pos, limit):
            end = plain.end()
        elif char in "$`\\":
            end = _special_end(command, pos, limit)
        elif char == '"':
            end = _nested_end(command, pos + 1, limit, '"')
        elif char == "'":
            end = command.find("'", pos + 1, limit) + 1
        elif char == "&" and command[pos - 1] == ">":  # 2>&1
            end = pos + 1
        else:
            break
        if not pos < end <= limit:  # a quote that is never closed
            break
        parts.append(_FILLER * (end - pos) if char == "'" else _blank_text(command[pos:end]))
        pos = end
    return "".join(parts)


def _blank_text(text: str) -> str:
    """Double-quoted text or an unquoted heredoc blanked, except $(…) and `…`, which the shell runs."""
    parts: list[str] = []
    pos = 0
    while (special := _SPECIAL.search(text, pos)) is not None:
        start = special.start()
        end = min(_special_end(text, start, len(text)), len(text))
        runs = text[start] == "`" or text.startswith("$(", start)
        parts += [_FILLER * (start - pos), text[start:end] if runs else _FILLER * (end - start)]
        pos = end
    return "".join([*parts, _FILLER * (len(text) - pos)])


def _special_end(text: str, pos: int, limit: int) -> int:
    """End of the escape, $(…), `…` or lone $ that starts at `pos`; an unclosed one reaches to `limit`."""
    if text[pos] == "\\":
        return min(pos + 2, limit)
    if text[pos] == "`":
        return min(_nested_end(text, pos + 1, limit, "`"), limit)
    if text.startswith("$(", pos):
        return min(_nested_end(text, pos + 2, limit, ")"), limit)
    return pos + 1


def _nested_end(text: str, pos: int, limit: int, closing: str) -> int:
    """Position after the `closing` quote or bracket, with everything nested in it skipped; limit + 1 = not found."""
    stack = [closing]
    while (found := _NESTING.search(text, pos, limit)) is not None:
        char, pos = found[0], found.end()
        if char == "\\":
            pos += 1
        elif char == "`" and "`" in stack:  # it closes also what is left open inside; nested ones are escaped
            del stack[stack.index("`") :]
            if not stack:
                return pos
        elif char == "`":
            stack.append("`")
        elif char == stack[-1]:
            stack.pop()
            if not stack:
                return pos
        elif stack[-1] == '"':
            if char == "(" and text[found.start() - 1] == "$":
                stack.append(")")
        elif char == "'":
            pos = text.find("'", pos, limit) + 1 or limit
        elif char != ")":
            stack.append(")" if char == "(" else '"')
    return limit + 1
