import io
from pathlib import Path

import pytest
from PIL import Image

from rodokmen.archives.base import Adapter, ArchiveContext, ImageRequest
from rodokmen.archives.portafontium import PortaFontiumAdapter
from rodokmen.errors import RodokmenError
from rodokmen.images.ops import Box
from rodokmen.model.dates import PartialDate
from rodokmen.model.enums import SourceKind
from rodokmen.net.http import Response
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher

FIXTURES = Path(__file__).parent / "fixtures" / "portafontium"
BASE = "https://www.portafontium.eu"
PARISH = f"{BASE}/contents/register/soap-pn/cirkev-rimskokatolicka/horni-vzorov"
PLACE = f"{BASE}/searching/register?search_api_views_fulltext_1="
BOOK = f"{BASE}/register/soap-pn/horni-vzorov-02"
LAND_BOOK = f"{BASE}/amtsbuch/soap-xx/am-vzorov/k05"
SCAN = f"{BASE}/fcgi-bin/iipsrv.fcgi?IIIF=/data/soap-pn/horni-vzorov-02_0020.jp2/full/full/0/default.jpg"
PORTAL: Adapter = PortaFontiumAdapter()


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def jpeg(size: tuple[int, int] = (80, 40)) -> bytes:
    file = io.BytesIO()
    Image.new("RGB", size, "red").save(file, "JPEG")
    return file.getvalue()


@pytest.fixture
def fake() -> FakeFetcher:
    return FakeFetcher()


@pytest.fixture
def ctx(tmp_path: Path, fake: FakeFetcher) -> ArchiveContext:
    return ArchiveContext(fetcher=fake, rules=load_rules(None), root=tmp_path)


def test_site_is_in_the_rules() -> None:
    assert PORTAL.name == "portafontium"
    assert any(site.suffix == PORTAL.site for site in load_rules(None).sites)


# --- search by parish ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("query", ["Horní Vzorov", "horni-vzorov", " /Horní  Vzorov/ ", PARISH, PARISH + "?page=1"])
def test_parish_lists_books_of_all_pages(ctx: ArchiveContext, fake: FakeFetcher, query: str) -> None:
    fake.on(PARISH, fixture("parish_page1.html"))
    fake.on(f"{PARISH}?page=1", fixture("parish_page2.html"))

    result = PORTAL.search(ctx, query, {"by": "parish"})
    first, second, last = result.hits

    assert fake.urls == [PARISH, f"{PARISH}?page=1"]
    assert (result.complete, result.notes) == (True, ())
    assert (first.id, first.title) == ("horni-vzorov-01", "Horní Vzorov 01")
    assert first.places == "Horní Vzorov, Dolní Vzorov"
    assert (first.years, first.kinds) == ("1652-1701", "* oo +")
    assert first.note == "Nejstarší kniha & přípisky"
    # an empty cell does not move the years among the villages
    assert (second.places, second.years, second.kinds, second.note) == (None, "1702-1783", "*i", None)
    # kinds with years of their own are not torn apart
    assert (last.years, last.kinds) == ("* 1901-1910, oo 1903-1911", None)


@pytest.mark.parametrize(
    ("reply", "said", "complete"),
    [
        # a 404 may also mean a moved address, so it never passes for a finished negative search
        (404, "Portál faru „Horní Vzorov“ nezná, nebo změnil adresu hledání (HTTP 404)", False),
        (fixture("parish_empty.html"), "Fara „Horní Vzorov“ nemá na portálu žádné knihy", True),
    ],
)
def test_unknown_parish_is_an_empty_result_with_advice(
    ctx: ArchiveContext, fake: FakeFetcher, reply: int | str, said: str, complete: bool
) -> None:
    fake.on(PARISH, reply)

    result = PORTAL.search(ctx, "Horní Vzorov", {"by": "parish"})

    assert (result.hits, result.complete) == ((), complete)
    [note] = result.notes
    assert note.startswith(said) and "by=place" in note


OFFICES = """<table  class="views-table cols-4">
 <thead><tr>
  <th  scope="col">
            Uložení          </th>
  <th  scope="col">Místo</th><th  scope="col">Datace</th><th  scope="col">Označení knihy</th>
 </tr></thead>
 <tbody>
  <tr ><td ><a href="http://www.statnisprava.cz/rstsp/adresar.nsf/i/1">Městský úřad Vzorov</a></td>
   <td >Horní Vzorov</td><td  class="nowrap">1875-1930 *, oo, +</td><td >10</td></tr>
  <tr ><td >Obecní úřad Lhotice</td><td >Malá Lhotice</td><td  class="nowrap">1876-1949 *</td><td ></td></tr>
 </tbody>
</table>
"""


