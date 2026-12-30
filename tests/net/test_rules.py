"""Archive rules as data: the packaged archives.toml must say exactly what slusne.py says."""

import re
import tomllib
from datetime import date
from pathlib import Path

import pytest

from rodokmen.commands.skill import PACKAGED
from rodokmen.errors import RodokmenError
from rodokmen.model.config import BrakeConfig, ProjectConfig, SiteOverride
from rodokmen.net.rules import Access, Rules, load_rules
from rodokmen.project import Project, config_toml, init_project, load_project


@pytest.fixture
def rules() -> Rules:
    return load_rules(None)


def project_with(tmp_path: Path, extra: str) -> Project:
    init_project(tmp_path, "Test")
    with (tmp_path / "rodokmen.toml").open("a", encoding="utf-8") as f:
        f.write(extra)
    return load_project(tmp_path)


def group(rules: Rules, host: str) -> tuple[str, float, float, float]:
    found = rules.group_for(host)
    assert found is not None, host
    return found.key, found.request_s, found.image_s, found.browser_s


def test_group_matches_slusne(rules: Rules) -> None:
    assert group(rules, "images.archives.cz") == ("archives.cz", 4.0, 0.3, 10.0)
    found = rules.group_for("images.archives.cz")
    assert found is not None and found.rule is not None and found.rule.suffix == "archives.cz"
    assert group(rules, "www.portafontium.eu") == ("portafontium.eu", 10.0, 10.0, 10.0)
    assert group(rules, "ebadatelna.soapraha.cz") == ("ebadatelna.soapraha.cz", 2.0, 0.1, 10.0)  # ban only
    assert group(rules, "digi.ceskearchivy.cz")[0] == "digi.ceskearchivy.cz"
    assert group(rules, "www.familysearch.org")[0] == "www.familysearch.org"  # described, no own limit
    assert group(rules, "neznamy.example.org") == ("neznamy.example.org", 2.0, 0.1, 10.0)
    unknown = rules.group_for("neznamy.example.org")
    assert unknown is not None and unknown.rule is None
    assert rules.group_for("localhost") is None and rules.group_for("raw.githubusercontent.com") is None
    assert rules.group_for("[::1]") is None and rules.group_for("") is None
    assert group(rules, "WWW.MZA.CZ.") == ("mza.cz", 4.0, 4.0, 15.0)
    assert group(rules, "notarchives.cz")[0] == "notarchives.cz"


def test_guarded_hosts_are_braked_like_unknown_ones(rules: Rules) -> None:
    assert rules.guarded == ("ceskearchivy.cz", "vychodoceskearchivy.cz", "ahmp.cz", "nacr.cz")
    assert group(rules, "www.nacr.cz") == ("www.nacr.cz", 2.0, 0.1, 10.0)
    found = rules.group_for("www.nacr.cz")
    assert found is not None and found.rule is None and rules.check_ban("https://www.nacr.cz/") is None


def test_ban_paths(rules: Rules) -> None:
    assert rules.check_ban("https://www.mza.cz/actapublica/matrika/hledani?typ=obec") is None
    mza = rules.check_ban("https://www.mza.cz/actapublica/matrika/detail/123")
    assert mza is not None and mza.suffix == "mza.cz"
    assert rules.check_ban("https://www.mza.cz") is not None  # empty path counts as "/"
    assert rules.check_ban("www.mza.cz/actapublica/matrika/hledani?typ=obec") is None  # curl takes it without scheme
    ahmp = rules.check_ban("https://digi.ahmp.cz/x")
    assert ahmp is not None and ahmp.message is not None
    assert ahmp.message.startswith("Nový Archivní katalog AHMP")
    foreign = rules.check_ban("https://actapublica.eu/")
    assert foreign is not None and foreign.access is Access.FORBIDDEN
    assert rules.check_ban("https://EBADATELNA.soapraha.cz./d/1/2") is not None
    assert rules.check_ban("https://www.familysearch.org/search") is None
    assert rules.check_ban("https://geneteka.genealodzy.pl/api/getAct.php") is None
    assert rules.check_ban("https://aron.vychodoceskearchivy.cz/api/aron/apu/x") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://x.cz/a.jpg?x=1",
        "https://x.cz/a.JPEG",
        "https://x.cz/scan_files/10/0_0",
        "https://x.cz/iiif/2/abc",
        "https://aron.vychodoceskearchivy.cz/api/aron/referencedfiles/1",
        "https://x.cz//img.something",
    ],
)
def test_is_image(rules: Rules, url: str) -> None:
    assert rules.is_image(url)


