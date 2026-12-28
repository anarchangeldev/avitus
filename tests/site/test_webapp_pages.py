"""The pages of the built sample website; what the shell must keep is in test_webapp.py."""

import gzip
import json
import re
from pathlib import Path

import pytest

from tests.site.test_webapp import Page

pytestmark = pytest.mark.web


def html(dist: Path, address: str) -> str:
    return (dist / address.strip("/") / "index.html").read_text(encoding="utf-8")


def main(dist: Path, address: str) -> str:
    found = re.search(r"<main[^>]*>(.*)</main>", html(dist, address), re.DOTALL)
    assert found
    return found[1]


def sections(dist: Path, address: str) -> list[str]:
    return [re.sub(r"<[^>]+>", "", title).strip() for title in re.findall(r"<h2[^>]*>(.*?)</h2>", main(dist, address))]


def hrefs(dist: Path, address: str) -> list[str]:
    page = Page(dist / address.strip("/") / "index.html")
    return [tag.attributes.get("href", "") for tag in page.tags if tag.name == "a"]


def test_card_of_an_ancestor_has_its_parts_in_order(built_site: dict[str, Path]) -> None:
    found = sections(built_site["vse"], "/osoba/os-0008/")
    assert found == ["Život", "Rodina", "Život po letech", "Kdo u toho stál", "Předci", "Prameny", "Ve výzkumu"]


def test_claim_button_is_hidden_on_the_card_of_the_living_only(built_site: dict[str, Path]) -> None:
    vse, prehled = built_site["vse"], built_site["prehled"]
    living = main(vse, "/osoba/os-0020/")
    assert re.search(r"<[a-z]+[^>]*data-claim=\"os-0020\"[^>]*\shidden", living)
    assert "To jsem já" in living
    assert "To jsem já" not in main(vse, "/osoba/os-0008/")
    assert not [page for page in prehled.rglob("*.html") if "data-claim" in page.read_text(encoding="utf-8")]


def test_link_to_the_confidential_part_is_the_same_and_hidden_on_every_card_of_the_living(
    built_site: dict[str, Path],
) -> None:
    vse, prehled = built_site["vse"], built_site["prehled"]
    link = re.compile(r'<a[^>]*href="/duverne/osoba/(os-\d+)/"[^>]*data-confidential[^>]*\shidden[^>]*>Důvěrné</a>')
    living = [m[1] for p in (vse / "osoba").rglob("index.html") if (m := link.search(p.read_text(encoding="utf-8")))]
    claims = [p.parent.name for p in (vse / "osoba").rglob("index.html") if "data-claim=" in p.read_text("utf-8")]
    assert sorted(living) == sorted(claims) and "os-0020" in living
    assert not [p for p in prehled.rglob("*.html") if "/duverne/" in p.read_text(encoding="utf-8")]


def test_something_can_be_sent_from_every_card_of_the_living(built_site: dict[str, Path]) -> None:
    """Hidden until the service says that it can keep it confidential."""
    vse, prehled = built_site["vse"], built_site["prehled"]
    box = re.compile(r'<details[^>]*data-contribute="(os-\d+)"[^>]*\shidden')
    pages = [p.read_text(encoding="utf-8") for p in (vse / "osoba").rglob("index.html")]
    offered = sorted(m[1] for p in pages if (m := box.search(p)))
    living = sorted(m[1] for p in pages if (m := re.search(r'data-claim="(os-\d+)"', p)))
    assert offered == living
    assert offered and not [p for p in prehled.rglob("*.html") if "data-contribute" in p.read_text(encoding="utf-8")]


def test_card_of_the_living_has_no_facts_sources_or_year(built_site: dict[str, Path]) -> None:
    dist = built_site["vse"]
    found = sections(dist, "/osoba/os-0020/")
    assert not {"Život", "Prameny", "Ve výzkumu"} & set(found)
    card = main(dist, "/osoba/os-0020/")
    assert "U žijících uvádíme jen jméno a příbuzenství." in card
    header = card[: card.index("<h2")]
    assert not re.search(r"\b(19|20)\d\d\b", header)


def test_ancestor_twice_says_so(built_site: dict[str, Path]) -> None:
    assert "pedigree collapse" in main(built_site["vse"], "/osoba/os-0009/")
    assert "pedigree collapse" not in main(built_site["vse"], "/osoba/os-0008/")


def test_differing_value_is_shown(built_site: dict[str, Path]) -> None:
    card = main(built_site["vse"], "/osoba/os-0008/")
    assert "jiný údaj" in card
    assert "1884" in card


def test_uncertain_parent_is_explained(built_site: dict[str, Path]) -> None:
    assert "Otec není jistý" in main(built_site["vse"], "/osoba/os-0012/")


