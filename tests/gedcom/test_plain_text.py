import time

import pytest

from rodokmen.gedcom.text import plain_text, scrub_contacts


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("Karol&iacute;na<br />x", "Karolína\nx"),
        ("<p>první</p><p>druhý</p>", "první\ndruhý"),
        ("&lt;p&gt;<b>tučně</b>&nbsp;a<BR>dál&lt;/p&gt;", "tučně a\ndál"),
        ('<a href="mailto:jan@example.org">Jan</a>', "Jan"),
        ("1 < 2 > 0", "1 < 2 > 0"),
        ("  řádek \r\n\r\n\r\n\r\ndalší  ", "řádek\n\ndalší"),
    ],
)
def test_plain_text(html: str, text: str) -> None:
    assert plain_text(html) == text


def test_literal_angle_brackets_stay() -> None:
    assert plain_text("narozen &lt;asi 1850&gt; a &lt;Praha&gt;<br/><i>ano</i>") == "narozen <asi 1850> a <Praha>\nano"
    assert plain_text('<!-- x --><o:p></o:p><span style="a">b</span>') == "b"


@pytest.mark.parametrize(
    "contact",
    [
        "jan.vzorny+x@mail.example.org",
        "+420 000 000 000",
        "+420000000000",
        "00420 000-000-000",
        "+421 000 000 000",
        "+44 20 0000 0000",
    ],
)
def test_contacts_are_scrubbed(contact: str) -> None:
    assert scrub_contacts(f"volat {contact}, večer") == ("volat (kontakt vynechán), večer", 1)


@pytest.mark.parametrize(
    "text",
    [
        "1850-1920 1930 1940",
        "* 4. 3. 1873 + 1. 1. 1944",
        "čp. 123, č. 4567/89",
        "str. 120–135, folio 001234567890",
        "kniha 1234 5678 9012",
        "+1850 – 1920",
        "@I12@",
    ],
)
def test_numbers_are_not_contacts(text: str) -> None:
    assert scrub_contacts(text) == (text, 0)


@pytest.mark.parametrize(
    "contact",
    [
        "(+420) 777 123 456",
        "+420 (777) 123 456",
        "+420.777.123.456",
        "+420  777   123 456",
        "+ 420 777 123 456",
        "+420\xa0777\xa0123\xa0456",
        "+\xa0420 777 123 456",
        "00420 (777) 123.456",
        "(00420) 777 123 456",
        "+420777 123 456",
        "+44 (0) 20 0000 0000",
    ],
)
def test_common_phone_formats(contact: str) -> None:
    assert scrub_contacts(f"volat {contact}, večer") == ("volat (kontakt vynechán), večer", 1)


def test_phone_in_parentheses_keeps_the_text_around() -> None:
    assert scrub_contacts("tetička (+420 777 123 456) volá") == ("tetička ((kontakt vynechán)) volá", 1)


@pytest.mark.parametrize(
    "text",
    [
        "1850-1870",
        "+1870-1945 12",
        "+ 1870 – 1945, 1950",
        "+ 12. 3. 1890 12 345",
        "+1.1.1944 1945 1946",
        "(1850) 1870 1890",
        "čp. 123, č. 456, str. 77.",
        "kniha 1234, sig. 12.345.678.901",
        "N 1850-1880, inv. č. 4567, fol. 123 456 789",
    ],
)
def test_genealogy_numbers_stay(text: str) -> None:
    assert scrub_contacts(text) == (text, 0)


def test_long_word_is_fast() -> None:
    word = "a" * 40_000
    start = time.perf_counter()
    assert scrub_contacts(word) == (word, 0)
    assert time.perf_counter() - start < 0.5


@pytest.mark.parametrize("text", ["<u Prahy>", "<s manželkou>", "<a syn>", "<i dcera>", "<p. Novák>", "<b 1850>"])
def test_czech_words_in_angle_brackets_stay(text: str) -> None:
    assert plain_text(f"bydlel {text} dlouho") == f"bydlel {text} dlouho"


def test_one_letter_tags_are_still_removed() -> None:
    source = '<p><a href="x">a</a> <b>b</b> <u >c</u> <i/>d <p class = "y">e</p><s\ndata-x="1">f</s>'
    assert plain_text(source) == "a b c d e\nf"


@pytest.mark.parametrize(
    "contact",
    [
        "+420/777 123 456",
        "+420 777/123 456",
        "+420777123456+420777123457",
        "+420 777 123 456 777 123 457",
        "+420 777 123 456, 777123457",
        "00420777123456 / 777 123 457",
    ],
)
def test_contacts_next_to_each_other(contact: str) -> None:
    text, found = scrub_contacts(f"volat {contact}; večer")
    assert not any(map(str.isdigit, text)) and found >= 1
    assert text.startswith("volat (kontakt vynechán)") and text.endswith("; večer")


def test_email_right_before_a_phone() -> None:
    assert scrub_contacts("jan@example.org+420777123456")[1] == 2


@pytest.mark.parametrize(
    "text",
    [
        "NAD 1234, inv. č. 00421, sign. IV/12, kart. 420",
        "ukn. 004201234567, snímek 0042",  # a bar code, not the prefix of a country
        "sign. 12-34/5678, fol. 120v–121r, str. 420/777",
        "+ 12/3 1890 čp. 45, 1891",
        "sbírka matrik 4201-12, kniha 00420/12, 1784–1820",
        "+1870/71, 420 777",
        "M-12 345 678 901 / 1850+1851+1852",
        "DGS 004567890 1234, item 2",
    ],
)
def test_call_numbers_pages_and_years_stay(text: str) -> None:
    assert scrub_contacts(text) == (text, 0)


@pytest.mark.parametrize("source", ["<!--" * 40_000, "-->" + "<!--" * 40_000, "<!-- x -->" * 10_000])
def test_comments_are_fast(source: str) -> None:
    start = time.perf_counter()
    plain_text(source)
    assert time.perf_counter() - start < 0.5


def test_comment_that_does_not_end_stays() -> None:
    assert plain_text("a<!-- x <br> y -->b <!-- c") == "ab <!-- c"


@pytest.mark.parametrize(
    "contact",
    [
        *("tel. 777123456", "tel. 777 123 456", "Tel.: 777 123 456", "tel 777123456", "telefon 777 123 456"),
        *("Telefon: 777-123-456", "mob. 777 123 456", "mob.777123456", "Mobil: 777 123 456, 777123457"),
    ],
)
def test_nine_digits_after_a_label(contact: str) -> None:
    text, found = scrub_contacts(f"teta, {contact}; večer")
    assert not any(map(str.isdigit, text)) and found == 1
    assert text.endswith("(kontakt vynechán); večer") and text.startswith(f"teta, {contact[:3]}")


@pytest.mark.parametrize(
    "text",
    [
        *("sign. 777 123 456", "inv. č. 777123456", "hotel 777123456", "kart. 777 123 456", "777 123 456"),
        *("telegram 777123456", "tel. 1234567890", "tel. 1850", "mobil 777 123", "telefon\n777123456"),
        *("+49.1234567, +14.1234567", "+49.123456789", "(+49.1234567 +14.1234567)", "+149.12345678"),
    ],
)
def test_other_numbers_and_coordinates_stay(text: str) -> None:
    assert scrub_contacts(text) == (text, 0)
