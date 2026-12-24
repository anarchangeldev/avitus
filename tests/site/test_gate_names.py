"""Whose name it is, in the check of a finished release: people born more than a hundred years ago must not stop it only
because somebody living is called alike, and the living must not hide behind them. Everybody is invented."""

import gzip
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, NameValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import FactKind, LifeStatus, RecordKind, Sex
from rodokmen.model.ids import RecordId, SurnameId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import PersonaName, PersonName
from rodokmen.rules.living_names import NameWatch
from rodokmen.site.gate import Verdict, check_release
from rodokmen.site.model import Edition
from rodokmen.site.release import ReleaseDir
from tests.factories import fact, identification, parent_child, person, persona, record
from tests.project import open_store
from tests.site.project import site_project
from tests.site.test_gate import Family
from tests.site.tiny_release import fragment, list_files, page, put, tiny_release

LIVING, DEAD = LifeStatus.LIVING, LifeStatus.DECEASED
OLD = '<a href="/osoba/os-0901/">{}</a>'
_PROOF = (EvidenceRef(record=RecordId("ci-000004")),)


def someone(n: int, given: str, surname: str, life: LifeStatus, born: str | None = None, died: str | None = None,
            sex: Sex = Sex.M) -> Iterator[Entity]:  # fmt: skip
    id = f"os-{n:04d}"
    yield evolve(person(id, sex), life=life)
    name = NameValue(name=PersonName(given=given, surname=surname))
    yield fact(FactKind.NAME, f"tv-{n}001", id, value=name, evidence=_PROOF)
    for kind, when in ((FactKind.BIRTH, born), (FactKind.DEATH, died)):
        if when is not None:
            value = EventValue(date=parse_cs(when))
            yield fact(kind, f"tv-{n}00{2 if kind is FactKind.BIRTH else 3}", id, value=value, evidence=_PROOF)


def family_with(root: Path, *more: Entity) -> Family:
    root.mkdir(exist_ok=True)
    married = evolve(persona("vy-000990", "ci-000990"), names=(
        PersonaName(original="Olga Růžičková", given="Olga", surname="Růžičková", surname_id=SurnameId("pj-0007")),
    ))  # fmt: skip
    project = site_project(
        root,
        *someone(901, "Matyáš Jan", "Malin", DEAD, "1693", "1750"),
        *someone(902, "Jan", "Malini", LIVING, "1980"),
        *someone(903, "Karel", "Malini", DEAD, "1801", "1870"),
        *someone(904, "Karel", "Malini", LIVING, "1979"),
        *someone(905, "Vít Jan", "Malin", DEAD, "1950", "2001"),
        *someone(906, "Prokop Jan", "Malin", DEAD),
        *someone(907, "Ondřej Jan", "Malin", DEAD),  # the father of os-0901
        *someone(908, "Ambrož Jan", "Malini", LIVING, "1693"),  # a wrong year
        *someone(909, "Eva", "Malini", LIVING, "1990", sex=Sex.F),
        *someone(910, "Olga", "Malini", LIVING, "1991", sex=Sex.F),
        parent_child("vz-000907", "os-0907", "os-0901", preferred=True, evidence=_PROOF),
        record("ci-000990", "zd-0001", RecordKind.FAMILY_TREE_PERSON),
        married,
        identification("zt-000990", "vy-000990", "os-0910"),
        *more,
    )
    with open_store(project) as store:
        return Family(project, NameWatch.of(store, project.config))


@pytest.fixture(scope="module")
def malin(tmp_path_factory: pytest.TempPathFactory) -> Family:
    return family_with(tmp_path_factory.mktemp("malin"))


@pytest.fixture
def release(tmp_path: Path) -> ReleaseDir:
    made = tiny_release(tmp_path)
    for edition in Edition:
        for n in (901, 903, 905, 906):
            put(made.edition(edition) / f"osoba/os-0{n}/index.html", page("Nic", ""))
    return made


def verdict(family: Family, release: ReleaseDir, name: str, content: str | bytes,
            edition: Edition = Edition.PREHLED) -> Verdict:  # fmt: skip
    put(release.edition(edition) / name, content)
    list_files(release)
    return check_release(release, family.project, family.watch)


def rules(found: Verdict) -> set[str]:
    return {p.rule for p in found.problems} - {"secret_leaked"}  # the other lock, tried in test_leaks