@pytest.mark.parametrize("url", ["https://aron.vychodoceskearchivy.cz/api/aron/apu/x", "https://x.cz/a.jpg.html", ""])
def test_is_not_image(rules: Rules, url: str) -> None:
    assert not rules.is_image(url)


def test_licence_403(rules: Rules) -> None:
    item = "/search/api/v5.0/item/uuid:x/streams/IMG_FULL"
    assert rules.licence_403("kramerius5.nkp.cz", item)
    assert rules.licence_403("api.ceskadigitalniknihovna.cz", "/search/iiif/uuid:x/full")
    assert not rules.licence_403("kramerius5.nkp.cz", "/search")
    assert not rules.licence_403("www.mza.cz", item)


def test_ban_text_matches_bytes(rules: Rules) -> None:
    found = rules.group_for("digi.archives.cz")
    assert found is not None and found.rule is not None
    pattern = found.rule.ban_pattern()
    assert pattern is not None
    assert pattern.pattern == rb"zablokov(a|\xc3[\xa1\x81])n|byl[a ]+zablokov|blocked" and pattern.flags & re.I
    # "á" is two bytes in UTF-8, and the pattern of bytes does not fold the case of its capital
    for body in (
        "IP adresa byla zablokována",
        "Pristup zablokovan",
        "Access Blocked",
        "Přístup zablokován!",
        "PŘÍSTUP ZABLOKOVÁN",
    ):
        assert pattern.search(body.encode()), body
    assert pattern.search("Vítejte v badatelně".encode()) is None


MZA = (
    "MZA od 2. 11. 2026 nepovoluje stahování skriptem. Skriptem jen hledání knih "
    "(https://www.mza.cz/actapublica/matrika/hledani?typ=obec&search_by_obec=<obec>&page=<n>); detail knihy "
    "a snímky jen v prohlížeči Acta Publica – přiblížit zápis a uložit snímek obrazovky (reference/archivy/mza.md). "
    "Neobcházej to (jiná adresa, nástroj, hlavičky)."
)
ACTAPUBLICA = (
    "actapublica.eu není web MZA (doménu MZA nespravuje) – nepoužívej ji. Matriky MZA jsou na "
    "https://www.mza.cz/actapublica (skriptem jen hledání knih, snímky v prohlížeči; reference/archivy/mza.md)."
)
TREBON = (
    "SOA Třeboň od 2. 11. 2026 nástroj rodokmen odmítá (HTTP 403) – vlastní skripty nepoužívej. "
    "Matriky čti v prohlížeči digi.ceskearchivy.cz: přiblížit zápis a uložit snímek obrazovky "
    "(reference/archivy/trebon.md). Neobcházej to (jiný User-Agent, nástroj, hlavičky)."
)
PRAHA = (
    "SOA Praha (eBadatelna) od 2. 11. 2026 nástroj rodokmen zakazuje (robots.txt, HTTP 403) – "
    "vlastní skripty nepoužívej. Matriky čti v prohlížeči eBadatelny: výřez zápisu ze snímku, který prohlížeč "
    "načetl, a snímek "
    "obrazovky (reference/archivy/ebadatelna.md). Neobcházej to (jiný User-Agent, nástroj, hlavičky)."
)
OPAVA = (
    "ZA Opava (digi.archives.cz, images.archives.cz) od listopadu 2026 nástroje nepouští (robots.txt, obrázky "
    "HTTP 403/404) – vlastní skripty nepoužívej. Čti v Claude in Chrome: snímek obrazovky přiblíženého zápisu, "
    "celý snímek z mezipaměti prohlížeče (rodokmen cache from-chrome) – reference/archivy/zaopava.md. "
    "Neobcházej to (jiný User-Agent, nástroj, hlavičky)."
)
AHMP = (
    "Nový Archivní katalog AHMP (digi.ahmp.cz) nástroje nepouští (robots.txt, ochrana proti robotům, zákaz "
    "automatizace na úvodní stránce). Čti v Claude in Chrome: snímek obrazovky přiblíženého zápisu, celý snímek "
    "z mezipaměti prohlížeče (rodokmen cache from-chrome) – reference/archivy/ahmp.md. Neobcházej to (jiný "
    "User-Agent, nástroj, hlavičky)."
)
PLZEN = (
    "Archiv města Plzně (digibadatelna.plzen.eu) při otevření ověřuje, že nejsi robot – skripty nepoužívej. Čti "
    "v prohlížeči, ověření dělá uživatel (reference/archivy/plzen.md). Neobcházej to (jiný User-Agent, nástroj, "
    "hlavičky)."
)  # not in slusne.py
GUIDES = {  # the files of the skill the rules send to: `reference/archivy/<name>.md`
    "ahmp", "anno", "aron", "ebadatelna", "familysearch", "geneteka", "kramerius", "matricula", "mza", "nacr",
    "plzen", "portafontium", "soal", "trebon", "zaopava",
}  # fmt: skip


