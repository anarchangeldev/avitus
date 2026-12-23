import io
from pathlib import Path

import pytest
from PIL import Image

from rodokmen.archives.base import Adapter, ArchiveContext, ImageRequest
from rodokmen.archives.nacr import NacrAdapter, verify_card
from rodokmen.errors import RodokmenError
from rodokmen.net.http import Response
from rodokmen.net.rules import load_rules
from tests.archives.fakes import FakeFetcher, Sent

FIXTURES = Path(__file__).parent / "fixtures" / "nacr"
START, RESULTS, CARD, FOREIGN = (
    (FIXTURES / f"{name}.html").read_text(encoding="utf-8") for name in ("start", "results", "card", "card_foreign")
)
BASE = "https://digi.nacr.cz/prihlasky2/"
SEARCH_URL = f"{BASE}?session=0123abcd"
ROW = ("3", "Vzorek", "Jan", "1853")

ADAPTER: Adapter = NacrAdapter()


def jpeg(size: tuple[int, int] = (100, 133)) -> bytes:
    file = io.BytesIO()
    Image.new("RGB", size, "white").save(file, "JPEG")
    return file.getvalue()


def card_url(order: int) -> str:
    return f"{SEARCH_URL}&action=image&record={order}"


def is_picture(sent: Sent) -> bool:
    return sent.url.startswith(f"{BASE}images/")


def fetcher(card: str = CARD, order: int = 3, picture: bytes | int = b"") -> FakeFetcher:
    fake = FakeFetcher()
    fake.on(BASE, Response(status=200, url=BASE, body=START.encode(), headers=(("Set-Cookie", "SID=x1; path=/"),)))
    fake.on(SEARCH_URL, RESULTS)
    fake.on(card_url(order), card)
    fake.on(is_picture, picture or jpeg())
    return fake


def context(fake: FakeFetcher) -> ArchiveContext:
    return ArchiveContext(fetcher=fake, rules=load_rules(None), root=None)


def request(tmp_path: Path, volume: str = "Vzorek,Jan,1850,1870", frame: int = 3) -> ImageRequest:
    return ImageRequest(volume=volume, frame=frame, out=tmp_path / "card.jpg")


# --- verify_card -----------------------------------------------------------------------------------------------------


def test_right_card_passes_and_lists_people() -> None:
    people = verify_card(CARD, 3, "Vzorek", "Jan", "1850", "1870", ROW)
    assert people == ["Vzorek Jan (1853)", "Vzorková Marie (1858)", "Vzorek Karel (1880)"]


def test_accents_and_prefixes_do_not_matter() -> None:
    verify_card(CARD.replace("Vzorek Jan", "Vzořek Ján"), 3, "vzor", "ja", "", "", None)


@pytest.mark.parametrize(
    ("order", "surname", "given", "year_from", "year_to", "row", "sentence"),
    [
        (4, "Vzorek", "", "", "", None, "portál ukazuje záznam č. 3, ne 4"),
        (3, "Jiny", "", "", "", None, "vyznačená osoba „Vzorek Jan (1853)“ nemá příjmení „Jiny…“"),
        (3, "Vzorek", "Petr", "", "", None, "vyznačená osoba „Vzorek Jan (1853)“ nemá jméno „Petr…“"),
        (3, "Vzorek", "", "1854", "", None, "rok narození 1853 je mimo 1854–"),
        (3, "Vzorek", "", "", "1852", None, "rok narození 1853 je mimo –1852"),
        (3, "Vzorek", "", "", "", ("3", "Jiny", "Jan", "1853"), "ve výsledcích je pod č. 3 „Jiny Jan (1853)“"),
        (3, "Vzorek", "", "", "", ("3", "Vzorek", "Jan", "1854"), "ve výsledcích je pod č. 3 „Vzorek Jan (1854)“"),
        (3, "Vzorek", "", "", "", ("3", "Vzorek", "Petr", "1853"), "ve výsledcích je pod č. 3 „Vzorek Petr (1853)“"),
    ],
)
def test_each_mismatch_has_its_sentence(
    order: int,
    surname: str,
    given: str,
    year_from: str,
    year_to: str,
    row: tuple[str, str, str, str] | None,
    sentence: str,
) -> None:
    with pytest.raises(RodokmenError) as err:
        verify_card(CARD, order, surname, given, year_from, year_to, row)
    assert err.value.code == "card_mismatch"
    lines = err.value.message.split("\n  ")
    assert lines[0].startswith("Karta NEODPOVÍDÁ hledání")
    assert len(lines) == 3 and lines[1].startswith(sentence)
    assert lines[2] == "na kartě: Vzorek Jan (1853), Vzorková Marie (1858), Vzorek Karel (1880)"