def body(main: str) -> str:
    return page("Nic", main)


OF_THE_OLD = {
    "text": ("x.html", body("<p>Křest: Matyáš Jan Malin</p>")),
    "declined": ("x.html", body("<p>Rodiče Matyáše Jana Malina</p>")),
    "link": ("x.html", body(f"<p>{OLD.format('Matyáš Jan Malin* 1693')}</p>")),
    "title": ("osoba/os-0901/index.html", page("Matyáš Jan Malin", "")),
    "attribute": ("x.html", body('<svg aria-label="Matyáš Jan Malin, 1693"></svg>')),
    "json": ("_astro/x.json", '{"id": "os-0901", "name": "Matyáš Jan Malin", "years": "* 1693"}'),
    "search": ("pagefind/fragment/cs_2.pf_fragment", fragment("Rod. Matyáš Jan Malin* 1693. Dítě.")),
    "without_years_the_father": ("x.html", body("<p>Ondřej Jan Malin</p>")),
    "same_name_with_years": ("x.html", body("<p>Karel Malini 1801–1870</p>")),
    "same_name_in_a_link": ("x.html", body('<p><a href="/osoba/os-0903/">Karel Malini</a></p>')),
}


@pytest.mark.parametrize("name", OF_THE_OLD)
def test_an_ancestor_stops_nothing_but_is_counted(name: str, malin: Family, release: ReleaseDir) -> None:
    found = verdict(malin, release, *OF_THE_OLD[name])
    assert found.problems == ()
    [said] = [p for p in found.review if p.rule == "old_name" and p.entity == "prehled"]
    assert "Malin" in said.message and "×" in said.message


OF_THE_LIVING = {
    "alone": "Jan Malini",
    "next_to_the_ancestor": "Matyáš Jan Malin a Jan Malini",
    "next_to_the_link": f"{OLD.format('Matyáš Jan Malin')} a Jan Malini",
    "false_mark": OLD.format("Jan Malini"),
    "false_mark_with_years": OLD.format("Jan Malini * 1693"),
    "years_of_the_ancestor": "Jan Malini * 1693",
    "of_a_dead_man_not_old": "Vít Jan Malin",
    "of_a_dead_man_nobody_dated": "Prokop Jan Malin",
    "wrong_year_of_the_living": "Ambrož Jan Malini * 1693",
    "shared_surname": "Eva a Karel Malini 1801–1870",
    "shared_surname_with_a_link": f"Eva a {OLD.format('Matyáš Jan')} Malini",
    "a_part_of_the_name_of_an_ancestor": "Jan Malin",
    "a_name_only_a_record_has": "Olga Růžičková",
    "declined_name_only_a_record_has": "Dopis Olze Růžičkové",
}


@pytest.mark.parametrize("name", OF_THE_LIVING)
def test_the_living_do_not_hide_behind_an_ancestor(name: str, malin: Family, release: ReleaseDir) -> None:
    text = OF_THE_LIVING[name]
    assert rules(verdict(malin, release, "x.html", body(f"<p>{text}</p>"))) == {"living_name"}


def test_the_search_is_no_way_around(malin: Family, release: ReleaseDir) -> None:
    name = "pagefind/fragment/cs_2.pf_fragment"
    assert rules(verdict(malin, release, name, fragment("Matyáš Jan Malin* 1693. Jan Malini. Dítě."))) == {
        "living_name"
    }


@pytest.mark.parametrize(
    "main",
    [
        "<p>Matyáš Jan Malin * 1693, Jan Malini 1980</p>",
        f"<p>{OLD.format('Jan Malini')} * 1980</p>",
        "<p>Ambrož Jan Malini</p><p>5. 5. 1980</p>",
        "<p>Olga Růžičková</p><p>5. 5. 1980</p>",
        '<script type="application/json">{"name": "Olga Růžičková", "date": "5. 5. 1980"}</script>',
        '<script type="application/json">{"id": "os-0901", "name": "Jan Malini", "date": "5. 5. 1980"}</script>',
    ],
)
def test_detail_of_the_living_stops_the_full_edition(main: str, malin: Family, release: ReleaseDir) -> None:
    assert "living_detail" in rules(verdict(malin, release, "x.html", body(main), Edition.VSE))


