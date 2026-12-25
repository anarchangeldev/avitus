"""The check of the finished release: a leak is slipped into good files and has to be found."""

import gzip
import json
import os
import re
import shutil
import unicodedata
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import NamedTuple

import pytest
from PIL import Image

from rodokmen.model.base import evolve
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import EventFact, EventValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, FactKind, LifeStatus, PrivacyOverride, Restriction
from rodokmen.model.family import Note
from rodokmen.model.ids import NoteId, RecordId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.project import Project
from rodokmen.rules.living_names import NameWatch
from rodokmen.site.exceptions import Exceptions
from rodokmen.site.gate import check_release
from rodokmen.site.gate_people import people_of
from rodokmen.site.model import Edition, SiteProblem
from rodokmen.site.release import ReleaseDir
from tests.factories import fact, person
from tests.project import open_store
from tests.site.family import pid
from tests.site.project import sampled, site_project
from tests.site.sample import sample_entities
from tests.site.tiny_release import (
    LIVING_PAGE,
    PICTURE,
    RELEASE,
    fragment,
    list_files,
    page,
    put,
    tiny_release,
)

BIRTH = FactKind.BIRTH
OF_LEAKS = {"secret_leaked", "leak_unreadable"}  # the other lock, tried in test_leaks
EVA = "Eva Nováková"  # os-0020, living, and nobody else has the name
JAN = "Jan Novák"  # os-0001 lives, os-0004 does not


class Family(NamedTuple):
    project: Project
    watch: NameWatch

    def check(self, release: ReleaseDir, exceptions: Exceptions | None = None,
              excused: dict[Edition, list[str]] | None = None) -> tuple[SiteProblem, ...]:  # fmt: skip
        found = check_release(release, self.project, self.watch, exceptions, excused).problems
        return tuple(p for p in found if p.rule not in OF_LEAKS)

    def leaks(self, release: ReleaseDir) -> set[str]:
        return {p.rule for p in check_release(release, self.project, self.watch).problems} & OF_LEAKS


@pytest.fixture(scope="module")
def family(tmp_path_factory: pytest.TempPathFactory) -> Family:
    return family_of(tmp_path_factory.mktemp("family"))


def family_of(root: Path, *changed: Entity) -> Family:
    root.mkdir(exist_ok=True)
    project = site_project(root, *changed)
    with open_store(project) as store:
        return Family(project, NameWatch.of(store, project.config))


@pytest.fixture
def release(tmp_path: Path) -> ReleaseDir:
    return tiny_release(tmp_path)


type Rules = Callable[[], set[str]]


@pytest.fixture
def rules(release: ReleaseDir, family: Family) -> Rules:
    def found() -> set[str]:
        list_files(release)
        return {p.rule for p in problems(release, family)}

    return found


def problems(release: ReleaseDir, family: Family) -> tuple[SiteProblem, ...]:
    return family.check(release)


def test_good_release_passes(release: ReleaseDir, family: Family) -> None:
    assert problems(release, family) == ()


def cbor(*texts: str) -> bytes:
    items = b"".join(b"\x78" + bytes([len(t.encode())]) + t.encode() for t in texts)
    return gzip.compress(b"pagefind_dcd" + bytes([0x80 + len(texts)]) + items, mtime=0)


