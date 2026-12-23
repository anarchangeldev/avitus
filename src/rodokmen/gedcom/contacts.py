"""What in a foreign tree is a contact or a number of a document, and what in an address is only a house number."""

import re
from collections.abc import Iterable, Sequence
from typing import Final

CONTACT_TAGS: Final = frozenset({"ADDR", "EMAIL", "PHON", "WWW", "FAX", "IDNO", "SSN"})
"""Contacts and numbers of documents: never read, only counted."""

# Whole words, so that `Telefonista`, `Mobilizace`, `Pasák` or the town of Telč are nothing special.
_PHONE: Final = (
    r"tel|telef|telefon(?:u|y|em|ní\w*)?|(?:tele)?phones?|cellphone|mobil(?:u|y|em|e|ní\w*)?|mob|cell|gsm|skype|whatsapp|viber|fax(?:u|em|ové)?"
    r"|kontakt(?:u|y|em|ní\w*)?|contacts?"
)
_PERSONAL_NUMBER: Final = r"rč|r č|rodné č(?:íslo)?"
_DOCUMENT: Final = r"op|pas(?:u|em)?|passport|průkaz(?:u|em)?|občank(?:a|y|u|ou)"

_CONTACT: Final = re.compile(
    rf"\b(?:{_PHONE}|{_PERSONAL_NUMBER}|e?mail(?:u|y|em|s|ov\w+)?|adres(?:a|y|u|ou)|address(?:es)?"
    r"|urls?|web(?:u|y|site|ov\w+)?|home ?page|domovsk\w+ stránk\w+|social security|(?:identity|id) card)\b"
)
"""Names a contact wherever it stands: `Telefon na chatu`."""

_NUMBER: Final = re.compile(rf"\b(?:{_PHONE}|{_PERSONAL_NUMBER})\b")
_BARE_NUMBER: Final = re.compile(r"[\s+()./\-\u2010-\u2015]*\d[\d\s+()./\-\u2010-\u2015]*")

_ABOUT_DOCUMENT: Final = r"č|čís|čísl[oa]|no|nr|number|občansk\w+|cestovní\w*|řidičsk\w+|osobní\w*|totožnosti"
_DOCUMENT_NUMBER: Final = re.compile(
    rf"(?:(?:{_ABOUT_DOCUMENT}) )*(?:{_DOCUMENT}|www)(?: (?:{_ABOUT_DOCUMENT}))*"  # `www` alone, not in an address
)
"""Names the number of a document only when it says nothing else: `Číslo pasu`, but not `Vydání pasu`."""

_LABEL: Final = re.compile(
    rf"\b(?:{_PHONE}|{_PERSONAL_NUMBER}|{_DOCUMENT}|rodné|občan\w*|link[ay]|klapk[ay]|ičo?|dič|úč(?:et|tu)"
    r"|kart(?:a|y|ě|ou|u)|smlouv\w*|schránk\w*|byt(?:u|ě|em)?|číslo|parc|parcel\w*|hrob(?:u|ě|em)?)\b"
)
"""What else than a house `č.` can be a number of. (The village of Hrob loses its house numbers.)"""

_HOUSE_NUMBER: Final = re.compile(
    r"(?<!\w)(?P<label>č\.\s*p\.|čp\.?|č\.)\s*(?P<number>\d{1,4}(?:/\d{1,4})?[a-z]?)"
    r"(?!\w|(?:[^\S\n]|[./\-\u2010-\u2015])*\d)",  # not the beginning of a longer number: `602 / 123 456`
    re.IGNORECASE,
)
_HOUSE: Final = re.compile(r"\b(?:dům|domě|dom|domek|usedlost|chalupa|grunt|stavení)\b", re.IGNORECASE)


def is_contact_type(text: str | None) -> bool:
    """A `TYPE` that names a contact: a tag (`PHON`) or words (`Telefon domů`, `E-mail:`, `Číslo pasu`). A URI, the
    type of an identifier in GEDCOM 7, names a system."""
    text = (text or "").strip()
    if text.upper() in CONTACT_TAGS:
        return True
    words = _words(text)
    return "://" not in text and bool(_CONTACT.search(words) or _DOCUMENT_NUMBER.fullmatch(words))


def is_contact(tag: str, type_text: str | None, value: str | None = None) -> bool:
    """An event that is a contact by its tag or type; words count only at general events (`RESI` + `Adresa` is not),
    and at a residence whose `value` is a mere number (`RESI 602123456` + `Telefon`)."""
    if tag in CONTACT_TAGS or (type_text or "").strip().upper() in CONTACT_TAGS:
        return True
    if tag == "RESI":
        return bool(_NUMBER.search(_words(type_text or "")) and _BARE_NUMBER.fullmatch(value or ""))
    return tag in ("EVEN", "FACT") and is_contact_type(type_text)


def house_number(lines: Sequence[str]) -> tuple[str | None, bool]:
    """The first `čp. N` or `č. N` of an address and whether there is anything else in it."""
    found = [
        match
        for i, line in enumerate(lines)
        for match in _HOUSE_NUMBER.finditer(line)
        if _is_of_house(match, "\n".join((*lines[:i], line[: match.start()])))
    ]
    number = found[0]["number"] if found else None
    # another number is lost too, the same one written twice is not
    read = {match[0] for match in found if match["number"] == number}
    return number, any(_without(line, read).strip(" ,;\n") for line in lines)


def _words(text: str) -> str:
    """Only words, one space apart: `R.Č.` -> `r č`, `Telefon 2` -> `telefon`."""
    return " ".join(re.findall(r"[^\W\d_]+", text.casefold()))


def _is_of_house(match: re.Match[str], text_before: str) -> bool:
    """`čp.` always is; `č.` unless a label (`tel.`, `OP`) stands before it, in the same part of the line or in the
    nearest one that is not empty (`OP, č. 5`). At the start of a line the label may end the line above, unless that
    one has its number already."""
    if "p" in match["label"].casefold():
        return True
    *above, line = text_before.split("\n")
    if line.strip(" ,;"):
        return not _LABEL.search(_words(_last_part(line)))
    label = _last_part(next((text for text in reversed(above) if text.strip()), ""))
    return any(map(str.isdigit, label)) or not _LABEL.search(_words(label))


def _last_part(line: str) -> str:
    """The last one between commas that is not empty."""
    return next((part for part in reversed(line.replace(";", ",").split(",")) if part.strip()), "")


def _without(line: str, texts: Iterable[str]) -> str:
    for text in texts:
        line = line.replace(text, "")
    return _HOUSE.sub("", line)
