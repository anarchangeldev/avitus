import pytest

from rodokmen.gedcom.contacts import house_number, is_contact


@pytest.mark.parametrize(
    ("tag", "type_text"), [("PHON", None), ("RESI", "PHON"), ("OCCU", "email"), ("EVEN", "ssn"), ("FACT", "Telefon")]
)
def test_contact_by_tag_or_type(tag: str, type_text: str | None) -> None:
    assert is_contact(tag, type_text)


@pytest.mark.parametrize(
    "type_text",
    [
        *("RČ", "R.Č.", "Rodné č.", "rodné číslo", "OP", "Číslo OP", "č. OP", "Občanský průkaz", "Občanka"),
        *("Číslo pasu", "Pas", "Cestovní pas", "Průkaz totožnosti", "Passport", "Passport number", "Identity card"),
        *("Social Security Number", "Kontakt", "Kontaktní údaje", "Telefonní č.", "Telefon 2", "telefon domů"),
        *("Telefon na chatu", "Mobil", "Mobilní telefon", "Cell phone", "Fax", "E-mail:", "emailová adresa"),
        *("E-mail address", "Adresa", "Home address", "URL", "Web", "Webové stránky", "Website"),
        *("Mob.", "Mob. domů", "Cell", "Skype", "Homepage", "Home page", "Domovská stránka", "WhatsApp"),
    ],
)
def test_words_that_name_a_contact(type_text: str) -> None:
    assert is_contact("EVEN", type_text) and is_contact("FACT", type_text.upper())


@pytest.mark.parametrize(
    "type_text",
    [
        *("Telefonista", "Telegram", "Mobilizace", "Pasák", "Občan města", "Udělení občanství", "Občanský sňatek"),
        *("Občanská válka", "Rodné jméno", "Rodný dům", "Číslo", "Vojna", "Adresát", "Opravy", ""),
        *("Domovní průkaz původu", "Vydání pasu"),  # events around a document, not its number
    ],
)
def test_words_that_name_an_event(type_text: str) -> None:
    assert not is_contact("EVEN", type_text) and not is_contact("FACT", type_text)


@pytest.mark.parametrize("value", ["602123456", "602 123 456", "(+420) 602-123-456", "1234"])
def test_residence_that_is_a_phone_number(value: str) -> None:
    assert is_contact("RESI", "Telefon", value) and is_contact("RESI", "Mob.", value)
    assert not is_contact("RESI", "Adresa", value) and not is_contact("RESI", None, value)


def test_residence_that_says_more_stays() -> None:
    assert not is_contact("RESI", "Telefon", "Lhota 12") and not is_contact("RESI", "Telefon", None)


def test_words_count_only_at_general_events() -> None:
    assert not is_contact("RESI", "Adresa") and not is_contact("OCCU", "Telefon") and not is_contact("OCCU", None)


@pytest.mark.parametrize(
    ("line", "number"),
    [
        *(("č. 5", "5"), ("čp. 12", "12"), ("č.p. 12a", "12a"), ("č. 12/3", "12/3"), ("čp. 1234/12b", "1234/12b")),
        *(("Nová Ves u lesa č. 5", "5"), ("ulice 5. května č. 12", "12"), ("ulice č. 12", "12")),
        *(("Dlouhá ul. č. 5", "5"), ("Praha 3 č. 5", "5"), ("LHOTA č. 5", "5"), ("Lhota (u Brna) č. 5", "5")),
        *(("dům č. 5", "5"), ("Telč č. 5", "5"), ("Kartouzy č. 5", "5"), ("Adresa: Lhota č. 5", "5")),
        *(("OP nemá, Lhota č. 5", "5"), ("tel. 000\nč. 5", "5"), ("č. 5, 100 00 Vzorov", "5"), ("č. 5\n100 00", "5")),
    ],
)
def test_house_number(line: str, number: str) -> None:
    assert house_number([line])[0] == number


@pytest.mark.parametrize(
    "line",
    [
        *("tel.č. 602123456", "tel. č. 6021", "Telefon č. 1234", "Telefonní č. 1234", "Telefon domů č. 1234"),
        *("Mobilní č. 1234", "GSM č. 1234", "Fax č. 1234", "Kontakt č. 1234", "Linka č. 12", "klapka č. 12"),
        *("Mob. č. 1234", "Cell č. 1234"),
        *("OP č. 123456789", "OP č. 1234", "OP: č. 1234", "OP, č. 1234", "OP, , č. 1234", "Občanský průkaz č. 1234"),
        *("pas č. 1234", "Rodné č. 1234", "RČ č. 1234", "IČO č. 1234", "DIČ č. 1234", "účet č. 12", "karta č. 12"),
        *("smlouva č. 12", "schránka č. 12", "Byt č. 3", "číslo č. 3", "parcela č. 12", "hrob č. 12"),
        *("č. 602 123 456", "č. 602–123–456", "č. 602-123-456", "č. 602  123 456", "č. 602 / 123 456"),
        *("č. 602.123.456", "č. 602/123/456", "č. 602 - 123", "čp. 12345", "č. 12ab", "Vymyšlená 5"),
    ],
)
def test_other_numbers_are_not_house_numbers(line: str) -> None:
    assert house_number([line]) == (None, True)


def test_rest_of_an_address() -> None:
    assert house_number(["dům čp. 12,", "čp. 12"]) == ("12", False)
    assert house_number(["čp. 12, čp. 13"]) == ("12", True)
    assert house_number(["", "ulice č. 12"]) == ("12", True)
    assert house_number([""]) == (None, False)


@pytest.mark.parametrize("lines", [["Telefon:", "č. 1234"], ["Telefon:\nč. 1234"], ["Lhota, tel.", "", "č. 1234"]])
def test_label_on_the_previous_line(lines: list[str]) -> None:
    assert house_number(lines) == (None, True)


@pytest.mark.parametrize(
    "lines", [["tel. 000", "č. 5"], ["Lhota", "č. 5"], ["Telefon:", "Lhota č. 5"], ["OP", "čp. 5"]]
)
def test_previous_line_that_labels_nothing_here(lines: list[str]) -> None:
    assert house_number(lines) == ("5", True)