def test_rules_send_only_to_guides_of_the_skill(rules: Rules) -> None:
    named = {s.procedure for s in rules.sites if s.procedure is not None}
    assert named == {f"reference/archivy/{name}.md" for name in GUIDES}
    said = " ".join(s.message for s in rules.sites if s.message is not None)
    assert set(re.findall(r"reference/[\w./-]*\w", said)) <= named
    assert not re.search(r"\w\.(py|sh)\b", said)  # the old scripts are gone


def test_the_guides_are_in_the_skill() -> None:
    folder = PACKAGED / "reference" / "archivy"
    if not folder.is_dir():
        pytest.skip("skill v balíčku je zatím jen zástupný")
    assert {f"{name}.md" for name in GUIDES} <= {p.name for p in folder.iterdir()}


def test_toml_matches_slusne_constants(rules: Rules) -> None:
    assert (rules.request_s, rules.image_s, rules.browser_s) == (2.0, 0.1, 10.0)
    limits = {s.suffix: (s.request_s, s.image_s) for s in rules.sites if s.request_s is not None}
    assert limits == {
        "archives.cz": (4.0, 0.3),
        "nominatim.openstreetmap.org": (1.1, 1.1),
        "ags.cuzk.gov.cz": (2.0, 2.0),
        "mza.cz": (4.0, 4.0),
        "digi.nacr.cz": (4.0, 4.0),
        "aron.vychodoceskearchivy.cz": (2.0, 2.0),
        "portafontium.eu": (10.0, 10.0),
    }
    assert {s.suffix for s in rules.sites if s.suffix_group} == set(limits)
    bans = {s.suffix: (s.script_paths, s.message) for s in rules.sites if s.message is not None}
    assert bans == {
        "mza.cz": ("/actapublica/matrika/hledani", MZA),
        "actapublica.eu": (None, ACTAPUBLICA),
        "digi.ceskearchivy.cz": (None, TREBON),
        "soapraha.cz": (None, PRAHA),
        "archives.cz": (None, OPAVA),
        "digi.ahmp.cz": (None, AHMP),
        "digi-images.ahmp.cz": (None, AHMP),
        "digibadatelna.plzen.eu": (None, PLZEN),
    }
    assert {s.suffix for s in rules.sites if s.image_403_stops} == {"soalitomerice.cz"}  # soal_zoomify.py
    assert rules.free == (
        "localhost", "127.0.0.1", "::1", "0.0.0.0", "netlify.app", "netlify.com", "workers.dev", "cloudflare.com",
        "github.com", "githubusercontent.com", "npmjs.org", "pypi.org", "pythonhosted.org",
    )  # fmt: skip
    assert rules.user_agent == "Mozilla/5.0 (rodokmen)"
    assert rules.stops_s == (30 * 60, 2 * 3600, 8 * 3600) and rules.window_s == 24 * 3600
    assert rules.image_pattern == (
        r"\.(jpe?g|png|gif|webp|tiff?|jp2|bmp)(\?|$)|_files/|/tilegroup|/ximage/|zoomify|iipsrv|"
        r"isrv8\.cgi|/iiif/|/tile|/image/|/thumb|//img\.|/referencedfiles/"
    )
    (licence,) = rules.licences_403
    assert licence.host == r"kramerius|(^|\.)(ndk|digitalniknihovna|ceskadigitalniknihovna)\.cz$"
    assert licence.path == r"/(item|uuid)[/:].*/(ocr|streams|full|image|thumb|preview|foxml)|/iiif/|/ocr\b|/img\b"