NFD = unicodedata.normalize("NFD", EVA)
LEAKS: dict[str, tuple[str, str | bytes]] = {
    "html_text": ("x.html", page("Nic", f"<p>Babička s vnučkou: {EVA}.</p>")),
    "declined": ("x.html", page("Nic", "<p>Dopis pro Evu Novákovou.</p>")),
    "html_attribute": ("x.html", page("Nic", f'<p title="{EVA}">Vnučka</p>')),
    "html_alt": ("x.html", page("Nic", f'<svg aria-label="{EVA}"></svg>')),
    "html_meta": ("x.html", page(f"{EVA} · Rodokmen", "")),
    "html_comment": ("x.html", page("Nic", f"<!-- {EVA} -->")),
    "html_entity": ("x.html", page("Nic", "<p>Eva Nov&aacute;kov&#225;</p>")),
    "html_twice_escaped": ("x.html", page("Nic", "<p>Eva Nov&amp;aacute;kov&amp;#225;</p>")),
    "html_split_by_tags": ("x.html", page("Nic", "<p><b>Eva</b> Nov<i>ák</i>ová</p>")),
    "html_glued_tags": ("x.html", page("Nic", "<p><span>Eva</span><span>Nováková</span></p>")),
    "html_two_lines": ("x.html", page("Nic", "<p>Eva\n\n   Nováková</p>")),
    "html_break": ("x.html", page("Nic", "<p>Eva<br>Nováková</p>")),
    "html_hard_space": ("x.html", page("Nic", "<p>Eva&nbsp;Nováková</p>")),
    "html_soft_hyphen": ("x.html", page("Nic", "<p>Eva Nová&shy;ková</p>")),
    "html_decomposed": ("x.html", page("Nic", f"<p>{NFD}</p>")),
    "html_glued_year": ("x.html", page("Nic", "<p>Eva Nováková1983</p>")),
    "html_url": ("x.html", page("Nic", '<a href="https://example.org/?q=Eva%20Nov%C3%A1kov%C3%A1">odkaz</a>')),
    "json_in_html": ("x.html", page("Nic", f'<script type="application/json">{{"a": ["{EVA}"]}}</script>')),
    "json_escaped": ("x.html", page("Nic", f'<script type="application/json">{json.dumps([EVA])}</script>')),
    "json_in_parts": ("_astro/x.json", '{"given": "Eva", "years": "", "surname": "Nováková"}'),
    "json_in_two_values": ("_astro/x.json", '{"given": "Eva Marie", "years": "1920", "surname": "Nováková"}'),
    "row": ("x.html", page("Nic", "<table><tr><td>Eva Marie</td><td>učitelka</td><td>Nováková</td></tr></table>")),
    "initial": ("x.html", page("Nic", "<p>Dopis od E. Novákové</p>")),
    "json_with_html": ("_astro/x.json", json.dumps({"html": "<p><b>Eva</b> <i>Nováková</i></p>"})),
    "js": ("_astro/x.js", f'const a=[{{name:"{EVA}"}}];'),
    "js_escaped": ("_astro/x.js", r"const a='Eva Nov\u00e1kov\xe1';"),
    "js_template": ("_astro/x.js", f"const a=JSON.parse(`{json.dumps([EVA])}`);"),
    "js_after_regex": ("_astro/x.js", f'const r=/["\']/g,a="{EVA}";'),
    "js_in_parts": ("_astro/x.js", 'const a={given:"Eva",surname:"Nováková"};'),
    "js_comment": ("_astro/x.js", f"/* pro {EVA} */"),
    "css": ("_astro/x.css", r'p::after{content:"Eva Nov\e1 kov\e1"}'),
    "svg": ("_astro/x.svg", f'<svg xmlns="http://www.w3.org/2000/svg"><text>{EVA}</text></svg>'),
    "file_name": ("_astro/eva-novakova.js", "1"),
    "folder_name": ("Eva_Nováková/index.html", page("Nic", "")),
    "pagefind_fragment": ("pagefind/fragment/cs_2.pf_fragment", fragment(f"Vnučka: {EVA}.")),
    "pagefind_filter": ("pagefind/filter/cs_2.pf_filter", cbor("osoba", EVA)),
}


@pytest.mark.parametrize("leak", LEAKS)
def test_living_name_anywhere_stops_the_overview(leak: str, release: ReleaseDir, rules: Rules) -> None:
    name, content = LEAKS[leak]
    put(release.edition(Edition.PREHLED) / name, content)
    assert rules() == {"living_name"}


def test_relative_only_the_living_are_called_like_stops_the_overview(release: ReleaseDir, rules: Rules) -> None:
    put(release.edition(Edition.PREHLED) / "x.html", page("Nic", "<p>S babičkou Evou, děda Jan</p>"))
    assert rules() == {"given_name"}


