"""Arguments of a manual curl, read so that the brake and curl always see the same one request (pure functions).

Only switches listed here pass; anything else is refused, because it could send more requests, send them elsewhere, or
hide the answer. Curl then gets the arguments rebuilt from what was understood, not the original ones, and no
configuration file. Not covered: a page that announces a block (`ban_text`) in the output of curl, which belongs to the
user and is not read here; and a proxy set by an environment variable, which the brake sees as the asked site."""

import re
from collections.abc import Iterator, Sequence
from urllib.parse import quote

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.net.netlog import loggable_url
from rodokmen.net.rules import split_address
from rodokmen.net.transport import split_url

_VALUE_SWITCHES = frozenset({
    "cacert", "capath", "cert", "cert-type", "connect-timeout", "continue-at", "cookie", "cookie-jar", "data",
    "data-ascii", "data-binary", "data-raw", "data-urlencode", "dump-header", "etag-compare", "etag-save", "form",
    "form-string", "header", "interface", "json", "keepalive-time", "key", "key-type", "limit-rate", "max-filesize",
    "max-redirs", "max-time", "netrc-file", "oauth2-bearer", "output", "output-dir", "pass", "pinnedpubkey", "proto",
    "range", "referer", "request", "speed-limit", "speed-time", "time-cond", "tls-max", "trace", "trace-ascii", "url",
    "user", "user-agent", "write-out",
})  # fmt: skip
_FLAGS = frozenset({
    "basic", "compressed", "create-dirs", "disable", "fail", "fail-early", "fail-with-body", "get", "globoff", "head",
    "http1.0", "http1.1", "http2", "http2-prior-knowledge", "include", "ipv4", "ipv6", "junk-session-cookies", "netrc",
    "netrc-optional", "no-buffer", "no-keepalive", "no-progress-meter", "path-as-is", "progress-bar", "raw",
    "remote-header-name", "remote-name", "remote-time", "remove-on-error", "show-error", "show-headers", "silent",
    "tcp-nodelay", "tlsv1", "tlsv1.2", "tlsv1.3", "tr-encoding", "trace-ids", "trace-time", "use-ascii", "verbose",
})  # fmt: skip
# also of refused switches, so that the reason can be given
_SHORT = {
    "#": "progress-bar", "0": "http1.0", "1": "tlsv1", "4": "ipv4", "6": "ipv6", ":": "next", "A": "user-agent",
    "B": "use-ascii", "C": "continue-at", "D": "dump-header", "E": "cert", "F": "form", "G": "get", "H": "header",
    "I": "head", "J": "remote-header-name", "K": "config", "L": "location", "N": "no-buffer", "O": "remote-name",
    "R": "remote-time", "S": "show-error", "T": "upload-file", "U": "proxy-user", "X": "request", "Y": "speed-limit",
    "Z": "parallel", "b": "cookie", "c": "cookie-jar", "d": "data", "e": "referer", "f": "fail", "g": "globoff",
    "i": "include", "j": "junk-session-cookies", "k": "insecure", "m": "max-time", "n": "netrc", "o": "output",
    "p": "proxytunnel", "q": "disable", "r": "range", "s": "silent", "u": "user", "v": "verbose", "w": "write-out",
    "x": "proxy", "y": "speed-time", "z": "time-cond",
}  # fmt: skip

_ONE_REQUEST = "spusť curl zvlášť pro každý dotaz"
_DIRECT = "zadej celou adresu webu přímo v příkazu a tenhle přepínač vynech"
# why a switch is refused and what to do instead; the first match by the start of its name
_REFUSED = (
    ("retry", "opakované dotazy by brzda neviděla a archiv by nás zablokoval", "zopakuj příkaz později sám"),
    ("location", "přesměrování by šlo mimo brzdu", "vynech ho a pak zavolej přímo cílovou adresu, curl ji vypíše"),
    ("next", "jeden curl = jeden dotaz", _ONE_REQUEST),
    ("parallel", "jeden curl = jeden dotaz", _ONE_REQUEST),
    ("anyauth", "poslal by dva dotazy", "přihlášení jen přes -u"),
    ("digest", "poslal by dva dotazy", "přihlášení jen přes -u"),
    ("ntlm", "poslal by víc dotazů", "přihlášení jen přes -u"),
    ("negotiate", "poslal by víc dotazů", "přihlášení jen přes -u"),
    ("upload-file", "mohl by poslat víc dotazů", "data pošli přes --data-binary @SOUBOR"),
    ("config", "soubor by skryl adresu a další přepínače", "zadej je přímo v příkazu"),
    ("proxy", "skryl by, kam dotaz jde", _DIRECT),
    ("preproxy", "skryl by, kam dotaz jde", _DIRECT),
    ("socks", "skryl by, kam dotaz jde", _DIRECT),
    ("connect-to", "skryl by, kam dotaz jde", _DIRECT),
    ("resolve", "skryl by, kam dotaz jde", _DIRECT),
    ("unix-socket", "skryl by, kam dotaz jde", _DIRECT),
    ("abstract-unix-socket", "skryl by, kam dotaz jde", _DIRECT),
    ("request-target", "skryl by, kam dotaz jde", _DIRECT),
    ("doh-url", "poslal by dotaz jinam", _DIRECT),
    ("stderr", "brzda by nepoznala, že archiv odmítl", "přesměruj chybový výstup v shellu (2>SOUBOR)"),
    ("insecure", "kontrola certifikátu se nevypíná", "chybějící mezilehlý certifikát přidej přes --cacert SOUBOR"),
    ("", "brzda ho nezná a mohl by poslat víc dotazů nebo je poslat jinam", "vynech ho, nebo ho napiš celým jménem"),
)
_ABOUT = ("-V", "--version", "-h", "--help", "-M", "--manual")