def test_ancestor_with_dates_passes_in_the_full_edition(malin: Family, release: ReleaseDir) -> None:
    main = "<p>Matyáš Jan Malin, * 5. 5. 1693</p><p>Matyáš Jan Malin</p><p>5. 5. 1693</p>"
    assert verdict(malin, release, "x.html", body(main), Edition.VSE).problems == ()


OF_THE_NAMESAKE = {  # os-0903 died, os-0904 lives, and both are called Karel Malini
    "link": '<p>syn <a href="/osoba/os-0903/">Karla Maliniho</a></p>',
    "link_with_more_words": '<p><a href="/osoba/os-0903/">Mlynář Karel Malini</a> ze Lhotky</p>',
    "mark": '<h2 data-os="os-0903">Karel Malini</h2>',
    "mark_of_two": '<h2 data-os="os-0901 os-0903">Matyáš Jan Malin a Karel Malini</h2>',
    "mark_around_a_block": '<div data-os="os-0903"><p>Karel Malini</p></div>',
    "mark_in_a_drawing": '<svg><text data-os="os-0903"><textPath href="#a">Karel Malini</textPath></text></svg>',
    "attribute": '<select><option value="Karel Malini" data-os="os-0903"></option></select>',
    "given_name_and_another": '<p><a href="/osoba/os-0903/">Karel</a> → '
    '<a href="/osoba/os-0901/">Matyáš Jan Malin</a></p>',
}


@pytest.mark.parametrize("name", OF_THE_NAMESAKE)
def test_a_marked_namesake_passes(name: str, malin: Family, release: ReleaseDir) -> None:
    assert verdict(malin, release, "x.html", body(OF_THE_NAMESAKE[name])).problems == ()


NOT_OF_THE_NAMESAKE = {
    "nothing": "<p>Karel Malini</p>",
    "initial": "<p>K. Malini</p>",
    "initial_in_the_link_of_another": '<p><a href="/osoba/os-0901/">K. Malini</a></p>',
    "declined": "<p>Dopis Karla Maliniho</p>",
    "mark_of_somebody_else": '<h2 data-os="os-0901">Karel Malini</h2>',
    "mark_of_the_living": '<h2 data-os="os-0904">Karel Malini</h2>',
    "mark_of_nobody": '<h2 data-os="os-9999">Karel Malini</h2>',
    "said_twice_in_one_mark": '<h2 data-os="os-0903">Karel Malini a Karel Malini</h2>',
    "next_to_the_mark": '<p><b data-os="os-0903">Karel Malini</b> a Karel Malini</p>',
    "behind_the_mark": '<div data-os="os-0903"><p>Karel Malini</p></div><p>Karel Malini</p>',
    "another_attribute": '<p data-os="os-0901" title="Karel Malini">Nic</p>',
    "living_in_the_mark": '<h2 data-os="os-0903">Karel Malini a Jan Malini</h2>',
}


@pytest.mark.parametrize("name", NOT_OF_THE_NAMESAKE)
def test_a_namesake_without_a_proof_stops_the_overview(name: str, malin: Family, release: ReleaseDir) -> None:
    assert "living_name" in rules(verdict(malin, release, "x.html", body(NOT_OF_THE_NAMESAKE[name])))


def test_the_search_keeps_the_marks_of_the_page_also_at_its_edges(malin: Family, release: ReleaseDir) -> None:
    menu, name = "<nav>Úvod Lidé Mapa</nav>", '<span data-os="os-0903">Karel Malini</span>'
    put(release.edition(Edition.PREHLED) / "index.html", body(f"{menu}<h2>{name}</h2><p>Mlynář ze Lhotky</p>"))
    shown = "pagefind/fragment/cs_2.pf_fragment"
    assert verdict(malin, release, shown, fragment("Karel Malini. Mlynář ze Lhotky")).problems == ()
    assert rules(verdict(malin, release, shown, fragment("Karel Malini. Programátor"))) == {"living_name"}


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("pagefind/fragment/cs_2.pf_fragment", fragment("Karel Malini. Mlynář", "/neni/")),
        ("Karel_Malini/index.html", page("Nic", "")),
        ("_astro/x.json", '{"people": [{"id": "os-0901", "name": "Karel Malini"}]}'),
    ],
)
def test_a_namesake_outside_the_pages_stops_the_overview(
    name: str, content: str | bytes, malin: Family, release: ReleaseDir
) -> None:
    assert "living_name" in rules(verdict(malin, release, name, content))