def test_example_in_a_form_is_no_relative(release: ReleaseDir, rules: Rules) -> None:
    form = "<form><label>Napiš, kdo jsi, třeba ‚dcera Eva‘ <input></label></form>"
    put(release.edition(Edition.PREHLED) / "x.html", page("Nic", form))
    assert rules() == set()


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("x.html", page("Nic", "<p>žijící osoba, narozená 1983</p>")),
        ("x.html", page("Nic", "<p>žijící osoba slaví 7. 6.</p>")),
        ("x.html", page("Nic", "<ul><li>žijící osoba</li><li>* 1983</li></ul>")),
        ("x.html", page("Nic", "<table><tr><td>žijící osoba</td><td>dcera</td><td>1983</td></tr></table>")),
        ("_astro/x.json", json.dumps([{"name": "žijící osoba", "years": "* 1983"}])),
    ],
)
def test_date_of_somebody_living_stops_the_overview(name: str, content: str | bytes, release: ReleaseDir,
                                                    rules: Rules) -> None:  # fmt: skip
    put(release.edition(Edition.PREHLED) / name, content)
    assert rules() == {"living_detail"}


def test_dates_of_the_dead_next_to_somebody_living_pass(release: ReleaseDir, rules: Rules) -> None:
    dead = '<a href="/osoba/os-0004/">Jan Novák 1920–1995</a>'
    main = f"<p>Otec {dead}, syn žijící osoba</p><p>Zemřel 1995. Vnučka je žijící osoba.</p><p>1995</p>"
    row = f"<table><tr><td>{dead}</td><td>žijící osoba</td></tr></table>"
    put(release.edition(Edition.PREHLED) / "x.html", page("Nic", main + row))
    assert rules() == set()


def test_exception_of_a_text_holds_in_its_edition(release: ReleaseDir, family: Family) -> None:
    text = "Mlýn od roku 1948 drží žijící osoba."
    put(release.edition(Edition.PREHLED) / "x.html", page("Nic", f"<p>{text}</p>"))
    list_files(release)
    assert family.check(release, excused={Edition.PREHLED: [text]}) == ()
    assert [p.rule for p in family.check(release, excused={Edition.VSE: [text]})] == ["living_detail"]


def test_who_is_living_is_decided_from_the_database(release: ReleaseDir, family: Family, tmp_path: Path) -> None:
    """The composer thinks os-0020 is dead; the check reads her file."""
    dead = family_of(tmp_path / "dead", evolve(person(pid(20)), life=LifeStatus.DECEASED))
    put(release.edition(Edition.PREHLED) / "_astro/x.json", '{"os-0020": 1}')
    list_files(release)
    found = Family(family.project, dead.watch).check(release)
    assert [(p.rule, p.entity) for p in found] == [
        ("living_missed", "os-0020"), ("living_id", "prehled/_astro/x.json"),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("life", "privacy", "born", "private"),
    [
        (LifeStatus.LIVING, None, "1850", True),
        (LifeStatus.DECEASED, None, "1983", False),
        (LifeStatus.DECEASED, PrivacyOverride.HIDE, "1850", True),
        (LifeStatus.LIVING, PrivacyOverride.PUBLISH, "1983", False),
        (LifeStatus.UNKNOWN, None, None, True),
        (LifeStatus.UNKNOWN, None, "1983", True),
        (LifeStatus.UNKNOWN, None, "1850", False),
    ],
)
def test_living_as_the_check_sees_them(life: LifeStatus, privacy: PrivacyOverride | None, born: str | None,
                                       private: bool, tmp_path: Path) -> None:  # fmt: skip
    def birth(id: str, year: str, certainty: Certainty) -> Entity:
        value, proof = EventValue(date=parse_cs(year)), (EvidenceRef(record=RecordId("ci-000004")),)
        return fact(FactKind.BIRTH, id, "os-0900", value=value, certainty=certainty, evidence=proof)

    who = evolve(person("os-0900"), life=life, privacy=privacy)
    wrong = birth("tv-000900", "1700", Certainty.DISPROVED)
    births = [wrong, birth("tv-000901", born, Certainty.FAMILY)] if born else []
    made = family_of(tmp_path, who, *births)
    assert ("os-0900" in people_of(made.project).private) is private
    assert people_of(made.project).private == made.watch.private


def test_living_name_in_a_personal_file_stops_the_overview(release: ReleaseDir, rules: Rules) -> None:
    text = json.dumps({"format": 1, "release": RELEASE, "ancestors": [{"person": {"name": EVA}}]})
    put(release.personal(Edition.PREHLED) / "os-0001.json", text)
    assert rules() == {"living_name"}