@pytest.mark.parametrize(
    ("page", "sentences"),
    [
        (CARD.replace("záznam č. 3", ""), ["portál ukazuje záznam č. ?, ne 3"]),
        (CARD.replace("<strong>Vzorek Jan (1853)</strong>", "x"), ["na kartě není vyznačená hledaná osoba"]),
        ("<html>chyba</html>", ["portál ukazuje záznam č. ?, ne 3", "na kartě není vyznačená hledaná osoba"]),
    ],
)
def test_broken_card_page_never_passes(page: str, sentences: list[str]) -> None:
    with pytest.raises(RodokmenError) as err:
        verify_card(page, 3, "Vzorek", "", "", "", ROW)
    assert err.value.message.split("\n  ")[1 : len(sentences) + 1] == sentences


@pytest.mark.parametrize(
    ("person", "surname", "given", "row_given"),
    [
        ("Vzorek Marie Anna (1853)", "Vzorek", "", "Marie Anna"),
        ("Vzorek Marie Anna (1853)", "Vzorek", "Ann Mar", "Marie Anna"),
        ("van Vzorek Jan (1853)", "van Vzorek", "", "Jan"),
    ],
)
def test_names_of_several_words_are_compared_word_by_word(
    person: str, surname: str, given: str, row_given: str
) -> None:
    page = CARD.replace("Vzorek Jan (1853)", person)
    verify_card(page, 3, surname, given, "", "", ("3", "Vzorek", row_given, "1853"))


@pytest.mark.parametrize(
    ("person", "surname", "given", "row_given"),
    [
        ("Vzorek Marie (1853)", "Vzorek", "", "Marie Anna"),
        ("Vzorek Marie (1853)", "Vzorek", "Marie Anna", None),
        ("Vzorek Jan (1853)", "van Vzorek", "", None),
        ("van Jiny Jan (1853)", "van Vzorek", "", None),
        ("Vzorek van Jan (1853)", "van Vzorek", "", None),
        ("van Jiny Vzorek (1853)", "van Vzorek", "", None),
    ],
)
def test_every_word_of_a_name_has_to_be_there(person: str, surname: str, given: str, row_given: str | None) -> None:
    row = None if row_given is None else ("3", "Vzorek", row_given, "1853")
    with pytest.raises(RodokmenError) as err:
        verify_card(CARD.replace("Vzorek Jan (1853)", person), 3, surname, given, "", "", row)
    assert err.value.code == "card_mismatch"


# --- search ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "surname", "given", "year_from", "year_to"),
    [
        ("Vzorek", "Vzorek", "", "", ""),
        ("Vzorek,Jan", "Vzorek", "Jan", "", ""),
        (" Vzořek , Ján , 1850 , 1870 ", "Vzorek", "Jan", "1850", "1870"),  # without accents
        ("Vzorek,,,1870", "Vzorek", "", "", "1870"),
        ("van Vzorek,", "van Vzorek", "", "", ""),
    ],
)
def test_query_parts_go_to_the_form(query: str, surname: str, given: str, year_from: str, year_to: str) -> None:
    fake = fetcher()
    ADAPTER.search(context(fake), query, {})
    form = {"prijmeni": surname, "jmeno": given, "action": "hledani2", "odroku": year_from, "doroku": year_to}
    assert [(s.method, s.url) for s in fake.sent] == [("GET", BASE), ("POST", SEARCH_URL)]
    assert fake.sent[1] == Sent("POST", SEARCH_URL, headers=(("Cookie", "SID=x1"),), form=form, retries=2)
    assert fake.sent[0].image is False


def test_search_lists_twenty_rows_and_advises_to_narrow() -> None:
    result = ADAPTER.search(context(fetcher()), "Vzorek", {})
    hits = result.hits
    assert [hit.id for hit in hits] == [str(n) for n in range(1, 21)]
    assert (hits[2].title, hits[2].years) == ("Vzorek Jan", "1853")
    assert (result.total, result.complete) == (25, False)
    assert result.notes == ("zobrazeno jen 20 z 25 – zúži hledání jménem nebo roky narození",)
    assert all(hit.note is None for hit in hits)


@pytest.mark.parametrize(("count", "complete", "notes"), [(20, True, 0), (19, True, 0), (21, False, 1)])
def test_search_is_complete_only_with_every_record(count: int, complete: bool, notes: int) -> None:
    rows = RESULTS if count >= 20 else RESULTS.replace("record=20", "x=20")
    fake = FakeFetcher()
    fake.on(BASE, START)
    fake.on(SEARCH_URL, rows.replace("záznamů: 25", f"záznamů: {count}"))
    result = ADAPTER.search(context(fake), "Vzorek", {})
    assert (result.total, result.complete, len(result.notes)) == (count, complete, notes)