def test_a_namesake_in_the_personal_files_of_the_overview_stops_it(malin: Family, release: ReleaseDir) -> None:
    put(release.personal(Edition.PREHLED) / "vychozi.json", '{"questions": ["Kdo byl Karel Malini?"]}')
    list_files(release)
    assert "living_name" in rules(check_release(release, malin.project, malin.watch))


def test_the_full_edition_lets_a_namesake_through_as_before(malin: Family, release: ReleaseDir) -> None:
    found = verdict(malin, release, "x.html", body("<p>Karel Malini, * 5. 5. 1801</p>"), Edition.VSE)
    assert found.problems == ()


def test_a_text_somebody_read_passes_only_as_it_was(malin: Family, release: ReleaseDir) -> None:
    text = "Otec Karla Maliniho; příjmení matky neznáme."
    for shown, passes in ((text, True), ("Otec Karla Maliniho; je programátor.", False)):
        put(release.edition(Edition.PREHLED) / "x.html", body(f"<p>{shown}</p>"))
        list_files(release)
        found = check_release(release, malin.project, malin.watch, namesakes=(text,))
        assert (found.problems == ()) is passes


def test_a_colour_is_no_initial(malin: Family, release: ReleaseDir) -> None:
    assert verdict(malin, release, "_astro/x.json", '{"label": "Malini", "color": "#E99AE0"}').problems == ()


def test_a_mark_of_the_page_holds_in_its_search(malin: Family, release: ReleaseDir) -> None:
    put(release.edition(Edition.PREHLED) / "index.html", body(
        '<h2>Předci Malinů</h2><p><a href="/osoba/os-0903/">Karel Malini</a> byl mlynář v Lhotce</p>'
    ))  # fmt: skip
    name = "pagefind/fragment/cs_2.pf_fragment"
    proved = verdict(malin, release, name, fragment("Předci Malinů. Karel Malini byl mlynář v Lhotce"))
    assert proved.problems == ()
    other = verdict(malin, release, name, fragment("Karel Malini je programátor"))
    assert rules(other) == {"living_name"}


def test_the_search_knows_the_owner_of_its_page_also_when_only_a_record_names_the_living(
    tmp_path: Path, release: ReleaseDir
) -> None:
    """os-0920 was born in 1806 and has a page; os-0910 lives and only a record calls her the same."""
    family = family_with(tmp_path / "project", *someone(920, "Olga", "Růžičková", DEAD, "3. 10. 1806", sex=Sex.F))
    card, search = "osoba/os-0920/index.html", "pagefind/fragment/cs_2.pf_fragment"

    def found(more: str = "", *, shown: str = "", title: str = "Olga Růžičková") -> set[str]:
        put(release.edition(Edition.PREHLED) / card, page("Olga Růžičková", f"<p>* 1806</p><p>doloženo</p>{more}"))
        content = {"content": f"Olga Růžičková. * 1806. doloženo.{shown}", "meta": {"title": title}}
        data = json.dumps({"url": "/osoba/os-0920/", **content}, ensure_ascii=False).encode()
        return rules(verdict(family, release, search, gzip.compress(b"pagefind_dcd" + data, mtime=0)))

    assert found() == set()
    living = " Vnučka Olga Růžičková je lékařka."
    assert found(shown=living) == {"living_name"}  # only in the search
    assert found(f"<p>{living}</p>", shown=living) == {"living_name"}
    assert found(shown=" Vnuk Jan Malini.") == {"living_name"}
    assert found("<p>Vnuk Jan Malini</p>", shown=" Vnuk Jan Malini.") == {"living_name"}
    assert found(title="Eva Malini") == {"living_name"}


def test_the_message_says_whose_name_it_might_be_and_why_not(malin: Family, release: ReleaseDir) -> None:
    young, *_ = verdict(malin, release, "x.html", body("<p>Vít Jan Malin</p>")).problems
    assert "os-0902" in young.message and "Vít Jan Malin (os-0905)" in young.message
    assert "není starší 100 let" in young.message and "{os-…}" in young.hint


def test_a_new_ancestor_with_a_similar_name_stops_nothing(tmp_path: Path, release: ReleaseDir) -> None:
    family = family_with(tmp_path / "project", *someone(920, "Bartoloměj Jan", "Malin", DEAD, "12. 2. 1702"))
    assert verdict(family, release, "x.html", body("<p>Bartoloměj Jan Malin</p>")).problems == ()