# Before the user's own -w, which could redirect the rest or spoil it. "\n" stays a backslash and n: curl itself turns
# it into a new line.
_MARKER = r"%{stderr}\n@@slusne %{http_code} %{url_effective} %{redirect_url}\n%{stdout}"
_USER_INFO_SAFE = "!$%&'()*+,;=:"


class CurlCommand(Frozen):
    switches: tuple[tuple[str, str | None], ...]  # long names without dashes and values, without the address
    url: str  # what is asked, without a user name and password
    address: str  # the same for curl, with them


class CurlAnswer(Frozen):
    status: int  # 0 = no HTTP answer
    url: str
    redirect: str  # where the answer sends the reader; empty = nowhere


class CurlStderr(Frozen):
    text: str  # what curl said, without the markers
    answers: tuple[CurlAnswer, ...]


def about_curl(args: Sequence[str]) -> list[str] | None:
    """Arguments of a curl that only prints its version, help or manual and asks nothing; None = another command."""
    if not args or args[0] not in _ABOUT:
        return None
    category = [arg for arg in args[1:2] if args[0] in ("-h", "--help") and not arg.startswith("-")]
    return ["-q", args[0], *category]


def parse_curl(args: Sequence[str]) -> CurlCommand:
    """The one request of the command; RodokmenError("usage") for anything that would get around the brake."""
    switches: list[tuple[str, str | None]] = []
    addresses: list[str] = []
    for name, value in _split(args):
        if name == "url":
            addresses.append(value or "")
        else:
            _check_value(name, value or "")
            switches.append((name, value))
    if not addresses:
        raise RodokmenError("usage", "V příkazu curl chybí adresa.", "rodokmen brake curl [PŘEPÍNAČE] https://…")
    if len(addresses) > 1:
        raise RodokmenError(
            "usage",
            "jeden curl = jedna adresa. Víc snímků stahuj postupně (každý zvlášť přes brzdu).",
            "adresou je i každá hodnota bez přepínače; hodnotu s mezerou dej do uvozovek",
        )
    globoff = any(name == "globoff" for name, _ in switches)
    if not globoff and re.search(r"[\[\]{}]", re.sub(r"//\[[0-9a-fA-F:.]+\]", "//", addresses[0])):
        raise RodokmenError(
            "usage",
            "rozsahy [..] a {..} v adrese nejdou (curl by je stáhl všechny naráz). Stahuj snímky postupně, "
            "nebo je-li závorka v adrese doslova, přidej -g.",
        )
    url, address = _normalised(addresses[0])
    return CurlCommand(switches=tuple(switches), url=url, address=address)


def curl_arguments(command: CurlCommand, user_agent: str, *, knows_stderr: bool) -> list[str]:
    """What to start curl with. It introduces itself like the application, for some archives refuse the default
    "curl/…" with a 403, and reports the status on stderr.

    `knows_stderr`: curl 7.63 and newer. An older one goes without the report."""
    built = ["-q", "--globoff"]  # no ~/.curlrc
    names = [_header(value) if name == "header" else name for name, value in command.switches]
    if "user-agent" not in names:
        built += ["--user-agent", user_agent]
    write_out: str | None = None
    for name, value in command.switches:
        if name == "write-out":
            write_out = value  # curl uses the last one
        elif name not in ("globoff", "disable"):
            built += [f"--{name}"] if value is None else [f"--{name}", value]
    if knows_stderr:
        write_out = _MARKER + (write_out or "")
    if write_out is not None:
        built += ["--write-out", write_out]
    return [*built, "--url", command.address]