@pytest.mark.parametrize(
    ("name", "found"),
    [("parish_page1.html", ["horni-vzorov-01", "horni-vzorov-02"]), ("parish_empty.html", [])],
)
def test_books_still_at_registry_offices_are_left_out(
    ctx: ArchiveContext, fake: FakeFetcher, name: str, found: list[str]
) -> None:
    page = fixture(name).replace("</h1>", f"</h1>{OFFICES}").replace("?page=1", "")
    fake.on(PARISH, page)

    result = PORTAL.search(ctx, "Horní Vzorov", {"by": "parish"})

    assert ([hit.id for hit in result.hits], result.complete) == (found, True)


# --- search by place -------------------------------------------------------------------------------------------------


def test_place_finds_historical_names_grouped_by_parish(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(f"{PLACE}Klein%20Lhotitz", fixture("place_page1.html"))
    fake.on(f"{PLACE}Klein%20Lhotitz&page=1", fixture("place_page2.html"))

    result = PORTAL.search(ctx, " Klein Lhotitz ", {})  # by=place is the default
    hits = result.hits

    assert len(fake.sent) == 2
    assert [hit.id for hit in hits] == [
        "horni-vzorov-01",
        "horni-vzorov-02",
        "zkusebni-ujezd-05",
        "soap-xx/okresni-urad-vzorov-3",
    ]
    assert hits[1].places == "Horní Vzorov, Malá Lhotice (Klein Lhotitz)"
    assert (hits[1].years, hits[1].kinds, hits[1].note) == ("1702-1783", "* oo + i", "S rejstříkem")
    assert hits[2].title == "Zkušební Újezd 05"
    assert hits[0].note == "Nejstarší kniha"
    assert result.complete
    [warning] = result.notes
    assert "vyřaď stejnojmenné obce jiných far" in warning


def test_unknown_place(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(f"{PLACE}Nikde", fixture("place_empty.html"))

    result = PORTAL.search(ctx, "Nikde", {"by": "place"})

    assert (result.hits, result.complete) == ((), True)
    [note] = result.notes
    assert "„Nikde“" in note and "německý název" in note


def test_query_is_escaped(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, fixture("place_page2.html"))

    PORTAL.search(ctx, "a&page=3#/ž", {})

    assert fake.urls == [f"{PLACE}a%26page%3D3%23%2F%C5%BE"]


def test_long_cells_are_shortened(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, fixture("parish_page2.html").replace("Kniha pro ves", "slovo " * 200))

    note = PORTAL.search(ctx, "x", {"by": "parish"}).hits[0].note

    assert note is not None and note.endswith(" …") and len(note) <= 302


@pytest.mark.parametrize("by", ["place", "parish"])
@pytest.mark.parametrize(
    "page",
    [
        "",
        "<html><body>nic</body></html>",
        "<html><body><h1>Údržba</h1></body></html>",
        fixture("place_empty.html").replace("</html>", ""),
        fixture("parish_empty.html").replace("</html>", ""),
        # no books, but a pager leads further
        fixture("place_empty.html").replace("<p>", '<a href="?x=1&amp;page=2">3</a><p>'),
        fixture("parish_empty.html").replace("<h1>", '<a href="?x=1&amp;page=2">3</a><h1>'),
        # books are there, only not in a table any more
        fixture("place_empty.html").replace("<p>", '<a href="/register/soap-pn/x-01">X 01</a><p>'),
        fixture("parish_empty.html").replace("<h1>", '<a href="/register/soap-pn/x-01">X 01</a><h1>'),
    ],
)
def test_strange_page_is_not_an_empty_result(ctx: ArchiveContext, fake: FakeFetcher, by: str, page: str) -> None:
    fake.on(lambda sent: True, page)

    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, "horni-vzorov", {"by": by})

    assert err.value.code == "unexpected_answer"
    assert "prázdný výsledek nejde odlišit od změněné stránky" in err.value.message


def test_missing_search_page_is_not_an_empty_result(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, 404)

    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, "Lhotice", {})

    assert err.value.code == "unexpected_answer"


LATER_FAILURES = [
    "<html>výpadek</html>",
    fixture("parish_page2.html").replace("</html>", ""),
    fixture("parish_page2.html").replace("/register/soap-pn/horni-vzorov-41", "/kniha/41"),
    404,
    500,
    RodokmenError("network", "timeout"),
]


@pytest.mark.parametrize("second", LATER_FAILURES)
def test_failure_on_a_later_page_keeps_the_books_found(
    ctx: ArchiveContext, fake: FakeFetcher, second: str | int | RodokmenError
) -> None:
    fake.on(PARISH, fixture("parish_page1.html"))
    fake.on(f"{PARISH}?page=1", second)

    result = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"})

    assert [hit.id for hit in result.hits] == ["horni-vzorov-01", "horni-vzorov-02"]
    assert not result.complete
    [note] = result.notes
    assert "Seznam není úplný: chybí stránka 2 a další" in note