def test_the_finding_says_where_and_who(release: ReleaseDir, family: Family) -> None:
    for n in range(3):
        put(release.edition(Edition.PREHLED) / f"x{n}.html", page("Nic", f"<p>Vnučka {EVA}</p>"))
    list_files(release)
    [problem] = problems(release, family)
    assert problem.entity == "prehled/x0.html"
    assert "os-0020" in problem.message and EVA in problem.message and "(a v dalších 2)" in problem.message


def test_a_dead_person_without_a_surname_is_not_a_living_one_of_that_line(release: ReleaseDir, rules: Rules) -> None:
    """The list of people has the line in another cell; „rodné příjmení neznáme“ says that the two are not one name."""
    row = "<table><tr><td><a>Eva</a>{}</td><td>Novákovi</td></tr></table>"
    path = release.edition(Edition.PREHLED) / "x.html"
    put(path, page("Nic", row.format("")))
    assert rules() == {"living_name"}
    put(path, page("Nic", row.format('<span class="muted small"> (rodné příjmení neznáme)</span>')))
    assert rules() == set()


# os-0017 is dead, here not for long; his given name with the label of a line reads like os-0021, who lives
DEAD = '<a href="/osoba/os-0017/">Tomáš Hájek</a>'
DEAD_WITH_YEARS = '<a href="/osoba/os-0017/"><span>Tomáš Hájek</span><span>† před 1931</span></a>'
LINE = '<a class="chip" href="/rod/pj-0001/"><span></span>Novákovi</a>'


@pytest.fixture(scope="module")
def with_label(tmp_path_factory: pytest.TempPathFactory) -> Family:
    line = sampled(Surname, SurnameId("pj-0001"), family_label="Novákovi")
    born = next(f for f in sample_entities() if isinstance(f, EventFact) and (f.person, f.kind) == (pid(17), BIRTH))
    young = evolve(born, value=EventValue(date=parse_cs("1940")))
    return family_of(tmp_path_factory.mktemp("label"), line, young)


def found_in(release: ReleaseDir, family: Family) -> set[str]:
    list_files(release)
    return {p.rule for p in family.check(release)}


def with_line(release: ReleaseDir, main: str) -> None:
    folder = release.edition(Edition.PREHLED)
    put(folder / "x.html", page("Nic", main))
    put(folder / "osoba/os-0017/index.html", page("Tomáš Hájek", ""))
    put(folder / "rod/pj-0001/index.html", page("Novákovi", ""))


@pytest.mark.parametrize(
    "main",
    [
        f"<table><tr><td>{DEAD}</td><td>1860–1931</td><td>{LINE}</td></tr></table>",
        f"<p>{LINE}: {DEAD}</p>",
        f"<p>{LINE}: {DEAD_WITH_YEARS}, {DEAD}</p>",
        f"<p>{DEAD} {LINE}</p>",
    ],
)
def test_the_dead_beside_the_label_of_a_line_pass(main: str, release: ReleaseDir, with_label: Family) -> None:
    with_line(release, main)
    assert found_in(release, with_label) == set()


def in_row(*cells: str) -> str:
    return f"<table><tr>{''.join(f'<td>{cell}</td>' for cell in cells)}</tr></table>"


def to_dead(name: str) -> str:
    return f'<a href="/osoba/os-0017/">{name}</a>'


def to_line(name: str) -> str:
    return f'<a href="/rod/pj-0001/">{name}</a>'


@pytest.mark.parametrize(
    "main",
    [
        in_row("Tomáš", "Novák"),
        in_row("Tomáš", LINE),
        in_row(DEAD, "Novák"),
        in_row(DEAD, "Novákovi"),
        in_row(to_dead("Tomáš"), LINE),
        in_row(DEAD, to_line("Novák")),
        in_row(DEAD, LINE, "Novákovi"),
        f"<p>Novákovi: {DEAD}</p>",
        f"<p>{DEAD} Novák</p>",
        f"<p>Tomáš {LINE}: {DEAD}</p>",
        f"<p>{DEAD}, Tomáš {LINE}</p>",
        f"<p>{LINE}: {DEAD}, Tomáš Novák</p>",
        f"<p>{LINE}: {to_dead('Tomáš')}</p>",
        f"<p>{LINE}: {to_dead('Tomáš Novák')}</p>",
        f"<p>{LINE}: {to_dead('Tomáš Hájek, Tomáš')}</p>",
        f"<p>{to_line('Novák')}: {DEAD}</p>",
        f"<p>{to_line('Tomáš Novák')}: {DEAD}</p>",
        f"<p>{LINE}: {DEAD.replace('os-0017', 'os-0004')}</p>",
        f"<p>{LINE}: {DEAD.replace('/osoba/', 'https://example.org/osoba/')}</p>",
        f"<p>{LINE}: {to_dead('<b>Tomáš Hájek</b><p></p>')}</p><p>Tomáš Hájek Novákovi</p>",
        f'<p title="Novákovi: Tomáš Hájek">{LINE}: {DEAD}</p>',
    ],
)
def test_living_name_beside_or_in_such_links_still_stops(main: str, release: ReleaseDir, with_label: Family) -> None:
    with_line(release, main)
    assert "living_name" in found_in(release, with_label)