def split_stderr(raw: bytes) -> CurlStderr:
    """Separate the report of `curl_arguments` from what curl itself wrote."""
    text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
    found: list[tuple[str, str, str]] = re.findall(r"^@@slusne (\d+) (\S*) ?(.*)$", text, re.M)
    return CurlStderr(
        text=re.sub(r"\n?@@slusne \d+ .*\n", "", text),
        answers=tuple(CurlAnswer(status=int(status), url=url, redirect=redirect) for status, url, redirect in found),
    )


def _split(args: Sequence[str]) -> Iterator[tuple[str, str | None]]:
    """Long names of the switches with their values; an address is the value of "url"."""
    rest = iter(args)
    only_addresses = False
    for arg in rest:
        if only_addresses or not arg.startswith("-"):
            yield "url", arg
        elif arg == "--":
            only_addresses = True
        elif arg.startswith("--"):
            name, equals, value = arg[2:].partition("=")
            if name in _VALUE_SWITCHES:
                yield name, value if equals else _next_value(rest, arg)
            elif name in _FLAGS and not equals:
                yield name, None
            else:
                raise _refused(f"--{name}", name)
        else:
            yield from _split_group(arg, rest)


def _split_group(group: str, rest: Iterator[str]) -> Iterator[tuple[str, str | None]]:
    """Short switches joined behind one dash; the first one with a value takes the rest of it ("-sofile")."""
    if group == "-":
        raise _refused("-", "")
    for position, char in enumerate(group[1:], start=1):
        name = _SHORT.get(char, "")
        if name in _VALUE_SWITCHES:
            yield name, group[position + 1 :] or _next_value(rest, f"-{char}")
            return
        if name not in _FLAGS:
            raise _refused(f"-{char}", name)
        yield name, None


def _next_value(rest: Iterator[str], switch: str) -> str:
    value = next(rest, None)
    if value is None:
        raise RodokmenError("usage", f"Za přepínačem {switch} chybí hodnota.", "doplň ji")
    return value


def _refused(switch: str, name: str) -> RodokmenError:
    _, reason, hint = next(entry for entry in _REFUSED if name.startswith(entry[0]))
    return RodokmenError("usage", f"Přepínač curl {switch} přes brzdu nejde: {reason}.", hint)


def _check_value(name: str, value: str) -> None:
    if name == "write-out" and value.startswith("@"):
        raise RodokmenError(
            "usage",
            "Přepínač curl --write-out (-w) přes brzdu nejde se souborem: brzda by nepoznala, že archiv odmítl.",
            "formát napiš přímo v příkazu",
        )
    if name == "header" and (value.startswith("@") or _header(value) == "host"):
        raise RodokmenError(
            "usage", "Přepínač curl --header (-H) přes brzdu nejde se souborem ani pro Host: skryl by web.", _DIRECT
        )
    if not name.startswith(("data", "json", "form", "write-out")) and re.search(r"[\r\n]", value):
        raise RodokmenError(
            "usage", f"Hodnota přepínače curl --{name} obsahuje konec řádku.", "napiš ji na jeden řádek"
        )
    if name == "request" and not re.fullmatch(r"[A-Za-z]+", value):
        raise RodokmenError("usage", "Metoda za přepínačem curl --request (-X) není slovo.", "např. -X POST")


def _header(value: str | None) -> str:
    return re.split(r"[:;]", value or "", maxsplit=1)[0].strip().lower()


def _normalised(address: str) -> tuple[str, str]:
    """The address rebuilt from its parts, without and with the user info; http unless it says https, as in curl."""
    scheme = re.match(r"\s*([a-z][a-z0-9+.-]*):/", address, re.I)
    if scheme and scheme[1].lower() not in ("http", "https"):
        raise RodokmenError("usage", "Adresa pro curl nezačíná http:// ani https://.", "zadej adresu webu")
    try:
        url = loggable_url(address if scheme else "http://" + address.strip().lstrip("/"))
        user_info = split_address(address).netloc.rpartition("@")[0]
    except ValueError as exc:
        raise RodokmenError("usage", "Adresa pro curl má neplatný název webu nebo port.", "oprav adresu") from exc
    split_url(url)
    if not user_info:
        return url, url
    return url, url.replace("://", f"://{quote(user_info, safe=_USER_INFO_SAFE)}@", 1)