def test_partial_list_by_place_keeps_both_notes(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(f"{PLACE}x", fixture("place_page1.html"))
    fake.on(f"{PLACE}x&page=1", 500)

    result = PORTAL.search(ctx, "x", {})

    assert (len(result.hits), result.complete, len(result.notes)) == (2, False, 2)


def test_bad_certificate_on_a_later_page_is_raised(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(PARISH, fixture("parish_page1.html"))
    fake.on(f"{PARISH}?page=1", RodokmenError("certificate", "neprošel"))

    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, "horni-vzorov", {"by": "parish"})

    assert err.value.code == "certificate"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("</html>", ""),  # cut
        ("</tr>\n<tr", "\n<tr"),  # a row that is not closed would swallow the next one
        ("/register/soap-pn/horni-vzorov-02", "/kniha/02"),  # a book the adapter cannot read
    ],
)
def test_unreadable_first_page_is_an_error(ctx: ArchiveContext, fake: FakeFetcher, old: str, new: str) -> None:
    page = fixture("parish_page1.html")
    assert old in page
    fake.on(PARISH, page.replace(old, new))

    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, "horni-vzorov", {"by": "parish"})

    assert err.value.code == "unexpected_answer"
    assert fake.urls == [PARISH]


PAGER = '<a href="/contents/register/soap-pn/cirkev-rimskokatolicka/horni-vzorov?page={0}">{0}</a>'


def listing(books: list[int], linked: list[int]) -> str:
    row = '<tr><td><a href="/register/soap-pn/x-{0}">X {0}</a></td><td>Ves</td><td>1800 *</td></tr>'
    rows = "".join(row.format(number) for number in books)
    return f"<html><table>{rows}</table>{''.join(PAGER.format(number) for number in linked)}</html>"


@pytest.mark.parametrize(
    ("pages", "missing"),
    [
        ([[2]], 2),  # the first page leads further, but not to the next one
        ([[1, 3], []], 3),  # announced on the first page, the second has no pager
        ([[1, 3], [0]], 3),  # the second page leads only back
        ([[1, 2, 3], [2], [1]], 4),
    ],
)
def test_page_announced_anywhere_must_be_reached(
    ctx: ArchiveContext, fake: FakeFetcher, pages: list[list[int]], missing: int
) -> None:
    for number, linked in enumerate(pages):
        fake.on(f"{PARISH}?page={number}" if number else PARISH, listing([number], linked))

    result = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"})

    assert [hit.id for hit in result.hits] == [f"x-{number}" for number in range(len(pages))]
    assert not result.complete
    assert f"chybí stránka {missing} a další" in result.notes[0]