@pytest.mark.parametrize("text", ["Novákovi: Tomáš Hájek", "Tomáš Hájek Novákovi", "Předek Tomáš Novák"])
def test_the_search_knows_no_links_so_every_such_name_stops(text: str, release: ReleaseDir, with_label: Family) -> None:
    with_line(release, f"<p>{LINE}: {DEAD}</p>")
    put(release.edition(Edition.PREHLED) / "pagefind/fragment/cs_2.pf_fragment", fragment(text))
    assert found_in(release, with_label) == {"living_name"}


def test_unrelated_blocks_are_not_one_name(release: ReleaseDir, rules: Rules) -> None:
    main = (
        "<ul><li>Karel Eva</li><li>Nováková</li></ul><table><tr><td>Marek a Eva</td><td>Nováková Anna</td></tr></table>"
    )
    put(release.edition(Edition.PREHLED) / "x.html", page("Nic", main))
    put(release.edition(Edition.PREHLED) / "_astro/x.js", 'const a=["paní Eva","Nováková Anna"];')
    assert rules() == set()


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("x.html", page("Nic", '<a href="/osoba/os-0004/" data-id="os-0020">Vnučka</a>')),
        ("x.html", page("Nic", "<p>os&#45;0020</p>")),
        ("_astro/x.js", r'const a="os\u002d0020";'),
        ("_astro/x.json", '{"os-0020": 1}'),
        ("osoba/os-0020/index.html", page("Nic", "")),
        ("pagefind/filter/cs_2.pf_filter", cbor("os-0020")),
    ],
)
def test_id_of_a_living_person_stops_the_overview(name: str, content: str | bytes, release: ReleaseDir,
                                                  rules: Rules) -> None:  # fmt: skip
    put(release.edition(Edition.PREHLED) / name, content)
    assert rules() == {"living_id"}


def test_id_in_a_personal_file_of_the_overview_stops(release: ReleaseDir, rules: Rules) -> None:
    text = json.dumps({"format": 1, "release": RELEASE, "relations": {"os-0020": "sestra"}})
    put(release.personal(Edition.PREHLED) / "os-0001.json", text)
    assert rules() == {"living_id"}


def test_dead_namesake_passes(release: ReleaseDir, rules: Rules) -> None:
    put(release.edition(Edition.PREHLED) / "x.html", page("Nic", f'<p><b data-os="os-0004">{JAN}</b> byl truhlář.</p>'))
    assert rules() == set()


@pytest.mark.parametrize(
    ("name", "content", "rule"),
    [
        ("x.html", page("Nic", f'<img src="/media/{PICTURE}">'), "full_only"),
        ("_astro/x.jpg", b"\xff\xd8", "unknown_file"),
        ("_astro/x.png", b"\x89PNG", "unknown_file"),
        ("_astro/x.js.map", "{}", "unknown_file"),
        (".DS_Store", b"\0", "unknown_file"),
        ("x.html", page("Nic", '<a href="/api/x" data-to="/vyzkum/denik/">Deník</a>'), "full_only"),
        ("vyzkum/index.html", page("Nic", ""), "full_only"),
        ("_astro/x.js", 'const a="/pomozte/";', "full_only"),
        ("x.html", page("Nic", "<p>ci-000004</p>"), "full_only"),
        ("x.html", page("Nic", f'<img src="data:image/jpeg;base64,{"A" * 300}">'), "picture"),
        ("ucet/index.html", page("Nic", ""), "reserved_path"),
        ("api/ja.json", "{}", "reserved_path"),
        ("_astro/x.html", b"\xff\xfe\xfa", "unreadable"),
        ("_astro/x.json", "{", "unreadable"),
        ("x.html", page("Nic", '<script type="application/json">{</script>'), "unreadable"),
        ("pagefind/fragment/cs_2.pf_fragment", b"not gzip", "unreadable"),
        ("pagefind/index/cs_2.pf_index", gzip.compress(b"pagefind_dcd\x82\x61", mtime=0), "unreadable"),
        ("_astro/x.woff2", b"Eva", "unreadable"),
    ],
)
def test_photo_unknown_file_or_research_page_stops_the_overview(name: str, content: str | bytes, rule: str,
                                                                release: ReleaseDir, rules: Rules) -> None:  # fmt: skip
    put(release.edition(Edition.PREHLED) / name, content)
    assert rules() == {rule}


