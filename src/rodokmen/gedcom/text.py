"""Free texts of a foreign tree: HTML to plain text, contacts out."""

import html
import re
from typing import Final

_HTML_NAMES: Final = (
    "abbr|acronym|address|area|article|aside|audio|base|bdi|bdo|big|blockquote|body|br|button|caption|center|"
    "cite|code|col|colgroup|data|dd|del|details|dfn|dialog|dir|div|dl|dt|em|embed|fieldset|figcaption|figure|font|"
    "footer|form|h[1-6]|head|header|hr|html|iframe|img|input|ins|kbd|label|legend|li|link|main|map|mark|menu|meta|"
    "meter|nav|nobr|noscript|object|ol|optgroup|option|output|o:p|param|picture|pre|progress|rp|rt|ruby|samp|"
    "script|section|select|small|source|span|strike|strong|style|sub|summary|sup|svg|table|tbody|td|template|"
    "textarea|tfoot|th|thead|time|title|tr|track|tt|ul|var|video|wbr"
)
_ONE_LETTER_NAMES: Final = "a|b|i|p|q|s|u"  # also Czech words: `<u Prahy>`, `<s manželkou>`, `<a syn>`
_LINE_END: Final = re.compile(r"<br(?=[\s/>])[^<>]*>|</(?:p|div|li)\s*>", re.IGNORECASE)
# only declarations and real HTML tags: `<Praha>` or `<asi 1850>` are text; an opening one-letter tag has
# to be bare, self-closing or followed by an attribute
_TAG: Final = re.compile(
    r"<![A-Za-z][^<>]*>"
    rf"|</(?:{_HTML_NAMES}|{_ONE_LETTER_NAMES})(?=[\s/>])[^<>]*>"
    rf"|<(?:{_HTML_NAMES})(?=[\s/>])[^<>]*>"
    rf"|<(?:{_ONE_LETTER_NAMES})(?=\s*/?>|\s+[\w:-]+\s*=)[^<>]*>",
    re.IGNORECASE | re.DOTALL,
)
_BLANK_LINES: Final = re.compile(r"\n{3,}")

# the left boundary keeps the search linear on a long word without `@`
_EMAIL: Final = re.compile(r"(?<![\w.%+-])[\w.%+-]+@[\w-]+(?:\.[\w-]+)+")
# A year or a date after `+` is a death mark, not a phone; a number without a prefix is a phone only after
# a label (`_LABELLED`).
_GAP: Final = r"(?:[^\S\n]|[.()\-–]){0,3}"
_CZECH_GAP: Final = r"(?:[^\S\n]|[.()/\-–]){0,3}"
_PHONE: Final = re.compile(
    # Czech and Slovak: `+420`, `+421` (also right after another number) or `00420`, `00421`, possibly in parentheses,
    # and just nine digits; then more such numbers, the prefix need not be repeated
    r"(?:(?<![\w+])(?:\((?=(?:\+[^\S\n]*|00)\d{3}\)))?(?:\+[^\S\n]*|00)|(?<=\d)\+)"
    rf"42[01](?:{_CZECH_GAP}\d){{9}}(?!\d)"
    r"(?:(?:[^\S\n]|[,;/]){1,3}\d{3}[^\S\n]?\d{3}[^\S\n]?\d{3}(?!\d))*"
    # others: `+` and 9–15 digits, possibly in parentheses and separated by spaces, dots or dashes
    r"|(?<![\w+])(?:\((?=\+[^\S\n]*\d{1,3}\)))?\+[^\S\n]*"
    r"(?!(?:1[5-9]|20)\d\d(?!\d))"
    r"(?!\d{1,3}\.\d{4})"  # `+49.1234567` is a coordinate
    r"(?!\d{1,2}[^\S\n]?\.[^\S\n]?\d{1,2}[^\S\n]?\.)"
    rf"\d(?:{_GAP}\d){{8,14}}(?!\d)"
)
_NINE: Final = rf"\d{{3}}{_CZECH_GAP}\d{{3}}{_CZECH_GAP}\d{{3}}(?!\d)"
_LABELLED: Final = re.compile(
    rf"(?<!\w)((?:tel|telefon|mob|mobil)(?:[^\S\n]|[.:]){{0,3}}){_NINE}(?:(?:[^\S\n]|[,;/]){{1,3}}{_NINE})*",
    re.IGNORECASE,
)
LEFT_OUT: Final = "(kontakt vynechán)"

SOURCE_NOTE: Final = "Zdroj ve stromu: "
"""Start of a note line that says which source the foreign tree cites."""


def plain_text(source: str) -> str:
    """HTML of a note to plain text: entities (also of escaped markup) are resolved, `<br>` and the end of a
    paragraph become a new line, other HTML tags are removed, other angle brackets stay."""
    text = html.unescape(source).replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    text = _without_comments(text)
    text = _TAG.sub("", _LINE_END.sub("\n", text))
    lines = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", lines).strip()


def _without_comments(text: str) -> str:
    """Not by a regular expression: every `<!--` that does not end would search the whole rest of the text."""
    kept: list[str] = []
    at = 0
    while (start := text.find("<!--", at)) >= 0 and (end := text.find("-->", start + 4)) >= 0:
        kept.append(text[at:start])
        at = end + 3
    return "".join((*kept, text[at:]))


def scrub_contacts(text: str) -> tuple[str, int]:
    """E-mail addresses and phone numbers (international ones, and nine digits after „tel.“) typed into a free text
    are replaced; returns the text and how many there were."""
    text, emails = _EMAIL.subn(LEFT_OUT, text)
    text, phones = _PHONE.subn(LEFT_OUT, text)
    text, labelled = _LABELLED.subn(rf"\g<1>{LEFT_OUT}", text)
    return text, emails + phones + labelled