def test_volume_patterns_of_browser_portals(rules: Rules) -> None:
    """A site that has a link without an adapter says what its volumes look like."""
    patterns = {s.suffix for s in rules.sites if s.volume_pattern is not None}
    assert patterns == {"digi.ceskearchivy.cz", "soapraha.cz", "archives.cz"}
    assert patterns == {s.suffix for s in rules.sites if s.permalink and s.access is Access.BROWSER}


def test_portals_are_described(rules: Rules) -> None:
    by_suffix = {s.suffix: s for s in rules.sites}
    for suffix in ("familysearch.org", "geneteka.genealodzy.pl", "digi.ceskearchivy.cz", "digi.ahmp.cz"):
        assert by_suffix[suffix].access is Access.BROWSER, suffix
    for suffix in ("aron.vychodoceskearchivy.cz", "portafontium.eu", "soalitomerice.cz", "anno.onb.ac.at"):
        assert by_suffix[suffix].access is Access.SCRIPT, suffix
    assert by_suffix["portafontium.eu"].extra_ca == "geant_tls_rsa_1.pem"
    assert all(s.name and s.checked >= date(2026, 11, 1) for s in rules.sites)


def test_project_override(tmp_path: Path) -> None:
    project = project_with(tmp_path, '\n[archives."aron.vychodoceskearchivy.cz"]\nrequest_s = 5.0\n')
    assert group(load_rules(project), "aron.vychodoceskearchivy.cz") == ("aron.vychodoceskearchivy.cz", 5.0, 2.0, 10.0)
    assert group(load_rules(None), "aron.vychodoceskearchivy.cz")[1] == 2.0  # packaged rules stay untouched


def test_override_of_ban_only_site_keeps_host_key(tmp_path: Path) -> None:
    rules = load_rules(project_with(tmp_path, '\n[archives."soapraha.cz"]\nrequest_s = 20\n'))
    assert group(rules, "ebadatelna.soapraha.cz") == ("ebadatelna.soapraha.cz", 20.0, 0.1, 10.0)
    assert rules.check_ban("https://ebadatelna.soapraha.cz/d/1/2") is not None


def new_site(suffix: str, extra: str = "") -> str:
    return f'\n[archives."{suffix}"]\nname = "X"\naccess = "script"\nchecked = 2026-12-01\n{extra}'


def test_new_site_from_project(tmp_path: Path) -> None:
    rules = load_rules(project_with(tmp_path, new_site("Example.ORG.", "request_s = 7.0\n")))
    assert group(rules, "example.org") == ("example.org", 7.0, 7.0, 10.0)  # images no faster than pages


@pytest.mark.parametrize("extra", ["", "request_s = 7.0\n"])
def test_new_site_keeps_the_state_of_each_host(tmp_path: Path, extra: str) -> None:
    """The old brake, other projects and the packaged rules know nothing of it: a stop has to be in the same file."""
    ours = load_rules(project_with(tmp_path, new_site("foo.invalid", extra)))
    for host in ("foo.invalid", "www.foo.invalid", "img.www.foo.invalid"):
        assert group(ours, host)[0] == group(load_rules(None), host)[0] == host


