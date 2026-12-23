import re
from pathlib import Path

import pytest

from rodokmen.model.dates_cs import parse_cs
from rodokmen.site.exceptions import text_sha256
from rodokmen.site.model import ANONYMOUS, Edition, SiteProblem
from rodokmen.site.texts import plain, to_html, to_inline
from tests.site.project import site_context

FULL, OVERVIEW = Edition.VSE, Edition.PREHLED
OLD, RECENT = parse_cs("1884"), parse_cs("1984")


def render(tmp_path: Path, edition: Edition, text: str, exceptions: str = "") -> tuple[str, list[SiteProblem]]:
    with site_context(tmp_path, edition, exceptions=exceptions) as ctx:
        return to_html(ctx, text, entity="po-0001", field="text"), ctx.problems


def rules(problems: list[SiteProblem]) -> list[str]:
    return [p.rule for p in problems]


def test_mark_of_a_living_person_loses_its_own_text_in_overview(tmp_path: Path) -> None:
    text = "Vzpomíná {os-0001|Honzík} ({os-0001:roky}), narozený {os-0001:narozeni}."
    out, problems = render(tmp_path, OVERVIEW, text)
    assert out == f"<p>Vzpomíná {ANONYMOUS}, narozený .</p>" and not problems
    out, problems = render(tmp_path, FULL, text)
    assert out == '<p>Vzpomíná <a href="/osoba/os-0001/">Jan Novák</a>, narozený .</p>' and not problems


def test_marks_of_the_dead(tmp_path: Path) -> None:
    text = "{os-0008|Mlynář} ({os-0008:roky}) † {os-0008:umrti}, {os-0008:rok_narozeni}{os-0008:hodnost}"
    out, problems = render(tmp_path, OVERVIEW, text)
    link = '<a href="/osoba/os-0008/">Mlynář</a>'
    assert out == f"<p>{link} (1885–1960) † 17. 1. 1960 Testov, 1885</p>" and not problems


def test_marks_of_other_things(tmp_path: Path) -> None:
    text = "{mi-0001}, {ci-000101}, {vz-000105|rodina}, {pj-0001}, {za-0002}, {za-0003|koncept}, {st-0001}"
    out, _ = render(tmp_path, FULL, text)
    assert out == (
        '<p>Testov, <a href="/zapis/ci-000101/">Sňatek v Testově</a>, <a href="/rodina/vz-000105/">rodina</a>, '
        '<a href="/rod/pj-0001/">Novák</a>, <a href="/pribehy/#za-0002">Vozka ve válce</a>, koncept, stopa</p>'
    )
    out, _ = render(tmp_path, OVERVIEW, "{ci-000101}, {zd-0001}, {vz-000101|rodina}")
    assert out == "<p>zápis, pramen, rodina</p>"


def test_html_in_data_is_escaped(tmp_path: Path) -> None:
    text = '<script>alert("x")</script> & [klik](javascript:alert(1)) {os-0008|<b>} [web](https://a.example/?a=1&b=2)'
    out, _ = render(tmp_path, FULL, text)
    assert out == (
        '<p>&lt;script&gt;alert("x")&lt;/script&gt; &amp; [klik](javascript:alert(1)) '
        '<a href="/osoba/os-0008/">&lt;b&gt;</a> <a href="https://a.example/?a=1&amp;b=2">web</a></p>'
    )


@pytest.mark.parametrize(
    ("text", "html"),
    [
        ("první\nřádek\n\n\ndruhý", "<p>první řádek</p><p>druhý</p>"),
        ("verš  \nverš", "<p>verš<br>verš</p>"),
        ("Byl:\n- jeden\n- dva\n  dál\n\nkonec", "<p>Byl:</p><ul><li>jeden</li><li>dva dál</li></ul><p>konec</p>"),
        ("**tučně *a* {os-0008:roky}**", "<p><strong>tučně <em>a</em> 1885–1960</strong></p>"),
        ("2 * 3 * 4 a **", "<p>2 * 3 * 4 a **</p>"),
        ("[o {os-0008}](https://a.example)", '<p><a href="https://a.example">o František Novák</a></p>'),
    ],
)  # fmt: skip
def test_formatting(tmp_path: Path, text: str, html: str) -> None:
    assert render(tmp_path, FULL, text) == (html, [])


def test_inline_text_has_no_paragraph(tmp_path: Path) -> None:
    with site_context(tmp_path, FULL) as ctx:
        assert to_inline(ctx, "Otec *syna*", entity="st-0001", field="title") == "Otec <em>syna</em>"
        assert to_inline(ctx, None, entity="st-0001", field="title") == ""


@pytest.mark.parametrize("text", ["Přijela Eva Nováková.", "O Evě Novákové", "{os-0008|děda Evy Novákové}"])
def test_unmarked_living_name_is_a_problem(tmp_path: Path, text: str) -> None:
    _, problems = render(tmp_path, OVERVIEW, text)
    assert [(p.rule, p.entity, p.field) for p in problems] == [("living_name", "po-0001", "text")]
    assert "os-0020" in problems[0].message
    assert render(tmp_path, FULL, text)[1] == []


