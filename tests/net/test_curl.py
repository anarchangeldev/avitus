"""Arguments of a manual curl: exactly one address the brake reads like curl does, everything unclear is refused."""

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.net.curl import CurlAnswer, curl_arguments, parse_curl, split_stderr

UA = "Mozilla/5.0 (rodokmen)"
MZA = "https://www.mza.cz/actapublica/matrika/hledani"
HOST = "http://a.invalid/x"
MARKER = r"%{stderr}\n@@slusne %{http_code} %{url_effective} %{redirect_url}\n%{stdout}"


def refusal(args: list[str]) -> str:
    with pytest.raises(RodokmenError) as e:
        parse_curl(args)
    assert e.value.code == "usage"
    return f"{e.value.message}\n{e.value.hint}"


@pytest.mark.parametrize(
    ("args", "url"),
    [
        (["-sSo", "f", MZA], MZA),
        (["-ofile.jpg", MZA], MZA),  # value glued to the switch
        (["-o", "www.mza.cz", MZA], MZA),  # a value that looks like a host
        (["-H", "A: b", MZA], MZA),
        (["-e", "https://a.invalid/", MZA], MZA),
        (["--compressed", MZA, "--max-time", "30"], MZA),
        (["--url", MZA], MZA),
        ([f"--url={MZA}"], MZA),
        (["--url", "x"], "http://x/"),
        (["--url=x"], "http://x/"),
        (["www.mza.cz/x"], "http://www.mza.cz/x"),
        (["www.mza.cz:8080?a=1"], "http://www.mza.cz:8080/?a=1"),
        (["HTTPS://www.mza.cz/x"], "https://www.mza.cz/x"),
        (["--", MZA], MZA),
        (["http:/a.invalid/x"], HOST),
        (["http:///a.invalid/x"], HOST),
        (["//a.invalid/x"], HOST),
        (["localhost:8000/x"], "http://localhost:8000/x"),
        (["-g", "http://a.invalid/[1]"], "http://a.invalid/[1]"),
        (["http://a.invalid/é b"], "http://a.invalid/%C3%A9%20b"),
    ],
)
def test_address(args: list[str], url: str) -> None:
    command = parse_curl(args)
    assert command.url == command.address == url
    assert curl_arguments(command, UA, knows_stderr=True)[-2:] == ["--url", url]


@pytest.mark.parametrize("address", ["u:p@a.invalid/x", "http://u:p@a.invalid/x", "http:/u:p@a.invalid/x"])
def test_user_and_password_only_for_curl(address: str) -> None:
    command = parse_curl([address])
    assert (command.url, command.address) == (HOST, "http://u:p@a.invalid/x")


def test_backslash_cannot_hide_the_host() -> None:
    command = parse_curl(["http://localhost\\@a.invalid/x"])
    assert (command.url, command.address) == (HOST, "http://localhost%5C@a.invalid/x")


@pytest.mark.parametrize(
    ("args", "text"),
    [
        ([], "chybí adresa"),
        (["-s"], "chybí adresa"),
        ([HOST, "-O", "a.invalid/b"], "jeden curl = jedna adresa. Víc snímků stahuj postupně"),
        (["http://a.invalid/[1-200].jpg"], "rozsahy [..] a {..} v adrese nejdou"),
        (["http://a.invalid/{a,b}.jpg"], "přidej -g"),
        (["ftp://a.invalid/x"], "http"),
        (["http://a.invalid:port/"], "Adres"),
        (["http:///"], "Adres"),
        ([""], "Adres"),
        ([MZA + "/../detail"], "Adres"),
        ([HOST, "-o"], "-o"),
        ([HOST, "--output"], "--output"),
    ],
)
def test_wrong_address_is_refused(args: list[str], text: str) -> None:
    assert text in refusal(args)


