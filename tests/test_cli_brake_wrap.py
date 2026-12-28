"""`rodokmen brake curl|bash|run|guard`: bash and run as real processes, the rest mostly in this one (faster).

The only curl on PATH is a fake and the hosts end in .invalid, so no test can reach the network."""

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rodokmen.cli import app
from rodokmen.commands import brake as brake_commands
from rodokmen.net.brake import reset_process_state
from rodokmen.net.cache import ImageCache
from rodokmen.net.script_guard import Gate, install_script_guards
from rodokmen.net.wrap import BRAKE_COMMAND

if sys.platform == "win32":
    pytest.skip("the fake curl is a script of sh; see tests/system/test_windows.py", allow_module_level=True)

URL = "http://archiv.invalid/kniha?a=1"
HOST = "archiv.invalid"
FAKE_CURL = """#!/bin/sh
if [ "$1" = --version ]; then echo "curl ${FAKE_VERSION:-8.7.1} (fake)"; exit 0; fi
for a in "$@"; do printf '%s\\n' "$a"; done >> "$FAKE_LOG"
printf body
echo 'curl: note' >&2
[ -z "$FAKE_STATUS" ] || printf '\\n@@slusne %s %s %s\\n' "$FAKE_STATUS" "$FAKE_URL" "$FAKE_REDIRECT" >&2
exit "${FAKE_EXIT:-0}"
"""


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The working folder, a project; a fake curl first on PATH."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "curl").write_text(FAKE_CURL, encoding="utf-8")
    (tools / "curl").chmod(0o755)
    for name in ("wget", "python", "python3"):  # what the script would get without the brake
        (tools / name).write_text('#!/bin/sh\necho "unbraked $0" >> "$FAKE_LOG"\n', encoding="utf-8")
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("RODOKMEN_REAL_CURL", raising=False)
    monkeypatch.setenv("RODOKMEN_BRAKE_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("RODOKMEN_SNIMKY", str(tmp_path / "images"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "curl.log"))
    monkeypatch.setenv("FAKE_STATUS", "200")
    monkeypatch.setenv("FAKE_URL", URL)
    work = tmp_path / "work"
    work.mkdir()
    (work / "rodokmen.toml").write_text('data_format = 1\nname = "Test"\n', encoding="utf-8")
    monkeypatch.chdir(work)
    return work


def brake(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    command = [*BRAKE_COMMAND, *args]
    return subprocess.run(command, input=stdin, capture_output=True, text=True, check=False)


type Here = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def here(capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Iterator[Here]:
    """The same in this process; stdout of a started program is read from the file descriptor."""

    # `brake run` keeps its guards until the process ends: here that would brake the subprocesses of later tests
    undos: list[Callable[[], None]] = []

    def install(gate: Gate, cache: ImageCache) -> Callable[[], None]:
        undos.append(install_script_guards(gate, cache))
        return undos[-1]

    monkeypatch.setattr(brake_commands, "install_script_guards", install)

    def run(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        reset_process_state()  # as if in a new process: a stop is announced again
        result = CliRunner().invoke(app, ["brake", *args], input=stdin)
        assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
        return subprocess.CompletedProcess(
            args, result.exit_code, capfd.readouterr().out + result.stdout, result.stderr
        )

    yield run
    for undo in reversed(undos):
        undo()


def curl_args(tmp_path: Path) -> list[str]:
    log = tmp_path / "curl.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def state(tmp_path: Path, host: str = HOST) -> dict[str, object]:
    path = tmp_path / "state" / f"{host}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def logged(work: Path) -> list[str]:
    files = sorted((work / "log").rglob("*.jsonl"))
    return [json.loads(line)["url"] for file in files for line in file.read_text(encoding="utf-8").splitlines()]


# --- curl ---


def test_curl(here: Here, tmp_path: Path, folder: Path) -> None:
    done = here("curl", "-sSo", "f", "-H", "A: b", URL, "-w", "%{http_code}")
    assert (done.returncode, done.stdout, done.stderr) == (0, "body", "curl: note\n")
    marker = r"%{stderr}\n@@slusne %{http_code} %{url_effective} %{redirect_url}\n%{stdout}%{http_code}"
    assert curl_args(tmp_path) == [
        *("-q", "--globoff", "--user-agent", "Mozilla/5.0 (rodokmen)", "--silent", "--show-error", "--output", "f"),
        *("--header", "A: b", "--write-out", marker, "--url", URL),
    ]
    assert "dalsi_dotaz" in state(tmp_path) and logged(folder) == [URL]


def test_curl_password_is_not_logged(here: Here, folder: Path) -> None:
    here("curl", "http://user:secret@archiv.invalid/x")
    assert logged(folder) == ["http://archiv.invalid/x"]


def test_curl_image_is_not_logged(here: Here, tmp_path: Path, folder: Path) -> None:
    here("curl", "http://archiv.invalid/x.jpg")
    assert "dalsi_obrazek" in state(tmp_path) and logged(folder) == []


def test_curl_refusal_stops_the_site(here: Here, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_STATUS", "429")
    monkeypatch.setenv("FAKE_URL", "https://www.mza.cz/actapublica/matrika/hledani")  # what curl really asked
    done = here("curl", URL)
    assert done.returncode == 3 and "mza.cz je zastavený do" in done.stderr and done.stdout == "body"
    assert state(tmp_path, "mza.cz")["duvod"] == "HTTP 429"


def test_curl_on_a_stopped_site_does_not_start(here: Here, tmp_path: Path) -> None:
    assert here("stop", HOST).returncode == 3
    for address in (URL, f"u:p@{HOST}/x", f"http:/{HOST}/x", f"//{HOST}"):
        done = here("curl", address)
        assert done.returncode == 3 and "je zastavený do" in done.stderr, address
    assert curl_args(tmp_path) == []


@pytest.mark.parametrize(
    "url",
    [
        "https://digi.archives.cz/da/x",
        "www.mza.cz/actapublica/matrika/detail/1",
        "https://user@www.mza.cz/actapublica/matrika/detail/1",
        "https:///www.mza.cz/actapublica/matrika/detail/1",
    ],
)
def test_curl_on_a_banned_page_does_not_start(here: Here, tmp_path: Path, folder: Path, url: str) -> None:
    done = here("curl", url)
    assert done.returncode == 3 and "Neobcházej to" in done.stderr
    assert curl_args(tmp_path) == [] and logged(folder) == []


@pytest.mark.parametrize(
    ("args", "text"),
    [
        ([URL, URL], "jeden curl = jedna adresa"),
        (["http://archiv.invalid/[1-9]"], "rozsahy [..]"),
        (["--path-as-is", "https://www.mza.cz/actapublica/matrika/hledani/../detail"], "Rada:"),
        (["http://archiv.invalid:port/"], "Rada:"),
        (["-s"], "chybí adresa"),
        (["-K", "file"], "-K"),
        (["-L", URL], "cílovou adresu"),
        (["--retry", "3", URL], "--retry"),
        (["-s", "--version"], "--version"),
    ],
)
def test_curl_wrong_usage(here: Here, tmp_path: Path, args: list[str], text: str) -> None:
    done = here("curl", *args)
    assert (done.returncode, done.stdout) == (2, "") and text in done.stderr and "Traceback" not in done.stderr
    assert curl_args(tmp_path) == []


@pytest.mark.parametrize("code", [7, 22])
def test_curl_exit_code_is_passed_on(here: Here, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    monkeypatch.setenv("FAKE_EXIT", str(code))
    monkeypatch.setenv("FAKE_STATUS", "000")
    assert here("curl", URL).returncode == code


def test_old_curl_goes_without_the_marker(here: Here, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_VERSION", "7.62.0")
    monkeypatch.setenv("FAKE_STATUS", "")
    done = here("curl", "-A", "x", URL)
    assert done.returncode == 0 and "7.63" in done.stderr
    assert curl_args(tmp_path) == ["-q", "--globoff", "--user-agent", "x", "--url", URL]


@pytest.mark.parametrize("args", [["-V"], ["--manual"], ["-h", "all"]])
def test_curl_about_itself(here: Here, tmp_path: Path, folder: Path, args: list[str]) -> None:
    done = here("curl", *args, *([URL] if args == ["-V"] else []))
    assert (done.returncode, done.stdout) == (0, "body")
    assert curl_args(tmp_path) == ["-q", *args] and logged(folder) == []


def test_curl_names_the_target_of_a_redirect(here: Here, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_STATUS", "302")
    monkeypatch.setenv("FAKE_REDIRECT", "http://jiny.invalid/cil")
    done = here("curl", URL)
    assert done.returncode == 0 and "http://jiny.invalid/cil" in done.stderr


def test_failed_connections_of_separate_curls_stop_the_site(here: Here, monkeypatch: pytest.MonkeyPatch) -> None:
    def ask(code: int) -> int:
        monkeypatch.setenv("FAKE_EXIT", str(code))
        monkeypatch.setenv("FAKE_STATUS", "000" if code else "200")
        return here("curl", "http://archiv.invalid/x.jpg").returncode  # an image: the shortest wait

    assert [ask(code) for code in (7, 7, 0, 7, 52, 35)] == [7, 7, 0, 7, 52, 3]


def test_curl_timeout_in_the_body_is_a_failure(here: Here, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_EXIT", "28")  # the headers came, with 200, and then nothing
    assert [here("curl", "http://archiv.invalid/x.jpg").returncode for _ in range(3)] == [28, 28, 3]
    here("unblock", HOST)
    monkeypatch.setenv("FAKE_STATUS", "429")
    done = here("curl", "http://archiv.invalid/x.jpg")
    assert done.returncode == 3 and "HTTP 429" in done.stderr


def test_missing_curl(here: Here, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    done = here("curl", URL)
    assert done.returncode == 1 and "slusne: curl nejde spustit" in done.stderr


def test_broken_project_sends_nothing(here: Here, tmp_path: Path, folder: Path) -> None:
    (folder / "rodokmen.toml").write_text("x = ", encoding="utf-8")  # it may want a slower pace than the packaged one
    done = here("curl", URL)
    assert done.returncode == 2 and "config_invalid" in done.stderr and curl_args(tmp_path) == []


# --- bash ---


def test_bash_script_uses_the_braked_curl(tmp_path: Path, folder: Path) -> None:
    (folder / "x.sh").write_text(f'curl -s "$1"\nbash -c "curl {URL}"\nexit 5\n', encoding="utf-8")
    (folder / "json.py").write_text("raise SystemExit('planted')\n", encoding="utf-8")
    done = brake("bash", "x.sh", "http://jiny.invalid/prvni")  # another host: the test must not wait
    assert (done.returncode, done.stdout) == (5, "bodybody"), done.stderr
    assert logged(folder) == ["http://jiny.invalid/prvni", URL]
    assert curl_args(tmp_path).count("Mozilla/5.0 (rodokmen)") == 2


def test_bash_command_and_nested_brake(tmp_path: Path) -> None:
    done = brake(
        "bash", "-c", f"rodokmen() {{ '{sys.executable}' -m rodokmen \"$@\"; }}; rodokmen brake bash -c 'curl {URL}'"
    )
    assert (done.returncode, done.stdout) == (0, "body"), done.stderr
    assert curl_args(tmp_path).count(URL) == 1


def test_bash_refuses_wget(tmp_path: Path) -> None:
    done = brake("bash", "-c", f"wget -q {URL}; echo code $?; env wget {URL}")
    assert (done.returncode, done.stdout) == (2, "code 2\n") and done.stderr.count("použij curl") == 2
    assert curl_args(tmp_path) == []


def test_run_refuses_wget(tmp_path: Path) -> None:
    code = f"import os, subprocess\nos.system('wget {URL}')\nsubprocess.run(['wget', {URL!r}])\nprint('never')"
    done = brake("run", "-c", code)
    assert (done.returncode, done.stdout) == (1, "") and done.stderr.count("použij curl") == 2
    assert curl_args(tmp_path) == []


def test_bash_python_is_braked(here: Here, tmp_path: Path, folder: Path) -> None:
    """Every way to start Python: the curl it starts ends in the brake, not in the network."""
    here("stop", HOST)
    code = f"import subprocess, sys; sys.exit(subprocess.run(['curl', '-s', '{URL}']).returncode)"
    (folder / "x.py").write_text(code, encoding="utf-8")
    script = f"""
python3 x.py; echo $?
python -u x.py; echo $?
python3 -c "{code}"; echo $?
python3 -m x; echo $?
python3 - < x.py; echo $?
python3 < x.py; echo $?
env python3 -u < x.py; echo $?
sh -c 'python3 x.py'; echo $?
"""
    done = brake("bash", "-c", script)
    assert done.stdout.split() == ["3"] * 8, done.stderr
    assert curl_args(tmp_path) == []


def test_bash_python_behaves_as_usual(tmp_path: Path, folder: Path) -> None:
    (folder / "helper.py").write_text("import sys\nprint(__name__, sys.argv[1:], sys.stdin.read())\n", encoding="utf-8")
    (folder / "lib").mkdir()
    (folder / "lib" / "far.py").write_text("NAME = 'far'\n", encoding="utf-8")
    script = """
echo in | python3 helper.py 'a b' --help
echo in | python3 -m helper 'a b' -c
echo in | python3 -c 'import helper; print(helper.sys.argv)' x
PYTHONPATH=lib python3 -c 'import far; print(far.NAME)'
python3 -I -c 'import helper' 2>/dev/null; echo $?
python3 -c 'raise SystemExit(7)'; echo $?
python3 -m neni 2>/dev/null; echo $?
python3 --version
python3 /dev/stdin y <<< 'import sys; print(sys.argv)'
python3 <(echo 'print("substituted")') z
"""
    done = brake("bash", "-c", script)
    assert done.stdout.splitlines() == [
        *("__main__ ['a b', '--help'] in", "", "__main__ ['a b', '-c'] in", "", "helper ['x'] in", "", "['-c', 'x']"),
        *("far", "1", "7", "1", f"Python {sys.version.split()[0]}"),
        *("['/dev/stdin', 'y']", "substituted"),
    ], done.stderr
    assert curl_args(tmp_path) == []


def test_bash_python_runs_the_brakes_as_they_are(tmp_path: Path, folder: Path) -> None:
    """The application and the old brake must not be braked twice, nor start themselves for ever."""
    (folder / "slusne.py").write_text("import sys\nprint(sys.argv[1:], 'rodokmen' in sys.modules)\n", encoding="utf-8")
    done = brake("bash", "-c", f"python3 -I slusne.py curl x; python3 -m rodokmen brake curl {URL}")
    assert (done.returncode, done.stdout) == (0, "['curl', 'x'] False\nbody"), done.stderr
    assert curl_args(tmp_path).count(URL) == 1


def test_bash_stop_reaches_the_script(here: Here, tmp_path: Path) -> None:
    here("stop", HOST)
    done = brake("bash", "-c", f"curl {URL} || echo code $?")
    assert done.stdout == "code 3\n" and curl_args(tmp_path) == []


def wait_for_curl(tmp_path: Path) -> list[str]:
    for _ in range(100):
        if curl_args(tmp_path):
            break
        time.sleep(0.1)
    time.sleep(0.1)  # the fake writes its arguments one by one
    return curl_args(tmp_path)


def test_background_job_after_the_end_is_braked(tmp_path: Path, folder: Path) -> None:
    done = brake("bash", "-c", f"(sleep 0.3; curl {URL}) >/dev/null 2>&1 &")
    assert done.returncode == 0 and curl_args(tmp_path) == []
    assert "Mozilla/5.0 (rodokmen)" in wait_for_curl(tmp_path) and logged(folder) == [URL]


def test_replacement_is_kept_and_not_doubled(tmp_path: Path) -> None:
    for _ in range(2):
        assert brake("bash", "-c", "true").returncode == 0
    (shell,) = (p for p in (tmp_path / "state").iterdir() if p.is_dir())
    assert sorted(p.name for p in shell.iterdir()) == ["curl", "env.sh", "python", "python3", "wget"]


def test_bash_without_a_real_curl(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "bash").symlink_to("/bin/bash")  # not /bin itself: Linux has curl there too
    monkeypatch.setenv("PATH", str(tmp_path))
    done = brake("bash", "-c", f"curl {URL}")
    assert done.returncode == 1 and "slusne: curl nejde spustit" in done.stderr


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
def test_signal_reaches_everything_bash_started(signum: signal.Signals) -> None:
    command = [*BRAKE_COMMAND, "bash", "-c", "sleep 60 & echo $!; wait"]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True) as process:
        assert process.stdout is not None
        sleeper = int(process.stdout.readline())
        process.send_signal(signum)
        assert process.wait(timeout=10) == 128 + signum
        assert process.stdout.read() == ""  # ends only when the sleeper, which holds the pipe, is gone
    with pytest.raises(ProcessLookupError):
        os.kill(sleeper, 0)


# --- run ---


def test_run_script(folder: Path) -> None:
    (folder / "lib").mkdir()
    (folder / "lib" / "helper.py").write_text("NAME = 'pomocník'\n", encoding="utf-8")
    script = "import sys, helper\nprint(__name__, sys.argv, helper.NAME)\nsys.exit(4)\n"
    (folder / "lib" / "x.py").write_text(script, encoding="utf-8")
    done = brake("run", "lib/x.py", "--help", "-c")
    assert done.returncode == 4 and done.stdout == "__main__ ['lib/x.py', '--help', '-c'] pomocník\n"


def test_run_code_from_the_argument_and_from_stdin() -> None:
    code = "import sys; print(__name__, sys.argv, 'š')"
    assert brake("run", "-c", code, "a").stdout == "__main__ ['-c', 'a'] š\n"
    assert brake("run", "-", "a", stdin=code).stdout == "__main__ ['-', 'a'] š\n"


def test_run_code_is_a_real_main_module() -> None:
    code = "import sys, pickle\nclass A: pass\nprint(sys.modules['__main__'].A is A, len(pickle.dumps(A())) > 0)"
    assert brake("run", "-c", code).stdout == "True True\n"
    assert brake("run", "-", stdin=code).stdout == "True True\n"


def test_run_braked_request_ends_with_3(here: Here) -> None:
    here("stop", HOST)
    code = f"""
import urllib.request
try:
    urllib.request.urlopen({URL!r})
except Exception:
    print("swallowed")
"""
    done = brake("run", "-", stdin=code)
    assert (done.returncode, done.stdout) == (3, "") and "je zastavený do" in done.stderr


def test_run_subprocess_curl_is_braked(tmp_path: Path, folder: Path) -> None:
    done = brake("run", "-c", f"import subprocess; subprocess.run(['curl', '-s', {URL!r}], check=True)")
    assert (done.returncode, done.stdout) == (0, "body"), done.stderr
    assert logged(folder) == [URL] and any("@@slusne" in arg for arg in curl_args(tmp_path))


@pytest.mark.parametrize(
    "start",
    [
        "subprocess.run('curl -s ' + url, shell=True)",
        "os.system('curl -s ' + url)",
        "subprocess.run(['env', 'curl', '-s', url])",
        "subprocess.run(['sh', '-c', 'curl -s ' + url])",
    ],
)
def test_run_children_get_the_braked_curl(tmp_path: Path, folder: Path, start: str) -> None:
    done = brake("run", "-c", f"import os, subprocess; url = {URL!r}; {start}")
    assert (done.returncode, done.stdout) == (0, "body"), done.stderr
    assert logged(folder) == [URL] and "Mozilla/5.0 (rodokmen)" in curl_args(tmp_path)


def test_run_application_client(folder: Path) -> None:
    code = "import rodokmen.net\nrodokmen.net.get('https://digi.archives.cz/x')"
    assert brake("run", "-c", code).returncode == 3


def test_run_failing_script_ends_with_1() -> None:
    done = brake("run", "-c", "secret = 'x'\nraise ValueError('spatně')")
    assert done.returncode == 1 and done.stdout == ""
    assert "Traceback" in done.stderr and "ValueError: spatně" in done.stderr


@pytest.mark.parametrize("args", [["-c"], ["neni.py"], ["-m"]])
def test_run_wrong_usage(here: Here, args: list[str]) -> None:
    done = here("run", *args)
    assert done.returncode == 2 and "Rada:" in done.stderr and "Traceback" not in done.stderr


# --- guard ---


def hook(command: str) -> str:
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


def test_guard(here: Here, folder: Path) -> None:
    done = here("guard", stdin=hook(f"curl {URL}"))
    assert done.returncode == 0
    assert json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    for harmless in (hook("ls"), hook(f"rodokmen brake curl {URL}"), "", "{"):
        done = here("guard", stdin=harmless)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


@pytest.mark.parametrize("config", [b"x = ", b"\xff", b"data_format = 99\n"])
def test_guard_works_with_a_broken_project(here: Here, folder: Path, config: bytes) -> None:
    (folder / "rodokmen.toml").write_bytes(config)
    done = here("guard", stdin=hook(f"curl {URL}"))
    assert done.returncode == 0 and '"deny"' in done.stdout


def test_guard_in_a_deleted_folder(folder: Path) -> None:
    code = "import os, sys; os.rmdir(os.getcwd()); os.execv(sys.executable, [sys.executable, *sys.argv[1:]])"
    gone = folder / "gone"
    gone.mkdir()
    command = [sys.executable, "-c", code, "-I", "-m", "rodokmen", "brake", "guard"]
    done = subprocess.run(command, cwd=gone, input=hook(f"curl {URL}"), capture_output=True, text=True, check=False)
    assert done.returncode == 0 and '"deny"' in done.stdout


def test_help_of_curl_explains_the_codes(here: Here) -> None:
    text = " ".join(here("curl", "--help").stdout.replace("│", " ").split())
    assert "Kód 2 a 3 může vrátit i sám curl" in text


def test_help_of_bash_names_what_is_not_covered(here: Here) -> None:
    text = " ".join(here("bash", "--help").stdout.replace("│", " ").split())
    for gap in ("wget", "celou cestou", "virtuální", "python3.13"):
        assert gap in text, gap


def test_help_of_the_wrappers(here: Here) -> None:
    for name in ("curl", "bash", "run", "guard"):
        done = here(name, "--help")
        assert done.returncode == 0 and "Usage" in done.stdout


def test_interrupt_of_the_brake_alone_reaches_curl(tmp_path: Path) -> None:
    started = tmp_path / "curl.pid"
    fake = tmp_path / "bin" / "curl"
    fake.write_text(
        f'#!/bin/sh\n[ "$1" = --version ] && echo "curl 8.7.1" && exit 0\necho $$ > "{started}.tmp"\n'
        f'mv "{started}.tmp" "{started}"\nexec sleep 60\n',
        encoding="utf-8",
    )
    # a background job of a shell ignores Ctrl+C and passes that on; with a handler here the brake gets the default
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        started_brake = subprocess.Popen([*BRAKE_COMMAND, "curl", URL], stdin=subprocess.DEVNULL)
    finally:
        signal.signal(signal.SIGINT, before)
    with started_brake as process:
        deadline = time.monotonic() + 30
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        pid = int(started.read_text())
        process.send_signal(signal.SIGINT)
        try:
            assert process.wait(timeout=10) == 130
        finally:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("name", ["tool", "rodokmen"])
def test_run_folder_with_main_goes_through_the_brake(tmp_path: Path, folder: Path, name: str) -> None:
    """Also a folder named like the application, which brakes itself."""
    (folder / name).mkdir()
    (folder / name / "helper.py").write_text(f"URL = {URL!r}\n", encoding="utf-8")
    code = (
        "import subprocess, sys, helper\nassert subprocess.Popen.__init__.__name__ == 'guarded', 'no brake'\n"
        "subprocess.run(['curl', helper.URL, sys.argv[1]], check=True)\n"
    )
    (folder / name / "__main__.py").write_text(code, encoding="utf-8")
    script = folder / "go.sh"
    script.write_text(f"python3 {name} -s\n", encoding="utf-8")
    done = brake("bash", str(script))
    assert done.returncode == 0, done.stderr
    assert "--globoff" in curl_args(tmp_path) and logged(folder) == [URL]