def test_link_made_by_code_is_no_research_page(release: ReleaseDir, rules: Rules) -> None:
    put(release.edition(Edition.PREHLED) / "_astro/x.js", "const a=e=>`/zapis/${e}/`;")
    assert rules() == set()


@pytest.mark.parametrize(
    "main",
    [
        "<p>Narozen 1980.</p>",
        "<p>Slaví 5. března.</p>",
        "<p>Narození: v Testově</p>",
        "<p>jan@example.org</p>",
        "<p>Volej 601 234 567</p>",
        '<p><a href="/osoba/os-0001/">Jan 1980</a></p>',
        "<p>Je lékař v Lhotce.</p>",
        "<h2>Bydliště</h2>",
        '<p>Matka: <a href="/osoba/os-0004/">Marie Hájková</a>, učitelka</p>',
        "<figure><figcaption>Narozen 7. 6. 1983</figcaption></figure>",
        '<img src="/x.svg" alt="Jan 7. 6. 1983">',
    ],
)
def test_year_on_a_living_persons_page_stops_the_full_edition(main: str, release: ReleaseDir, rules: Rules) -> None:
    put(release.edition(Edition.VSE) / LIVING_PAGE, page(JAN, f'{main}<img src="/media/{PICTURE}">'))
    assert "living_page" in rules()


def test_headings_relatives_and_pictures_of_a_living_person_pass(release: ReleaseDir, family: Family) -> None:
    dead = '<a href="/osoba/os-0004/">Marie Hájková 1955–2015</a>'
    main = (
        f"<h2>Rodina</h2><h3>Rodiče</h3><p>Matka: {dead}</p><p>Otec: zatím neznámý</p><p>(bez jména)</p>"
        '<p>→ <a href="/rod/pj-0001/">Rod</a></p>'
        f'<figure><img src="/media/{PICTURE}" alt="Mlýn 1890"><figcaption>Mlýn 1890, rok 1960</figcaption></figure>'
    )
    put(release.edition(Edition.VSE) / LIVING_PAGE, page(JAN, main))
    put(release.edition(Edition.VSE) / "rod/pj-0001/index.html", page("Rod", ""))
    list_files(release)
    assert {p.rule for p in family.check(release)} == {"living_page"}  # 1960 needs an exception
    assert family.check(release, excused={Edition.VSE: ["Mlýn 1890, rok 1960"]}) == ()


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("x.html", page("Nic", f"<p>{EVA} se narodila 1983.</p>")),
        ("x.html", page("Nic", '<p><a href="/osoba/os-0020/">Evička</a>, narozená 1983</p>')),
        ("x.html", page("Nic", f"<ul><li>{EVA}</li><li>* 1983</li></ul>")),
        ("x.html", page("Nic", f"<p>{EVA}, eva@example.org</p>")),
        ("_astro/x.json", json.dumps([{"id": "os-0020", "years": "* 1983"}])),
        ("_astro/x.json", json.dumps([{"name": EVA, "years": "* 1983"}])),
        ("_astro/x.json", json.dumps([f"{EVA} (1983)"])),
    ],
)
def test_date_of_a_living_person_stops_the_full_edition(name: str, content: str, release: ReleaseDir,
                                                        rules: Rules) -> None:  # fmt: skip
    put(release.edition(Edition.VSE) / name, content)
    assert rules() == {"living_detail"}