@pytest.mark.parametrize(
    "switch",
    [
        *("-K x", "-sKx", "--config x"),
        *("--retry 3", "--retry-delay 1", "--retry-all-errors", "--retry-connrefused", "--retry-max-time 5"),
        *("-L", "-sSLo f", "--location", "--location-trusted"),
        *("-:", "--next", "-Z", "--parallel", "--parallel-max 3", "--anyauth", "--digest", "--ntlm", "--negotiate"),
        *("-T f", "--upload-file f"),
        *("-x p", "-sxp", "--proxy p", "--preproxy p", "--proxy1.0 p", "--socks5-hostname p", "--socks4 p"),
        *("--proxy-user u", "-U u", "-p"),
        *("--connect-to a:1:b:1", "--resolve a:1:1.1.1.1", "--unix-socket s", "--abstract-unix-socket s"),
        *("--request-target /x", "--doh-url http://a.invalid", "-HHost:b", "--header host:b", "-H @f"),
        *("--stderr f", "-w @f", "-w@f", "-sw @f", "--write-out @f", "--write-out=@f"),
        *("-k", "-sk", "--insecure"),
        *("--unknown", "--retr 3", "--loc", "--no-silent", "--alt-svc f", "--ftp-port x", "-?", "-s?"),
    ],
)
def test_switch_that_would_get_around_the_brake_is_refused(switch: str) -> None:
    name = switch.split()[0].split("=")[0]
    assert (name if name.startswith("--") else "-") in refusal([*switch.split(), HOST])
    refusal([HOST, *switch.split()])


def test_refused_switch_as_a_value_is_only_a_value() -> None:
    assert parse_curl(["-A", "-L", "-d", "--retry", HOST]).switches == (("user-agent", "-L"), ("data", "--retry"))


def test_redirect_hint() -> None:
    assert "cílovou adresu" in refusal(["-L", HOST])


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["-sSo", "f"], ["--silent", "--show-error", "--output", "f"]),
        (["-sof", "-Gd", "a=1"], ["--silent", "--output", "f", "--get", "--data", "a=1"]),
        (["-I", "-X", "HEAD"], ["--head", "--request", "HEAD"]),
        (["--data-raw", "-x"], ["--data-raw", "-x"]),
        (["-g", "-q"], []),  # always there
    ],
)
def test_arguments_are_rebuilt(args: list[str], expected: list[str]) -> None:
    built = curl_arguments(parse_curl([*args, HOST]), UA, knows_stderr=True)
    assert built == ["-q", "--globoff", "--user-agent", UA, *expected, "--write-out", MARKER, "--url", HOST]


@pytest.mark.parametrize(
    "own", [["-A", "x"], ["-sAx"], ["--user-agent=x"], ["-H", "User-Agent: x"], ["-H", "user-agent:x"]]
)
def test_own_user_agent(own: list[str]) -> None:
    assert UA not in curl_arguments(parse_curl([*own, HOST]), UA, knows_stderr=True)


@pytest.mark.parametrize(
    ("args", "own"),
    [
        (["-w", "%{http_code}"], "%{http_code}"),
        (["-w%{http_code}"], "%{http_code}"),
        (["-sw", "%{http_code}"], "%{http_code}"),
        (["--write-out=a"], "a"),
        (["-w", "a", "-w", "100%"], "100%"),  # curl uses the last one; it cannot spoil the marker before it
    ],
)
def test_marker_joins_own_write_out(args: list[str], own: str) -> None:
    command = parse_curl([*args, HOST])
    built = curl_arguments(command, UA, knows_stderr=True)
    assert built.count("--write-out") == 1 and built[built.index("--write-out") + 1] == MARKER + own
    old = curl_arguments(command, UA, knows_stderr=False)
    assert old[old.index("--write-out") + 1] == own


def test_old_curl_gets_no_marker() -> None:
    assert "--write-out" not in curl_arguments(parse_curl([HOST]), UA, knows_stderr=False)


def test_split_stderr() -> None:
    raw = f"curl: varování\n\n@@slusne 429 {MZA} \nkonec\n".encode()
    found = split_stderr(raw)
    assert found.answers == (CurlAnswer(status=429, url=MZA, redirect=""),)
    assert found.text == "curl: varování\nkonec\n"
    assert split_stderr(raw.replace(b"\n", b"\r\n")) == found
    assert split_stderr(f"\n@@slusne 302 {HOST} {MZA}\n".encode()).answers[0].redirect == MZA


def test_split_stderr_without_a_marker() -> None:
    found = split_stderr(b"curl: (6) \xff not resolved\n")
    assert found.answers == () and found.text == "curl: (6) \ufffd not resolved\n"
    assert split_stderr(b"\n@@slusne 000  \n").answers == (CurlAnswer(status=0, url="", redirect=""),)