@pytest.mark.parametrize("count", [20, 25])
def test_unreadable_rows_make_the_search_incomplete(count: int) -> None:
    page = RESULTS.replace('record=7"', 'x=7"').replace('record=8"', 'x=8"')
    fake = FakeFetcher()
    fake.on(BASE, START)
    fake.on(SEARCH_URL, page.replace("záznamů: 25", f"záznamů: {count}"))
    result = ADAPTER.search(context(fake), "Vzorek", {})
    assert (result.total, result.complete, len(result.hits)) == (count, False, 18)
    assert result.notes[0].startswith(f"zobrazeno jen 18 z {count}")
    assert "nepřečtené řádky výsledků: 2" in result.notes[1]


def test_search_with_no_records() -> None:
    fake = FakeFetcher()
    fake.on(BASE, START)
    fake.on(SEARCH_URL, "<p>záznamů: 0</p>")
    result = ADAPTER.search(context(fake), "Vzorek", {})
    assert (result.hits, result.total, result.complete, result.notes) == ((), 0, True, ())
    assert fake.sent[1].headers == ()


def test_search_that_found_nothing_says_so_without_a_count() -> None:
    fake = FakeFetcher()
    fake.on(BASE, START)
    fake.on(SEARCH_URL, (Path(__file__).parent / "fixtures" / "nacr" / "no_results.html").read_text(encoding="utf-8"))
    result = ADAPTER.search(context(fake), "Vzorek", {})
    assert (result.hits, result.total, result.complete, result.notes) == ((), 0, True, ())


def test_zeros_in_the_name_of_the_picture_stay_out_of_the_citation(tmp_path: Path) -> None:
    fake = fetcher(card=CARD.replace("874-12.jpg", "00000874-00000012.jpg"))
    result = ADAPTER.image(context(fake), request(tmp_path))
    assert fake.urls[-1] == f"{BASE}images/00000874-00000012.jpg"
    assert result.link is not None and result.link.endswith("&karton=874&folium=12")
    assert result.notes[0].endswith("karton 874, obraz 12")


@pytest.mark.parametrize(
    "query", ["", ",Jan", "Vzorek Jan", "Vzorek,Jan,85", "Vzorek,Jan,1850,x", "Vzorek,1850", "Vzorek1850", "a,b,,,"]
)
def test_bad_query_asks_nothing(query: str) -> None:
    fake = FakeFetcher()
    with pytest.raises(RodokmenError) as err:
        ADAPTER.search(context(fake), query, {})
    assert err.value.code == "usage"
    assert fake.sent == []


def test_cookies_of_both_answers_are_sent_on(tmp_path: Path) -> None:
    def answer(body: str, cookie: str) -> Response:
        return Response(status=200, url=BASE, body=body.encode(), headers=(("set-cookie", cookie),))

    fake = FakeFetcher()
    fake.on(BASE, answer(START, "SID=x1; path=/"))
    fake.on(SEARCH_URL, answer(RESULTS, "LB=b2; HttpOnly"))
    fake.on(card_url(3), CARD)
    fake.on(is_picture, jpeg())
    ADAPTER.image(context(fake), request(tmp_path))
    assert fake.sent[-1].headers == (("Cookie", "SID=x1; LB=b2"),)


def test_cookie_of_the_card_page_goes_to_the_picture(tmp_path: Path) -> None:
    fake = FakeFetcher()
    fake.on(BASE, Response(status=200, url=BASE, body=START.encode(), headers=(("Set-Cookie", "SID=x1"),)))
    fake.on(SEARCH_URL, RESULTS)
    fake.on(card_url(3), Response(status=200, url=BASE, body=CARD.encode(), headers=(("Set-Cookie", "SID=x2"),)))
    fake.on(is_picture, jpeg())
    ADAPTER.image(context(fake), request(tmp_path))
    assert fake.sent[-1].headers == (("Cookie", "SID=x2"),)


def test_refused_picture_names_the_status(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fetcher(picture=403)), request(tmp_path))
    assert "HTTP 403" in err.value.message


def test_search_has_no_options() -> None:
    with pytest.raises(RodokmenError) as err:
        ADAPTER.search(context(FakeFetcher()), "Vzorek", {"given": "Jan"})
    assert err.value.code == "usage"