def test_documents_show_the_back_beside_the_front(built_site: dict[str, Path]) -> None:
    card = main(built_site["vse"], "/osoba/os-0004/")
    assert card.index("líc") < card.index("rub") and "/media/" in card


def test_overview_card_leads_to_no_record_or_medium(built_site: dict[str, Path]) -> None:
    dist = built_site["prehled"]
    for page in sorted((dist / "osoba").iterdir()):
        address = f"/osoba/{page.name}/"
        assert not [link for link in hrefs(dist, address) if link.startswith(("/zapis/", "/media/", "/vyzkum"))]
        assert "/media/" not in main(dist, address), address


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_every_person_family_and_line_has_a_page(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    assert (dist / "osoba/os-0008/index.html").is_file()
    assert (dist / "rodina/vz-000105/index.html").is_file()
    assert (dist / "rod/pj-0001/index.html").is_file()
    assert "Mlynářský rod od potoka." in main(dist, "/rod/pj-0001/")
    assert "/osoba/os-0009/" in hrefs(dist, "/rodina/vz-000105/")


def search_index(dist: Path) -> str:
    fragments = list((dist / "pagefind" / "fragment").glob("*.pf_fragment"))
    assert fragments
    return "".join(gzip.decompress(path.read_bytes()).decode("utf-8", "replace") for path in fragments)


def test_each_edition_has_its_own_search_without_the_living_in_the_overview(built_site: dict[str, Path]) -> None:
    living = ["Eva Nováková", "Tomáš Novák", "Petr Novák", "Klára Nováková", "Lenka Hrubá", "Ludmila Veselá"]
    vse, prehled = search_index(built_site["vse"]), search_index(built_site["prehled"])
    assert all(name in vse for name in living)
    assert "František Novák" in prehled
    assert not [name for name in living if name in prehled]


def test_stories_are_anchored_and_lead_to_people(built_site: dict[str, Path]) -> None:
    page = main(built_site["vse"], "/pribehy/")
    assert page.index('id="za-0001"') < page.index('id="za-0002"')
    assert "/osoba/os-0008/" in hrefs(built_site["vse"], "/pribehy/")


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_journey_goes_back_generation_by_generation_without_a_script(built_site: dict[str, Path], edition: str) -> None:
    journey = main(built_site[edition], "/cesta/")
    generations = [int(number) for number in re.findall(r'<li class="j-scene[^>]*id="g(\d+)"', journey)]
    assert len(generations) > 2 and generations[0] == 0 and generations == sorted(set(generations))
    assert 'href="#g0"' in journey and "undefined" not in journey and "null" not in journey


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_journey_data_are_a_hashed_file_that_knows_nothing_of_the_living(
    built_site: dict[str, Path], edition: str
) -> None:
    dist = built_site[edition]
    source = re.search(r'data-src="(/_astro/cesta-[0-9a-f]+\.json)"', main(dist, "/cesta/"))
    assert source
    data = json.loads((dist / source[1].strip("/")).read_text(encoding="utf-8"))
    site = json.loads((Path(__file__).parents[1] / f"data/site/{edition}.json").read_text(encoding="utf-8"))
    living = {person["id"] for person in site["persons"] if person["living"]}
    assert data["stops"] and not living & {stop["id"] for stop in data["stops"]}


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_little_maps_of_the_journey_show_only_villages_of_the_dead(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    journey = main(dist, "/cesta/")
    today, *scenes = re.split(r'<li class="j-scene', journey)[1:]
    assert "j-map" not in today and any('class="j-map"' in scene for scene in scenes)
    assert journey.count('id="j-land"') == 1
    [path] = dist.glob("_astro/cesta-*.json")
    stops = json.loads(path.read_text(encoding="utf-8"))["stops"]
    names = {place["name"] for stop in stops for place in stop["places"].values() if place}
    assert names and names <= {"Testov", "Lhotka", "Smyšlenec"}


def test_overview_journey_leads_to_no_record_or_medium(built_site: dict[str, Path]) -> None:
    dist = built_site["prehled"]
    texts = [main(dist, "/cesta/"), *(path.read_text(encoding="utf-8") for path in dist.glob("_astro/cesta-*.json"))]
    assert len(texts) == 2
    assert not [text for text in texts if re.search(r"/media/|/zapis/|/pomozte|\b(ci|so)-\d", text)]


def test_card_of_an_ancestor_leads_to_the_journey(built_site: dict[str, Path]) -> None:
    assert "/cesta/?k=os-0008" in hrefs(built_site["vse"], "/osoba/os-0008/")
    assert not [link for link in hrefs(built_site["vse"], "/osoba/os-0020/") if link.startswith("/cesta/?")]


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_map_reads_its_data_from_a_hashed_file(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    found = re.search(r'data-src="(/_astro/mapa-[0-9a-f]{12}\.json)"', html(dist, "/mapa/"))
    assert found
    data = json.loads((dist / found[1].lstrip("/")).read_text(encoding="utf-8"))
    assert [place["name"] for place in data["places"]] == ["Testov", "Lhotka", "Smyšlenec"]
    people = [x["person"] for event in data["events"] for x in (event, event["partner"]) if x is not None]
    assert len(people) > len(data["events"]) and not any(person["living"] for person in people)
    assert {event["sex"] for event in data["events"]} == {"M", "F"}


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_map_can_be_read_without_the_landscape(built_site: dict[str, Path], edition: str) -> None:
    """Every place is written out, and the plain map waits for whoever has no WebGL."""
    page = main(built_site[edition], "/mapa/")
    assert "data-landscape" in page and 'data-lazy="true"' in page
    places = page[page.index("Seznam míst") :]
    assert all(name in places for name in ("Testov", "Lhotka", "Smyšlenec"))
    assert "/osoba/os-0008/" in places and "žijící osoba" not in places


def test_landscape_comes_with_the_website_and_names_its_sources(built_site: dict[str, Path]) -> None:
    """Nobody else is asked for it; OpenStreetMap and Copernicus want to be named."""
    dist = built_site["prehled"]
    assert list((dist / "_astro").glob("base.*.json"))
    page = main(dist, "/mapa/")
    assert all(text in page for text in ("OpenStreetMap", "ODbL", "WorldDEM-30", "ESA WorldCover", "CC BY 4.0"))


def test_lead_and_question_link_to_each_other(built_site: dict[str, Path]) -> None:
    dist = built_site["vse"]
    assert "/pomozte/#ot-0001" in hrefs(dist, "/vyzkum/stopy/")
    assert "/vyzkum/stopy/#st-0001" in hrefs(dist, "/pomozte/")


def test_research_pages_and_records_are_in_the_full_edition_only(built_site: dict[str, Path]) -> None:
    vse, prehled = built_site["vse"], built_site["prehled"]
    for name in ("", "zapisy", "zdroje", "denik", "stopy", "rozpory", "uvahy", "zminky"):
        assert (vse / "vyzkum" / name / "index.html").is_file(), name
    assert "Ženich mlynář" in main(vse, "/zapis/ci-000101/")
    assert "/osoba/os-0009/" in hrefs(vse, "/zapis/ci-000101/")
    assert not (prehled / "zapis").exists()


def test_links_of_the_full_edition_lead_somewhere(built_site: dict[str, Path]) -> None:
    dist = built_site["vse"]
    later = ("/lide/", "/ucet/", "/sprava/", "/prihlaseni/", "/media/", "/duverne/")
    for page in sorted(dist.rglob("index.html")):
        for tag in Page(page).tags:
            link = tag.attributes.get("href", "") if tag.name == "a" else ""
            if not link.startswith("/") or link.startswith(later):
                continue
            address, _, anchor = link.partition("#")
            target = dist / address.partition("?")[0].strip("/") / "index.html"
            assert target.is_file(), (page, link)
            assert not anchor or f'id="{anchor}"' in target.read_text(encoding="utf-8"), (page, link)


def test_source_on_the_card_shows_its_register_and_picture(built_site: dict[str, Path]) -> None:
    """The record of a photo has a picture; the register of a birth is named with the folio."""
    card = main(built_site["vse"], "/osoba/os-0008/")
    sources = card[card.index(">Prameny<") : card.index(">Ve výzkumu<")]
    assert "Matrika narozených Testov" in sources
    records = json.loads((Path(__file__).parents[1] / "data/site/vse.json").read_text(encoding="utf-8"))["research"][
        "records"
    ]
    shown = {r["id"] for r in records if r["media"]}
    cards = "".join(main(built_site["vse"], f"/osoba/{p.name}/") for p in (built_site["vse"] / "osoba").iterdir())
    for part in cards.split('class="rec"')[1:]:
        found = re.search(r"/zapis/(ci-\d+)/", part)
        assert found
        assert ("/media/" in part.split("</article>")[0]) == (found[1] in shown), found[1]


def test_reasoning_on_the_card_can_be_read_there(built_site: dict[str, Path]) -> None:
    """The whole text: the check of the release knows an allowed exception only by it."""
    cards = main(built_site["vse"], "/osoba/os-0008/") + main(built_site["vse"], "/osoba/os-0012/")
    data = json.loads((Path(__file__).parents[1] / "data/site/vse.json").read_text(encoding="utf-8"))
    about = [r for r in data["research"]["reasonings"] if {p["id"] for p in r["persons"]} & {"os-0008", "os-0012"}]
    assert about and all(r["text"] in cards for r in about)


def test_line_leads_to_the_line_of_the_spouse(built_site: dict[str, Path]) -> None:
    assert "/rod/pj-0002/" in hrefs(built_site["prehled"], "/rod/pj-0001/")
    text = " ".join(re.sub(r"<[^>]+>", "", main(built_site["prehled"], "/rod/pj-0002/")).split())
    assert re.search(r"\. Její manžel František Novák.*začíná sousední rod Novák z Testova\.", text)


def test_mentions_are_grouped_under_their_surname(built_site: dict[str, Path]) -> None:
    page = main(built_site["vse"], "/vyzkum/zminky/")
    assert "bez příjmení" not in page
    assert re.search(r'<section id="pj-0008">\s*<h2>Malý', page)


def test_database_is_in_the_full_edition_only(built_site: dict[str, Path]) -> None:
    vse, prehled = built_site["vse"], built_site["prehled"]
    found = re.search(r'data-src="(/_astro/browse[^"]*\.json)"', html(vse, "/vyzkum/databaze/"))
    assert found
    data = json.loads((vse / found[1].lstrip("/")).read_text(encoding="utf-8"))
    assert data["records"] and data["mentions"] and data["sources"]
    assert not any(person["years"] or person["line"] for person in data["persons"] if person["living"])
    for page in ("vyzkum/databaze", "vyzkum/knihy", "vyzkum/pramen", "vyzkum/dohledat"):
        assert (vse / page).is_dir() and not (prehled / page).exists()
    assert not list(prehled.glob("_astro/browse*"))
    texts = [p.read_text(encoding="utf-8") for p in prehled.rglob("*") if p.suffix in (".html", ".js", ".json")]
    assert not [text for text in texts if "/vyzkum/databaze/" in text or "/vyzkum/pramen/" in text]


def test_record_says_who_is_in_it_and_why(built_site: dict[str, Path]) -> None:
    page = main(built_site["vse"], "/zapis/ci-000101/")
    assert "Kdo je v zápisu" in page and "shoda jména a místa" in page and 'id="osoba-1"' in page
    assert "/vyzkum/pramen/" in page


def test_what_is_to_be_found_leads_to_the_person_and_the_book(built_site: dict[str, Path]) -> None:
    page, found = main(built_site["vse"], "/vyzkum/dohledat/"), hrefs(built_site["vse"], "/vyzkum/dohledat/")
    assert "hledat 1850–1914 · Testov · zatím nevíme nic" in page
    assert {"/osoba/os-0016/", "/vyzkum/pramen/zd-0001/", "/zapis/ci-000008/"} <= {*found}
    assert "/vyzkum/dohledat/" in hrefs(built_site["vse"], "/vyzkum/")


def test_books_of_a_village_are_drawn(built_site: dict[str, Path]) -> None:
    page = main(built_site["vse"], "/vyzkum/knihy/")
    assert "1850–1914 přečteno" in page and "/vyzkum/pramen/zd-0001/" in hrefs(built_site["vse"], "/vyzkum/knihy/")


@pytest.mark.parametrize("edition", ["prehled", "vse"])
def test_card_leads_to_the_map_and_the_river_of_the_dead_only(built_site: dict[str, Path], edition: str) -> None:
    dist = built_site[edition]
    found = hrefs(dist, "/osoba/os-0008/")
    assert "/mapa/?k=os-0008" in found and "/lide/?zobrazeni=reka&id=os-0008" in found
    data = next(dist.glob("_astro/mapa-*.json"))
    lives = json.loads(data.read_text(encoding="utf-8"))["lives"]
    living = {
        p["id"] for p in json.loads(next(dist.glob("_astro/tree*.json")).read_text())["tree"]["persons"] if p["living"]
    }
    assert lives and living and not living & set(lives)


def test_river_of_the_overview_has_no_portraits(built_site: dict[str, Path]) -> None:
    """What the full edition has is tested in card.test.ts: nobody in the sample has a portrait."""
    [river] = built_site["prehled"].glob("_astro/river*.json")
    assert json.loads(river.read_text(encoding="utf-8"))["photos"] == {}


def test_sources_of_a_story_lead_to_the_record_and_out_only_in_the_full_edition(built_site: dict[str, Path]) -> None:
    pages = {edition: (dist / "pribehy" / "index.html").read_text("utf-8") for edition, dist in built_site.items()}
    parts = {edition: page.split('class="zdroje"') for edition, page in pages.items()}
    assert [len(found) for found in parts.values()] == [2, 2]  # the other story has none, so no heading either
    full, overview = (parts[edition][1].split("</section>")[0] for edition in ("vse", "prehled"))
    assert 'href="/zapis/ci-000008/"' in full and 'href="https://archiv.example.org/kniha/1"' in full
    assert "matrika: Testov 1885" in overview and "href" not in overview