def test_new_site_image_and_no_limit(tmp_path: Path) -> None:
    extra = new_site("example.org", "request_s = 7\nimage_s = 1\n") + new_site("example.net")
    rules = load_rules(project_with(tmp_path, extra))
    assert group(rules, "example.org") == ("example.org", 7.0, 1.0, 10.0)
    assert group(rules, "www.example.net") == ("www.example.net", 2.0, 0.1, 10.0)


@pytest.mark.parametrize(
    ("suffix", "packaged"),
    [
        ("www.portafontium.eu", "portafontium.eu"),
        ("Digi.Archives.cz.", "archives.cz"),
        ("ebadatelna.soapraha.cz", "soapraha.cz"),
        ("slow.mza.cz", "mza.cz"),
        ("ahmp.cz", "digi.ahmp.cz"),
        ("eu", "portafontium.eu"),
        ("cz", ".cz"),
    ],
)
def test_new_site_above_or_below_a_packaged_one_is_refused(tmp_path: Path, suffix: str, packaged: str) -> None:
    project = project_with(tmp_path, new_site(suffix, "request_s = 30\n"))
    with pytest.raises(RodokmenError) as e:
        load_rules(project)
    assert e.value.code == "config_invalid"
    assert packaged in e.value.message and e.value.hint is not None and "[archives." in e.value.hint


def test_new_site_with_empty_suffix_is_refused(tmp_path: Path) -> None:
    project = project_with(tmp_path, new_site("."))
    with pytest.raises(RodokmenError) as e:
        load_rules(project)
    assert e.value.code == "config_invalid"


@pytest.mark.parametrize("field", ["script_paths", "ban_text"])
def test_new_site_with_empty_regex_is_refused(tmp_path: Path, field: str) -> None:
    with pytest.raises(RodokmenError) as e:
        project_with(tmp_path, new_site("example.org", f'{field} = ""\n'))
    assert e.value.code == "config_invalid" and field in e.value.message


@pytest.mark.parametrize(
    ("suffix", "line", "field"),
    [
        ("mza.cz", "request_s = 0.01", "request_s"),
        ("mza.cz", "image_s = 3.9", "image_s"),
        ("mza.cz", "browser_s = 10", "browser_s"),
        ("soapraha.cz", "request_s = 0.9", "request_s"),  # no own value: the common floor
        ("soapraha.cz", "image_s = 0.05", "image_s"),
        ("soapraha.cz", "browser_s = 4.9", "browser_s"),
        ("archives.cz", "browser_s = 9", "browser_s"),  # known to block: the pace of today is its floor
        ("familysearch.org", "browser_s = 9", "browser_s"),
        ("soalitomerice.cz", "browser_s = 9", "browser_s"),
        ("mza.cz", "stops_s = [1800, 3600, 28800]", "stops_s"),
        ("soapraha.cz", "stops_s = [60, 3600, 28800]", "stops_s"),
        ("soapraha.cz", "stops_s = [7200, 3600, 28800]", "stops_s"),
        ("aron.vychodoceskearchivy.cz", "image_s = 0.9", "image_s"),
        ("mza.cz", "views_per_day = 16", "views_per_day"),
        ("mza.cz", 'access = "script"', "access"),
        ("mza.cz", 'message = "ok"', "message"),
        ("mza.cz", 'script_paths = "/"', "script_paths"),
        ("archives.cz", 'ban_text = "(?!)"', "ban_text"),
        ("familysearch.org", 'access = "script"', "access"),
    ],
)
def test_packaged_site_cannot_be_loosened(tmp_path: Path, suffix: str, line: str, field: str) -> None:
    project = project_with(tmp_path, f'\n[archives."{suffix}"]\n{line}\n')
    with pytest.raises(RodokmenError) as e:
        load_rules(project)
    assert e.value.code == "config_invalid"
    assert field in e.value.message and suffix in e.value.message


def with_brake(tmp_path: Path, extra: str) -> Rules:
    return load_rules(project_with(tmp_path, extra))