def table(*rows: tuple[str, ...]) -> str:
    return f"<table>{''.join(f'<tr>{"".join(f"<td>{c}</td>" for c in row)}</tr>' for row in rows)}</table>"


def test_date_of_the_next_entry_is_not_of_the_one_before(release: ReleaseDir, rules: Rules) -> None:
    main = table(("—", "křest", EVA), ("3. 4. 1983", "sňatek", "Praha"), ("1984", "křest", "Praha"))
    put(release.edition(Edition.VSE) / "x.html", page("Nic", main))
    assert rules() == set()


@pytest.mark.parametrize(
    "main",
    [
        table(("3. 4. 1983", "křest", EVA), ("1. 1. 1850", "sňatek", "Praha")),  # its own date
        table(("1. 1. 1850", "křest", EVA, "3. 4. 1983"), ("1. 1. 1851", "sňatek", "Praha")),
        table(("1. 1. 1850", "křest", f"{EVA}<p>1983</p>"), ("1. 1. 1851", "sňatek", "Praha")),
        table(("nar. asi 1983", "křest", EVA), ("1. 1. 1850", "sňatek", "Praha")),
        table((EVA,), ("3. 4. 1983", "narození", "Praha")),  # the first row is a heading, not an entry
        table((EVA, "Praha", EVA), ("3. 4. 1983", "narození", "Praha")),
        table(("—", EVA), ("* 1983", "Praha")),
        table(("—", EVA), ("nar. 1983", "Praha")),
        table(("—", EVA), ("3. 4. 1983",)),  # nothing the date would belong to
        table(("—", EVA)) + table(("3. 4. 1983", "narození")),
        table(("—", EVA)) + "<p>3. 4. 1983</p>",
        table(("—", EVA), (table(("3. 4. 1983", "narození")), "Praha")),
        f"<ul><li>{EVA}</li><li>3. 4. 1983</li></ul>",
        f"<dl><dt>{EVA}</dt><dd>3. 4. 1983</dd></dl>",
    ],
)
def test_date_that_may_be_of_the_living_person_before_it_stops(main: str, release: ReleaseDir, rules: Rules) -> None:
    put(release.edition(Edition.VSE) / "x.html", page("Nic", main))
    assert rules() == {"living_detail"}


def test_exception_for_an_entry_holds_whatever_comes_after_it(release: ReleaseDir, family: Family) -> None:
    def hint(following: str) -> str:
        main = table(("28. 11. 1911", "sňatek", EVA), (following, "křest", "Praha"))
        put(release.edition(Edition.VSE) / "x.html", page("Nic", main))
        list_files(release)
        [problem] = problems(release, family)
        return problem.hint

    assert hint("30. 6. 1912") == hint("24. 12. 1911")


def test_dates_of_the_dead_next_to_a_living_person_pass(release: ReleaseDir, rules: Rules) -> None:
    main = (
        f'<p>Dcera: {EVA}<br>Matka: <a href="/osoba/os-0004/">Marie Hájková 1955–2015</a></p>'
        '<ul><li><time datetime="2026-12-22">22. 12. 2026</time> <a href="/osoba/os-0020/">Eva Nováková</a></li></ul>'
    )
    put(release.edition(Edition.VSE) / "x.html", page("Nic", main))
    assert rules() == set()


def test_only_the_day_of_the_news_is_let_through(release: ReleaseDir, rules: Rules) -> None:
    main = f"<ul><li><time>22. 12. 2026</time> {EVA}, narozená 3. 4. 2026</li></ul>"
    put(release.edition(Edition.VSE) / "x.html", page("Nic", main))
    assert rules() == {"living_detail"}


def test_detail_with_an_exception_passes(release: ReleaseDir, family: Family) -> None:
    put(release.edition(Edition.VSE) / "x.html", page("Nic", f"<p>{EVA} vzpomíná na rok 1948.</p>"))
    list_files(release)
    [problem] = problems(release, family)
    [sha] = re.findall(r"[0-9a-f]{64}", problem.hint)
    entry = {"entity": "vse", "field": "text", "rule": "detail", "sha256": sha, "reason": "rok mlýna"}
    allowed = Exceptions.model_validate({"exception": [entry]})
    assert family.check(release, allowed) == ()