@pytest.mark.parametrize(
    ("start", "results", "code"),
    [
        (503, "", "archive_error"),
        ("<html/>", "", "unexpected_answer"),
        (START, 500, "archive_error"),
        (START, "<p>nic</p>", "unexpected_answer"),
        (START, "<p>záznamů: 2</p><table></table>", "unexpected_answer"),
    ],
)
def test_unexpected_search_answers(start: str | int, results: str | int, code: str) -> None:
    fake = FakeFetcher()
    fake.on(BASE, start)
    fake.on(SEARCH_URL, results)
    with pytest.raises(RodokmenError) as err:
        ADAPTER.search(context(fake), "Vzorek", {})
    assert err.value.code == code


# --- image -----------------------------------------------------------------------------------------------------------


def test_card_is_delivered_whole_with_its_permanent_link(tmp_path: Path) -> None:
    fake = fetcher()
    result = ADAPTER.image(context(fake), request(tmp_path))
    assert fake.urls == [BASE, SEARCH_URL, card_url(3), f"{BASE}images/874-12.jpg"]
    assert all(s.headers == (("Cookie", "SID=x1"),) and s.retries == 2 for s in fake.sent[1:])
    assert [s.image for s in fake.sent if s.method == "GET"] == [False, False, True]
    assert result.link == f"{BASE}index.php?action=link&ref=czarch:CZ-100000010:874&karton=874&folium=12"
    assert (result.width, result.height) == (100, 133)
    assert size_of(result.path) == (100, 133)  # not halved although the request has the default level 1
    assert result.notes == (
        "Národní archiv, Policejní ředitelství I, konskripce, karton 874, obraz 12",
        "na kartě: Vzorek Jan (1853), Vzorková Marie (1858), Vzorek Karel (1880) "
        "– hledaná osoba je Vzorek Jan (1853); přesto ověř čtením",
    )


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


@pytest.mark.parametrize(
    ("volume", "card", "order"),
    [
        ("Vzorek", FOREIGN, 3),  # someone else's card: other order and other person
        ("Jiny", CARD, 3),
        ("Vzorek,Petr", CARD, 3),
        ("Vzorek,,1860", CARD, 3),
        ("Vzorek", CARD.replace("(1853)", "(1899)"), 3),  # only the row of the results disagrees
    ],
)
def test_mismatch_delivers_and_stores_nothing(tmp_path: Path, volume: str, card: str, order: int) -> None:
    fake = fetcher(card, order)
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fake), request(tmp_path, volume, order))
    assert err.value.code == "card_mismatch"
    assert not any("/images/" in url for url in fake.urls)
    assert list(tmp_path.iterdir()) == []


def test_card_above_twenty_has_no_row_but_is_still_verified(tmp_path: Path) -> None:
    card = CARD.replace("záznam č. 3", "záznam č. 25")  # born 1853, which row 25 would not list
    result = ADAPTER.image(context(fetcher(card, 25)), request(tmp_path, "Vzorek", 25))
    assert result.path.exists()
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fetcher(CARD, 25)), request(tmp_path, "Vzorek", 25))
    assert "portál ukazuje záznam č. 3, ne 25" in err.value.message


@pytest.mark.parametrize("reply", [b"<html>chyba</html>", 403, b"\xff\xd8 cut"])
def test_no_picture_stores_nothing(tmp_path: Path, reply: bytes | int) -> None:
    with pytest.raises(RodokmenError):
        ADAPTER.image(context(fetcher(picture=reply)), request(tmp_path))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("code", ["network", "certificate"])
def test_network_errors_keep_their_code(tmp_path: Path, code: str) -> None:
    fake = FakeFetcher()
    fake.on(BASE, RodokmenError(code, "výpadek"))
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fake), request(tmp_path))
    assert err.value.code == code


def test_unknown_order(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fetcher("<html>nic</html>", 99)), request(tmp_path, frame=99))
    assert err.value.message == "karta č. 99 nenalezena (je pořadí z tohoto hledání?)"


def test_order_starts_at_one(tmp_path: Path) -> None:
    fake = FakeFetcher()
    with pytest.raises(RodokmenError) as err:
        ADAPTER.image(context(fake), request(tmp_path, frame=0))
    assert err.value.code == "usage" and fake.sent == []


@pytest.mark.parametrize("operation", ["volume", "link"])
def test_volume_and_link_are_not_supported(operation: str) -> None:
    ctx = context(FakeFetcher())
    with pytest.raises(RodokmenError) as err:
        ADAPTER.volume(ctx, "Vzorek") if operation == "volume" else ADAPTER.link(ctx, "Vzorek", 3)
    assert err.value.code == "not_supported"