def test_project_may_ask_faster_down_to_the_floor(tmp_path: Path) -> None:
    extra = '\n[archives."aron.vychodoceskearchivy.cz"]\nrequest_s = 1\nimage_s = 1\n'
    extra += '[archives."soapraha.cz"]\nbrowser_s = 5\n'
    rules = with_brake(tmp_path, extra)
    assert group(rules, "aron.vychodoceskearchivy.cz")[1:] == (1.0, 1.0, 10.0)
    assert group(rules, "ebadatelna.soapraha.cz")[1:] == (2.0, 0.1, 5.0)


def test_common_values_and_the_more_exact_one_wins(tmp_path: Path) -> None:
    extra = """
[brake]
browser_s = 5
stops_s = [1800, 3600, 14400]
connect_timeout_s = 20
read_timeout_s = 40
hook_timeout_s = 90

[archives."soapraha.cz"]
browser_s = 8
read_timeout_s = 200
"""
    rules = with_brake(tmp_path, extra)
    browser = {
        host: found.browser_s
        for host in ("digi.ceskearchivy.cz", "ebadatelna.soapraha.cz", "neznamy.example.org", "mza.cz", "archives.cz")
        if (found := rules.group_for(host))
    }
    assert browser == {
        "digi.ceskearchivy.cz": 5.0,
        "ebadatelna.soapraha.cz": 8.0,
        "neznamy.example.org": 5.0,
        "mza.cz": 15.0,  # has a value of its own in the package
        "archives.cz": 10.0,  # has none, but blocks
    }
    praha, mza = rules.group_for("https://ebadatelna.soapraha.cz/d/1/2"), rules.group_for("mza.cz")
    assert praha is not None and mza is not None
    assert (praha.connect_timeout_s, praha.read_timeout_s) == (20, 200)
    assert (praha.stops_s, mza.stops_s) == ((1800, 3600, 14400), (1800, 7200, 28800))
    assert rules.hook_timeout_s == 90


@pytest.mark.parametrize("line", ["browser_s = 4", "request_s = 0.5", "image_s = 0.01", "stops_s = [1, 2, 3]"])
def test_common_value_below_the_floor(tmp_path: Path, line: str) -> None:
    with pytest.raises(RodokmenError) as e:
        with_brake(tmp_path, f"\n[brake]\n{line}\n")
    assert e.value.code == "config_invalid" and "[brake]" in e.value.message and line.split()[0] in e.value.message


@pytest.mark.parametrize(
    "line", ["connect_timeout_s = 1", "read_timeout_s = 1000", "hook_timeout_s = 5", "stops_s = [1800]", "stop = false"]
)
def test_invalid_common_value(tmp_path: Path, line: str) -> None:
    with pytest.raises(RodokmenError) as e:
        with_brake(tmp_path, f"\n[brake]\n{line}\n")
    assert e.value.code == "config_invalid"