def test_last_page_linking_back_ends_the_list(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(PARISH, listing([0], [1, 2]))
    fake.on(f"{PARISH}?page=1", listing([1], [0, 2]))
    fake.on(f"{PARISH}?page=2", listing([2], [0, 1]))

    result = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"})

    assert (len(result.hits), result.complete, result.notes) == (3, True, ())


def test_repeated_page_is_not_a_further_one(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    """The portal ignores page= and sends the first page again."""
    fake.on(lambda sent: True, listing([1, 2], [1, 2]))

    result = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"})

    assert [hit.id for hit in result.hits] == ["x-1", "x-2"]
    assert not result.complete
    assert "opakuje" in result.notes[0]
    assert len(fake.sent) == 2


def test_tags_in_upper_case(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    page = listing([1, 2], [])
    for tag in ("tr", "td", "a href"):
        page = page.replace(f"<{tag}", f"<{tag.upper()}").replace(f"</{tag}", f"</{tag.upper()}")
    fake.on(PARISH, page)

    hits = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"}).hits

    assert [(hit.title, hit.years) for hit in hits] == [("X 1", "1800"), ("X 2", "1800")]


def test_very_long_years_cell_stays_whole(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    cell = "1784" + " ; 1785" * 60 + " *"
    fake.on(PARISH, fixture("parish_page2.html").replace("* 1901-1910, oo 1903-1911", cell))

    [hit] = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"}).hits

    assert (hit.years, hit.kinds) == (cell, None)


@pytest.mark.parametrize("href", ["horni-vzorov?order=title&amp;page=1", "horni-vzorov?a=b&page=1&amp;sort=asc"])
def test_parish_pager_with_other_parameters(ctx: ArchiveContext, fake: FakeFetcher, href: str) -> None:
    fake.on(PARISH, fixture("parish_page1.html").replace("horni-vzorov?page=1", href))
    fake.on(f"{PARISH}?page=1", fixture("parish_page2.html"))

    assert len(PORTAL.search(ctx, "horni-vzorov", {"by": "parish"}).hits) == 3


@pytest.mark.parametrize(("count", "complete"), [(39, True), (40, False)])
def test_full_page_without_pager_may_be_cut(ctx: ArchiveContext, fake: FakeFetcher, count: int, complete: bool) -> None:
    row = '<tr><td><a href="/register/soap-pn/x-{0}">X {0}</a></td><td>Ves</td><td>1800 *</td></tr>'
    rows = "".join(row.format(number) for number in range(count))
    fake.on(PARISH, f"<html><table>{rows}</table></html>")

    result = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"})

    assert (len(result.hits), result.complete) == (count, complete)
    assert bool(result.notes) is not complete


def test_empty_archive_cell_does_not_shift_the_rest(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, fixture("place_page2.html").replace("<td>SOA v Plzni</td>", "<td></td>"))

    hit = PORTAL.search(ctx, "x", {}).hits[0]

    assert (hit.title, hit.places, hit.years) == ("Horní Vzorov 01", "Horní Vzorov, Malá Lhotice", "1652-1701")


@pytest.mark.parametrize(
    ("cell", "years", "kinds"),
    [
        ("1784-1820 * N, oo O, + Z", "1784-1820", "* N, oo O, + Z"),
        ("1784-1820 (* oo +)", "1784-1820", "* oo +"),
        ("1784-1820 *oo+", "1784-1820", "*oo+"),
        ("*oo+ 1784-1820", "1784-1820", "*oo+"),
        ("* oo + i; 1784, 1790-1820", "1784, 1790-1820", "* oo + i"),
        ("1784-1820", "1784-1820", None),
        ("* N 1784-1820, + Z 1790-1811", "* N 1784-1820, + Z 1790-1811", None),
    ],
)
def test_ways_to_write_kinds(ctx: ArchiveContext, fake: FakeFetcher, cell: str, years: str, kinds: str | None) -> None:
    fake.on(PARISH, fixture("parish_page2.html").replace("* 1901-1910, oo 1903-1911", cell))

    [hit] = PORTAL.search(ctx, "horni-vzorov", {"by": "parish"}).hits

    assert (hit.years, hit.kinds, hit.places) == (years, kinds, "Dolní Vzorov")


def test_too_many_results_cost_one_request(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, fixture("place_page1.html").replace("page=1", "page=77"))

    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, "Ves", {})

    assert err.value.code == "too_many_results"
    assert len(fake.sent) == 1


@pytest.mark.parametrize(
    ("query", "options"),
    [
        ("Ves", {"by": "surname"}),
        ("Ves", {"fond": "x"}),
        ("  ", {}),
        ("../x!y", {"by": "parish"}),
        ("..", {"by": "parish"}),
        ("", {"by": "parish"}),
    ],
)
def test_wrong_search_sends_nothing(
    ctx: ArchiveContext, fake: FakeFetcher, query: str, options: dict[str, str]
) -> None:
    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, query, options)

    assert err.value.code == "usage"
    assert fake.sent == []


# --- volume ----------------------------------------------------------------------------------------------------------


def test_volume_is_described_and_downloaded_once(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(BOOK, fixture("book.html"))

    book = PORTAL.volume(ctx, "horni-vzorov-02")

    assert PORTAL.volume(ctx, BOOK + "?x=1#y") == book
    assert fake.urls == [BOOK]
    assert (book.id, book.url, book.title) == ("horni-vzorov-02", BOOK, "Horní Vzorov 02, N, O, Z")
    assert (book.shelfmark, book.kinds, book.years) == ("Horní Vzorov 02", "N, O, Z", "1702-1783")
    assert (book.places, book.frames) == ("Horní Vzorov Malá Lhotice", 3)
    assert book.note == "Text desky: Matricula & Index; Obsah: Malá Lhotice = fol. 121–200"
    assert (book.source_kind, book.archive) == (SourceKind.PARISH_REGISTER, "SOA Plzeň")
    assert book.covers is not None and book.covers.start is not None and book.covers.end is not None
    assert (book.covers.start.start, book.covers.end.start) == (PartialDate(year=1702), PartialDate(year=1783))


def test_register_without_datace_takes_the_years_of_its_parts(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    field = '<div class="field-label">{}:&nbsp;</div><div class="field-items"><div>{}</div></div></div>'
    values = {
        "Archiv": "Plzeň (státní archiv)",
        "Narození od": "1826",
        "Narození do": "1856",
        "Oddaní od": "1827",
        "Oddaní do": "1881",
    }
    fields = "".join(field.format(label, value) for label, value in values.items())
    fake.on(BOOK, fixture("book.html").replace("Datace:", "Jiné:").replace("<h1>", f"{fields}<h1>"))

    book = PORTAL.volume(ctx, "horni-vzorov-02")

    assert (book.years, book.archive) == ("1826-1881", "SOA Plzeň")
    assert book.covers is not None and book.covers.start is not None and book.covers.end is not None
    assert (book.covers.start.start, book.covers.end.start) == (PartialDate(year=1826), PartialDate(year=1881))


@pytest.mark.parametrize(
    ("kinds", "kind"),
    [
        ("N", SourceKind.PARISH_REGISTER),
        ("* oo +", SourceKind.PARISH_REGISTER),
        ("*oo+", SourceKind.PARISH_REGISTER),
        ("* N, oo O, + Z", SourceKind.PARISH_REGISTER),
        ("N, O, Z, i", SourceKind.PARISH_REGISTER),  # an index at the end of the register itself
        ("matrika narozených", SourceKind.PARISH_REGISTER),
        ("*i", SourceKind.INDEX),
        ("*i, ooi, +i", SourceKind.INDEX),
        ("iN, iO", SourceKind.INDEX),
        ("i", SourceKind.INDEX),
        ("Index", SourceKind.INDEX),
        ("rejstřík zemřelých", SourceKind.INDEX),
        ("index narozených a oddaných", SourceKind.INDEX),
        ("N, O, Z (druhopis)", SourceKind.PARISH_REGISTER_DUPLICATE),
        ("druhopis matriky", SourceKind.PARISH_REGISTER_DUPLICATE),
    ],
)
def test_kind_of_a_register(ctx: ArchiveContext, fake: FakeFetcher, kinds: str, kind: SourceKind) -> None:
    fake.on(BOOK, fixture("book.html").replace("N, O, Z", kinds))

    book = PORTAL.volume(ctx, "horni-vzorov-02")

    assert (book.kinds, book.source_kind) == (kinds, kind)
    assert "ověř" not in (book.note or "")


@pytest.mark.parametrize(
    "kinds", ["snoubenci", "N, X", "*oo+i", "i N, O", "Index, N, O", "index a matrika narozených", ""]
)
def test_unknown_kind_of_a_register_has_to_be_checked(ctx: ArchiveContext, fake: FakeFetcher, kinds: str) -> None:
    fake.on(BOOK, fixture("book.html").replace("N, O, Z", kinds))

    book = PORTAL.volume(ctx, "horni-vzorov-02")

    assert book.source_kind is SourceKind.PARISH_REGISTER
    assert book.note is not None and "druh knihy" in book.note and "ověř" in book.note
    assert "Obsah: Malá Lhotice = fol. 121–200" in book.note


def test_duplicate_mentioned_elsewhere_has_to_be_checked(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(BOOK, fixture("book.html").replace("Matricula &amp; Index", "Druhopis 1784"))

    book = PORTAL.volume(ctx, "horni-vzorov-02")

    assert book.source_kind is SourceKind.PARISH_REGISTER
    assert book.note is not None and "ověř" in book.note


@pytest.mark.parametrize("id", ["soap-xx/am-vzorov/k05", LAND_BOOK, "amtsbuch/soap-xx/am-vzorov/k05/"])
def test_land_book(ctx: ArchiveContext, fake: FakeFetcher, id: str) -> None:
    fake.on(LAND_BOOK, fixture("land_book.html"))

    book = PORTAL.volume(ctx, id)

    assert (book.id, book.url, book.title) == ("soap-xx/am-vzorov/k05", LAND_BOOK, "K 5, pozemková kniha")
    assert (book.source_kind, book.archive) == (SourceKind.LAND_RECORD, "SOkA Vzorov")
    assert book.note == "Archiv: SOkA Vzorov; Název fondu: Archiv městečka Vzorov"
    assert (book.years, book.covers) == ("asi 1650–1720", None)  # an uncertain date is only quoted


def test_other_books_of_offices_are_documents(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(LAND_BOOK, fixture("land_book.html").replace("pozemková kniha", "radní protokol"))

    assert PORTAL.volume(ctx, LAND_BOOK).source_kind is SourceKind.DOCUMENT


def test_register_of_another_archive(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    """The id that a search by place gives leads to the archive the book is in."""
    url = f"{BASE}/register/soap-xx/okresni-urad-vzorov-3"
    fake.on(url, fixture("book.html"))

    book = PORTAL.volume(ctx, "soap-xx/okresni-urad-vzorov-3")
    assert (book.url, book.archive) == (url, None)  # the page does not name it, and it is not the usual one


def test_book_without_scans_is_not_stored(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(BOOK, fixture("book.html").replace("data-iip-path", "data-x"), fixture("book.html"))

    assert [PORTAL.volume(ctx, "horni-vzorov-02").frames for _ in range(3)] == [0, 3, 3]
    assert len(fake.sent) == 2


def test_cut_page_is_an_error(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    """It would give a wrong number of scans."""
    page = fixture("book.html")
    fake.on(BOOK, page[: page.index('<a class="t" href="/iipimage/1003')], page)

    with pytest.raises(RodokmenError) as err:
        PORTAL.volume(ctx, "horni-vzorov-02")

    assert err.value.code == "unexpected_answer"
    assert PORTAL.volume(ctx, "horni-vzorov-02").frames == 3


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        ("<html>údržba</html>", "unexpected_answer"),
        (404, "unexpected_answer"),
        (400, "archive_error"),
        (503, "archive_error"),
    ],
)
def test_error_page_is_reported_and_not_stored(
    ctx: ArchiveContext, fake: FakeFetcher, reply: str | int, code: str
) -> None:
    fake.on(BOOK, reply, fixture("book.html"))

    with pytest.raises(RodokmenError) as err:
        PORTAL.volume(ctx, "horni-vzorov-02")

    assert err.value.code == code
    assert BOOK in err.value.message
    assert PORTAL.volume(ctx, "horni-vzorov-02").frames == 3


def test_outage_names_the_portal(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(BOOK, RodokmenError("network", "timeout", "Zkus to za hodinu."))

    with pytest.raises(RodokmenError) as err:
        PORTAL.volume(ctx, "horni-vzorov-02")

    assert (err.value.code, err.value.hint) == ("network", "Zkus to za hodinu.")
    assert err.value.message == f"Porta fontium neodpovídá (timeout): {BOOK}"


def test_bad_certificate_passes_unchanged(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    error = RodokmenError("certificate", "neprošel ověřením")
    fake.on(BOOK, error)

    with pytest.raises(RodokmenError) as err:
        PORTAL.volume(ctx, "horni-vzorov-02")

    assert err.value is error


@pytest.mark.parametrize(
    "id",
    [
        *("", "/", "..", "a/..", "a/../b", "a/%2e%2e/b", "a%2Fb", "a//b", "a/b/c/d", "a\\b", "a\nb"),
        *("https://example.org/x", f"{BASE}/iipimage/1/x_0001", f"{BASE}/amtsbuch/a/b", f"{BASE}/register/a"),
    ],
)
def test_wrong_volume_sends_nothing(ctx: ArchiveContext, fake: FakeFetcher, id: str) -> None:
    with pytest.raises(RodokmenError) as err:
        PORTAL.volume(ctx, id)

    assert err.value.code == "usage"
    assert fake.sent == []


def test_volume_never_leaves_the_portal(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(lambda sent: True, fixture("book.html"))

    PORTAL.volume(ctx, "https://example.org/register/soap-pn/x@example.org:80")
    PORTAL.volume(ctx, "ž&a")

    assert fake.urls == [f"{BASE}/register/soap-pn/x%40example.org%3A80", f"{BASE}/register/soap-pn/%C5%BE%26a"]


# --- image -----------------------------------------------------------------------------------------------------------


def test_image_is_one_request_in_full_resolution(ctx: ArchiveContext, fake: FakeFetcher, tmp_path: Path) -> None:
    fake.on(BOOK, fixture("book.html"))
    fake.on(SCAN, jpeg())

    result = PORTAL.image(ctx, ImageRequest(volume=BOOK, frame=2))

    assert fake.urls == [BOOK, SCAN]
    assert [sent.image for sent in fake.sent] == [None, True]
    assert (result.width, result.height) == (80, 40)
    assert result.link == f"{BASE}/iipimage/1002/horni-vzorov-02_0020"
    assert result.path == tmp_path / "pracovni" / "archiv" / "portafontium-horni-vzorov-02-2.jpg"


def test_crop_asks_for_the_same_address(ctx: ArchiveContext, fake: FakeFetcher, tmp_path: Path) -> None:
    """The whole scan is what the shared cache holds: further crops of it cost no request."""
    cached = tmp_path / "scan.jpg"
    cached.write_bytes(jpeg())
    fake.on(BOOK, fixture("book.html"))
    fake.on(SCAN, Response(status=200, url=SCAN, from_cache=True, cache_path=cached))
    box = Box(x0=0, y0=0, x1=0.5, y1=0.5)

    result = PORTAL.image(ctx, ImageRequest(volume="horni-vzorov-02", frame=2, level=0, box=box))

    assert fake.urls == [BOOK, SCAN]
    assert result.from_cache and result.cache_path == cached
    with Image.open(result.path) as image:
        assert image.size == (40, 20)


def test_scan_path_is_escaped(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(BOOK, fixture("book.html"))
    fake.on(SCAN.replace("soap-pn", "soap%20pn").replace("_0020", "_0030"), jpeg())

    PORTAL.image(ctx, ImageRequest(volume="horni-vzorov-02", frame=3))


@pytest.mark.parametrize("frame", [0, 4])
def test_frame_out_of_range(ctx: ArchiveContext, fake: FakeFetcher, frame: int) -> None:
    fake.on(BOOK, fixture("book.html"))

    with pytest.raises(RodokmenError) as err:
        PORTAL.image(ctx, ImageRequest(volume="horni-vzorov-02", frame=frame))

    assert err.value.message == f"horni-vzorov-02: snímek {frame} neexistuje (kniha má 3 snímků)"
    assert fake.urls == [BOOK]


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (b"<html>", "unexpected_answer"),
        (jpeg()[:-20], "image_incomplete"),
        (404, "unexpected_answer"),
        (500, "archive_error"),
        (RodokmenError("network", "timeout"), "network"),
    ],
)
def test_bad_image_answer(
    ctx: ArchiveContext, fake: FakeFetcher, reply: bytes | int | RodokmenError, code: str
) -> None:
    fake.on(BOOK, fixture("book.html"))
    fake.on(SCAN, reply)

    with pytest.raises(RodokmenError) as err:
        PORTAL.image(ctx, ImageRequest(volume="horni-vzorov-02", frame=2))

    assert err.value.code == code


# --- link ------------------------------------------------------------------------------------------------------------


def test_link_comes_from_the_stored_page(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(BOOK, fixture("book.html"))
    PORTAL.volume(ctx, "horni-vzorov-02")
    fake.sent.clear()

    # frame 1 is not the first link of the page: that one belongs to no scan
    assert PORTAL.link(ctx, "horni-vzorov-02", 1) == f"{BASE}/iipimage/1001/horni-vzorov-02_0010"
    assert fake.sent == []


def test_link_without_stored_page_advises_and_sends_nothing(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    with pytest.raises(RodokmenError) as err:
        PORTAL.link(ctx, "horni-vzorov-02", 1)

    assert err.value.code == "description_missing"
    assert err.value.hint is not None and "rodokmen archive volume portafontium horni-vzorov-02" in err.value.hint
    assert fake.sent == []


@pytest.mark.parametrize(
    ("old", "new"), [("1002/horni-vzorov-02_0020", "1002/horni-vzorov-02_0021"), ('href="/iipimage/1002', 'href="/x')]
)
def test_link_of_another_file_is_refused(ctx: ArchiveContext, fake: FakeFetcher, old: str, new: str) -> None:
    fake.on(BOOK, fixture("book.html").replace(old, new))
    PORTAL.volume(ctx, "horni-vzorov-02")

    with pytest.raises(RodokmenError) as err:
        PORTAL.link(ctx, "horni-vzorov-02", 2)

    assert err.value.code == "link_mismatch"
    assert "k snímku 2 (horni-vzorov-02_0020) se nepodařilo najít jeho odkaz" in err.value.message


def test_scan_with_a_version_in_its_name_keeps_its_link(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    """„…_0020!1919.jp2“: the link has no such ending, yet it is the link of the scan."""
    fake.on(BOOK, fixture("book.html").replace("_0020.jp2", "_0020!1919.jp2"))
    PORTAL.volume(ctx, "horni-vzorov-02")

    assert PORTAL.link(ctx, "horni-vzorov-02", 2) == f"{BASE}/iipimage/1002/horni-vzorov-02_0020"


def test_version_in_the_name_hides_no_wrong_link(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    page = fixture("book.html").replace("_0020.jp2", "_0020!1919.jp2")
    fake.on(BOOK, page.replace("1002/horni-vzorov-02_0020", "1002/horni-vzorov-02_0021"))
    PORTAL.volume(ctx, "horni-vzorov-02")

    with pytest.raises(RodokmenError) as err:
        PORTAL.link(ctx, "horni-vzorov-02", 2)

    assert err.value.code == "link_mismatch"


# --- other churches, registers of offices ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("category", "query", "path"),
    [
        ("ceskoslovenska", "Horní Vzorov", "cirkev-ceskoslovenska/horni-vzorov-ceskoslovenska"),
        ("ceskoslovenska", "horni-vzorov-ceskoslovenska", "cirkev-ceskoslovenska/horni-vzorov-ceskoslovenska"),
        ("okresni-urad", "Vzorov", "okresni-urad/vzorov-okresni-urad"),
        ("evangelicka", "Vzorov", "cirkev-evangelicka/vzorov"),
    ],
)
def test_books_of_another_category(
    ctx: ArchiveContext, fake: FakeFetcher, category: str, query: str, path: str
) -> None:
    fake.on(f"{BASE}/contents/register/soap-pn/{path}", fixture("parish_page2.html"))

    result = PORTAL.search(ctx, query, {"by": "parish", "category": category})

    assert [hit.id for hit in result.hits] == ["horni-vzorov-41"]


@pytest.mark.parametrize(
    "options",
    [
        {"by": "parish", "category": "neznama"},
        {"by": "place", "category": "okresni-urad"},
        {"by": "chronicle"},
        {"by": "chronicle", "archive": "../x"},
        {"by": "census", "district": "soap-pn/1921"},
        {"by": "place", "district": "soap-pn/1921/okres-vzorov"},
    ],
)
def test_wrong_options_send_nothing(ctx: ArchiveContext, fake: FakeFetcher, options: dict[str, str]) -> None:
    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, "Vzorov", options)

    assert err.value.code == "usage"
    assert fake.sent == []


# --- chronicles ------------------------------------------------------------------------------------------------------

CHRONICLES = f"{BASE}/contents/chronicle/soap-ro/horni-vzorov"
CHRONICLE = "chronicle/soap-ro/00099-obec-vzorov-1916"


def test_chronicles_of_a_village(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(CHRONICLES, fixture("chronicles.html"))

    result = PORTAL.search(ctx, "Horní Vzorov", {"by": "chronicle", "archive": "soap-ro"})

    school, village = result.hits
    assert (school.id, school.title) == ("chronicle/soap-ro/00386-skola-vzorov-1825-1869", "Kniha cti obecné školy")
    assert (school.places, school.years, school.kinds) == ("Horní Vzorov", "1825–1869", None)
    assert (village.id, village.note) == (CHRONICLE, "Zápisy z války")
    assert result.complete


def test_village_without_chronicles(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(CHRONICLES, 404)

    result = PORTAL.search(ctx, "Horní Vzorov", {"by": "chronicle", "archive": "soap-ro"})

    assert (result.hits, result.complete) == ((), False)


@pytest.mark.parametrize("id", [CHRONICLE, f"{BASE}/{CHRONICLE}"])
def test_chronicle_is_a_volume(ctx: ArchiveContext, fake: FakeFetcher, id: str) -> None:
    fake.on(f"{BASE}/{CHRONICLE}", fixture("chronicle.html"))

    book = PORTAL.volume(ctx, id)

    assert (book.id, book.url) == (CHRONICLE, f"{BASE}/{CHRONICLE}")
    assert (book.title, book.years, book.frames) == ("Kronika obce Vzorov", "1916", 1)
    assert (book.source_kind, book.archive) == (SourceKind.DOCUMENT, "Rokycany (státní archiv)")
    assert PORTAL.link(ctx, id, 1) == f"{BASE}/iipimage/3001/soap-ro_00099_obec-vzorov-1916_0010"


# --- census ----------------------------------------------------------------------------------------------------------

DISTRICT = "soap-pn/1921/okres-vzorov"
HOUSE = "census/soap-pn/1921/vzorov/cp011"


def test_census_without_a_district_lists_districts(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(f"{BASE}/contents/census", fixture("census.html"))

    result = PORTAL.search(ctx, "vzorov", {"by": "census"})

    assert [(hit.id, hit.title, hit.years) for hit in result.hits] == [
        ("census/soap-pn/1880/okres-vzorov", "soudní okres Vzorov (Gerichtsbezirk Musterau)", "1880"),
        ("census/soap-pn/1921/okres-vzorov", "soudní okres Vzorov (Gerichtsbezirk Musterau)", "1921"),
    ]
    assert "--opt district=" in result.notes[0]


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("Dolní Lhota", ["census/soap-pn/1921/dolni-lhota", "census/soap-pn/1921/dolni-lhota-mlyny"]),
        ("lhota", ["census/soap-pn/1921/dolni-lhota", "census/soap-pn/1921/dolni-lhota-mlyny"]),
        ("Niederlhota", ["census/soap-pn/1921/dolni-lhota"]),
        ("Nikde", []),
    ],
)
def test_villages_of_a_census_district(ctx: ArchiveContext, fake: FakeFetcher, query: str, found: list[str]) -> None:
    fake.on(f"{BASE}/census/{DISTRICT}", fixture("census_district.html"))

    result = PORTAL.search(ctx, query, {"by": "census", "district": DISTRICT})

    assert [hit.id for hit in result.hits] == found
    if found:
        assert (result.hits[0].title, result.hits[0].note) == ("Dolní Lhota (Niederlhota)", "47 domů")


def test_district_page_that_changed_is_no_negative_result(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(f"{BASE}/census/{DISTRICT}", "<html><body>Údržba</body></html>")

    with pytest.raises(RodokmenError) as err:
        PORTAL.search(ctx, "Vzorov", {"by": "census", "district": DISTRICT})

    assert err.value.code == "unexpected_answer"


def test_house_of_a_census_is_a_volume(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(f"{BASE}/{HOUSE}", fixture("census_house.html"))

    house = PORTAL.volume(ctx, HOUSE)

    assert (house.id, house.title, house.years) == (HOUSE, "Census 1921 Vzorov (Musterau), Nr. 11", "1921")
    assert (house.source_kind, house.archive, house.frames) == (SourceKind.CENSUS, "SOA Plzeň", 1)
    assert house.covers is not None


def test_missing_house_of_a_census(ctx: ArchiveContext, fake: FakeFetcher) -> None:
    fake.on(f"{BASE}/{HOUSE}", 404)

    with pytest.raises(RodokmenError) as err:
        PORTAL.volume(ctx, HOUSE)

    assert err.value.code == "not_found"
    assert err.value.hint is not None and "cp008" in err.value.hint


@pytest.mark.parametrize("id", ["census/soap-pn/1921/vzorov", "census/a/b/c/d/e", "chronicle/soap-ro"])
def test_incomplete_census_or_chronicle_sends_nothing(ctx: ArchiveContext, fake: FakeFetcher, id: str) -> None:
    with pytest.raises(RodokmenError) as err:
        PORTAL.volume(ctx, id)

    assert err.value.code == "usage"
    assert fake.sent == []