def test_text_with_an_exception_in_the_database_passes_where_it_stands(release: ReleaseDir, family: Family) -> None:
    text = '<a href="/osoba/os-0020/">Eva Nováková</a> vzpomíná na rok <strong>1948</strong>.'
    main = f"<ul><li>Cíl: {text}</li></ul>"
    put(release.edition(Edition.VSE) / "x.html", page("Nic", main))
    list_files(release)
    assert family.check(release, excused={Edition.VSE: [text]}) == ()
    put(release.edition(Edition.VSE) / "x.html", page("Nic", f"{main}<p>{EVA} * 1983</p>"))
    assert [p.rule for p in family.check(release, excused={Edition.VSE: [text]})] == ["living_detail"]


def test_broken_link_and_orphan_picture_stop(release: ReleaseDir, family: Family) -> None:
    put(release.edition(Edition.VSE) / "x.html", page("Nic", '<a href="/osoba/os-9999/">Kdo</a><img src="/media/b">'))
    put(release.edition(Edition.PREHLED) / "_astro/a.css", "body{background:url(chybi.svg)}")
    put(release.media / ("c" * 64 + ".pdf"), b"%PDF-1.4")
    list_files(release)
    found = problems(release._replace(prepared=release.prepared | {"c" * 64 + ".pdf"}), family)
    assert {(p.rule, p.entity) for p in found} == {
        ("broken_link", "vse/x.html"),
        ("broken_link", "prehled/_astro/a.css"),
        ("missing_media", "/media/b"),
        ("orphan_media", f"/media/{'c' * 64}.pdf"),
    }


def test_picture_with_a_place_in_it_stops(release: ReleaseDir, family: Family) -> None:
    exif = Image.Exif()
    exif[0x010E] = "doma"
    picture = BytesIO()
    Image.new("L", (4, 4)).save(picture, "WEBP", exif=exif)
    (release.media / PICTURE).write_bytes(picture.getvalue())
    assert [p.rule for p in problems(release, family)] == ["unreadable"]


def _no_file_of_a_person(r: ReleaseDir) -> None:
    (r.personal(Edition.VSE) / "os-0020.json").unlink()


def _dead_with_an_account(r: ReleaseDir) -> None:
    rows = [{"id": id, "name": "Kdosi", "relation": None} for id in ("os-0001", "os-0020", "os-0004")]
    put(r.path / "osobni/osoby.json", json.dumps(rows))
    for edition in Edition:
        shutil.copy(r.personal(edition) / "vychozi.json", r.personal(edition) / "os-0004.json")


def _more_about_an_account(r: ReleaseDir) -> None:
    put(r.path / "osobni/osoby.json", json.dumps([{"id": "os-0001", "name": JAN, "relation": None, "born": 1980}]))


def _other_file(r: ReleaseDir) -> None:
    put(r.path / "site-data.json", "{}")


def _symlink(r: ReleaseDir) -> None:
    os.symlink("/etc/hosts", r.edition(Edition.VSE) / "x.html")


def _old_personal_file(r: ReleaseDir) -> None:
    put(r.personal(Edition.VSE) / "vychozi.json", '{"format": 1, "release": "20250101T000000Z"}')


def _list_of_other_files(r: ReleaseDir) -> None:
    put(r.path / "soubory-vse.txt", "/index.html\n")


@pytest.mark.parametrize(
    "spoil",
    [
        _no_file_of_a_person, _dead_with_an_account, _more_about_an_account, _other_file, _symlink,
        _old_personal_file, _list_of_other_files,
    ],
)  # fmt: skip
def test_folder_that_is_not_a_release_stops(spoil: Callable[[ReleaseDir], None], release: ReleaseDir,
                                            family: Family) -> None:  # fmt: skip
    spoil(release)
    assert "layout" in {p.rule for p in problems(release, family)}


def test_confidential_note_stops_the_release(release: ReleaseDir, tmp_path: Path) -> None:
    said = "Od podzimu se léčí v sanatoriu na kraji lesa."
    secret = sampled(Note, NoteId("po-0001"), text=said, restriction=Restriction.CONFIDENTIAL)
    put(release.path / "vse/novinky/index.html", page("Novinky", f"<p>{said}</p>"))
    list_files(release)
    assert family_of(tmp_path / "secret", secret).leaks(release) == {"secret_leaked"}