def test_new_site_may_not_go_below_the_floor(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as e:
        with_brake(tmp_path, new_site("example.org", "request_s = 0.2\n"))
    assert e.value.code == "config_invalid" and "request_s" in e.value.message


def test_packaged_pace_is_not_below_its_floor(rules: Rules) -> None:
    for site in rules.sites:
        limits = rules.limits(site)
        assert limits.request_s == (site.request_s or rules.request_s), site.suffix
        assert limits.image_s == (site.image_s or rules.image_s), site.suffix
        assert limits.browser_s == (site.browser_s or rules.browser_s), site.suffix
        assert limits.views_per_day == site.views_per_day and limits.stops_s == rules.stops_s, site.suffix


def test_daily_limit_may_be_lower_or_new(tmp_path: Path) -> None:
    extra = '\n[archives."mza.cz"]\nviews_per_day = 5\n[archives."ndk.cz"]\nviews_per_day = 100\n'
    rules = load_rules(project_with(tmp_path, extra))
    found = {site.suffix: site.views_per_day for site in rules.sites if site.views_per_day is not None}
    assert found == {"mza.cz": 5, "archives.cz": 50, "ndk.cz": 100}


def test_packaged_site_may_be_stricter(tmp_path: Path) -> None:
    extra = '\n[archives."MZA.cz"]\nrequest_s = 4\nimage_s = 9\nbrowser_s = 30\nname = "M"\nimage_403_stops = true\n'
    rules = load_rules(project_with(tmp_path, extra))
    found = rules.group_for("www.mza.cz")
    assert found is not None and found.rule is not None and found.rule.image_403_stops
    assert group(rules, "www.mza.cz") == ("mza.cz", 4.0, 9.0, 30.0)


@pytest.mark.parametrize(
    "url",
    [
        "digi.ahmp.cz/x?u=http://a",
        "//digi.ahmp.cz/x",
        "//digi.ahmp.cz/x?u=http://a",
        "HTTPS://digi.ahmp.cz/x",
        "http:/digi.ahmp.cz/x",
        "http:///digi.ahmp.cz/x",
        " digi.ahmp.cz:443/x",
        "digi.ahmp.cz:/x",
    ],
)
def test_ban_holds_for_any_way_of_writing_the_address(rules: Rules, url: str) -> None:
    assert rules.check_ban(url) is not None


def test_new_site_without_required_fields(tmp_path: Path) -> None:
    project = project_with(tmp_path, '\n[archives."example.org"]\nrequest_s = 5\n')
    with pytest.raises(RodokmenError) as e:
        load_rules(project)
    assert e.value.code == "config_invalid"
    assert all(word in e.value.message for word in ("example.org", "name", "access", "checked"))


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("request_s = 0", "request_s"),
        ("image_s = -1", "image_s"),
        ("browser_s = inf", "browser_s"),
        ('script_paths = "("', "script_paths"),
        ('ban_text = "[x"', "ban_text"),
        ('ban_text = "zablokován"', "ban_text"),
        ("suffix_group = false", "suffix_group"),
        ("image_403_stops = false", "image_403_stops"),
    ],
)
def test_invalid_override(tmp_path: Path, line: str, field: str) -> None:
    with pytest.raises(RodokmenError) as e:
        project_with(tmp_path, f'\n[archives."mza.cz"]\n{line}\n')
    assert e.value.code == "config_invalid"
    assert field in e.value.message


def test_config_toml_escapes_delete_character() -> None:
    config = ProjectConfig(data_format=1, name="a\x7fb", archives={"x\x7f.org": SiteOverride(name="c\x7f")})
    assert ProjectConfig.model_validate(tomllib.loads(config_toml(config))) == config


def test_config_toml_round_trips_archives() -> None:
    override = SiteOverride(
        name='Archiv "A"',
        access=Access.BROWSER,
        request_s=5,
        script_paths=r"/a\.b",
        ban_text=r"blocked|\xc3",
        image_403_stops=True,
        checked=date(2026, 12, 1),
    )
    brake = BrakeConfig(browser_s=6, stops_s=(1800, 3600, 14400), hook_timeout_s=60)
    archives = {"a.example.org": override, "mza.cz": SiteOverride(stops_s=(3600, 7200, 28800))}
    config = ProjectConfig(data_format=1, name="T", brake=brake, archives=archives)
    assert ProjectConfig.model_validate(tomllib.loads(config_toml(config))) == config
    assert "archives" not in config_toml(ProjectConfig(data_format=1, name="T"))


def test_forbidden_site_of_a_project_needs_no_message(tmp_path: Path) -> None:
    extra = "".join(
        f'\n[archives."{suffix}"]\nname = "Archiv"\naccess = "{access}"\nchecked = 2026-12-01\n'
        for suffix, access in (("stop.invalid", "forbidden"), ("look.invalid", "browser"))
    )
    rules = load_rules(project_with(tmp_path, extra))

    banned = rules.check_ban("https://www.stop.invalid/x")
    assert banned is not None and (banned.suffix, banned.bans_scripts) == ("stop.invalid", True)
    assert rules.check_ban("https://look.invalid/x") is None  # only the adapters stay away from it