@pytest.mark.parametrize("text", ["Babička Eva pekla.", "Dům po babičce Evě", "{os-0008|děda babičky Evy}"])
def test_relative_only_the_living_are_called_like_stops_the_overview(tmp_path: Path, text: str) -> None:
    exception = _exception("namesake", text)
    assert rules(render(tmp_path, OVERVIEW, text, exception)[1]) == ["given_name"]
    assert render(tmp_path, FULL, text)[1] == []


def test_name_a_dead_person_has_too_is_for_a_reader(tmp_path: Path) -> None:
    with site_context(tmp_path, OVERVIEW) as ctx:
        for text in ("děda Jan", "{os-0004|děda Jan}", "Evička Hrubá"):
            to_html(ctx, text, entity=text[:4], field="text")
        assert ctx.problems == []
        assert [(p.rule, p.entity) for p in ctx.review] == [("lone_name", "děda"), ("lone_name", "Evič")]


@pytest.mark.parametrize("edition", list(Edition))
def test_text_on_a_living_person_is_for_a_reader(tmp_path: Path, edition: Edition) -> None:
    with site_context(tmp_path, edition) as ctx:
        to_html(ctx, "{os-0020} je lékařka v Lhotce.", entity="po-0001", field="text")
        to_html(ctx, "{os-0008} byl mlynář.", entity="po-0003", field="text")
        assert [(p.rule, p.entity) for p in ctx.review] == [("living_text", "po-0001")]
        assert ctx.problems == [] and "os-0020" in ctx.review[0].message


def test_no_exception_for_a_name_only_a_living_person_has(tmp_path: Path) -> None:
    text = "Přijela Eva Nováková."
    assert rules(render(tmp_path, OVERVIEW, text, _exception("namesake", text))[1]) == ["living_name"]


def test_namesake_stops_until_it_is_explained(tmp_path: Path) -> None:
    text = "Truhlář Jan Novák zemřel 3. 11. 1995."
    (tmp_path / "a").mkdir()
    assert rules(render(tmp_path / "a", OVERVIEW, text)[1]) == ["namesake"]
    assert rules(render(tmp_path / "a", FULL, text)[1]) == ["detail"]
    for edition in Edition:  # one exception is enough for both
        assert render(tmp_path, edition, text, _exception("namesake", text))[1] == []


def test_details_of_a_living_person_stop_the_full_edition(tmp_path: Path) -> None:
    text = "{os-0020} se narodila 1983."
    assert rules(render(tmp_path, FULL, text)[1]) == ["detail"]
    assert rules(render(tmp_path, OVERVIEW, text)[1]) == ["detail"]


def _exception(rule: str, text: str) -> str:
    entries = {"entity": "po-0001", "field": "text", "rule": rule, "sha256": text_sha256(text), "reason": "děd"}
    return "[[exception]]\n" + "".join(f'{key} = "{value}"\n' for key, value in entries.items())


def test_old_record_text_is_not_searched(tmp_path: Path) -> None:
    with site_context(tmp_path, OVERVIEW) as ctx:
        text = "Eva Nováková, Kind"
        assert plain(ctx, text, entity="ci-000008", field="transcript.original", recorded=OLD) == text
        assert ctx.problems == []
        plain(ctx, text, entity="ci-000009", field="transcript.original", recorded=RECENT)
        assert rules(ctx.problems) == ["living_name"]


def test_bare_id_of_what_has_no_page_is_a_problem(tmp_path: Path) -> None:
    text = "viz os-0008, os-0001 a hl-0001"
    assert rules(render(tmp_path, OVERVIEW, text)[1]) == ["bare_id", "bare_id"]
    assert render(tmp_path, FULL, text)[1] == []


def test_path_on_the_disk_is_not_shown(tmp_path: Path) -> None:
    out, _ = render(tmp_path, FULL, "Výstupy (vyzkum/2026-hledani/README.md), /Users/jan/x.txt, muž/žena")
    assert out == "<p>Výstupy (archiv výzkumu), archiv výzkumu, muž/žena</p>"


def test_problem_is_told_once(tmp_path: Path) -> None:
    with site_context(tmp_path, OVERVIEW) as ctx:
        for _ in range(2):
            to_html(ctx, "Eva Nováková", entity="po-0001", field="text")
        assert len(ctx.problems) == 1


@pytest.mark.parametrize("edition", [Edition.PREHLED, Edition.VSE])
def test_mark_inside_an_address_makes_no_broken_html(tmp_path: Path, edition: Edition) -> None:
    for number, mark in enumerate(("{os-0008}", "{os-0020}", "{os-0012:roky}")):
        (tmp_path / str(number)).mkdir()
        html, _ = render(tmp_path / str(number), edition, f"[zdroj](https://example.org/{mark}/a)")
        assert 'href="https://' not in html and "[zdroj](" in html
        assert not re.search(r'="[^"]*<', html), html
