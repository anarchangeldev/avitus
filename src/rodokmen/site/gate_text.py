"""What the check of the release makes of single texts and files."""

import re
from collections.abc import Collection, Iterable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Final, cast

from rodokmen.gedcom.text import scrub_contacts
from rodokmen.labels import label
from rodokmen.model.base import evolve
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import PersonId
from rodokmen.queries.facts import NO_NAME
from rodokmen.rules.living_names import Hit
from rodokmen.rules.name_text import read_text
from rodokmen.site.exceptions import ExceptionRule, Exceptions
from rodokmen.site.model import Edition, SiteProblem
from rodokmen.site.release import is_release_id
from rodokmen.site.release_text import Block, Known, read_html

_YEAR: Final = re.compile(r"(?<!\d)(?:1[5-9]|20)\d\d(?!\d)")
_DAY: Final = re.compile(
    r"(?<!\d)\d{1,2}\s?\.\s?(?:\d{1,2}\s?\.|(?:led|únor|břez|dub|květ|červ|srp|zář|říj|listopad|prosin)\w*)"
)
_PHONE: Final = re.compile(r"(?<!\d)[1-9]\d\d\s?\d{3}\s?\d{3}(?!\d)")
_ONLY_DATES: Final = re.compile(r"(?:[\W\d_]|\b(?:asi|kolem|před|po|nar|zem)\b)*", re.IGNORECASE)
_OF_WHOM: Final = re.compile(r"[*†✝]|\b(?:nar|zem)\b", re.IGNORECASE)  # a date that needs somebody before it
_NO_DATE: Final = re.compile(r"[–—-]")
FACTS: Final = re.compile(
    rf"(?:{'|'.join(label(k) for k in FactKind if k not in (FactKind.NAME, FactKind.TITLE, FactKind.OTHER))})\b",
    re.IGNORECASE,
)
_PHRASES: Final = (
    "Rodina", "Rodiče", "Otec", "Matka", "zatím neznám[ýá]", "neznám[ýá]", "Partner(?:ka)?", "Manžel(?:ka)?",
    "Děti", "Dítě", "druhý rodič neuveden", "Sourozenci", "Předci", "Rodinné dokumenty", "Rodina, ze které pochází",
    "Jejich rodina", r"Zobrazit ve stromu(?: \(sourozenci, děti, příbuzní\)?)?", "sourozenci, děti, příbuzní",
    "Celý vějíř předků", r"U žijících uvádíme jen jméno a příbuzenství\.?", "To jsem já", "Důvěrné",
    "Přidat fotku, dokument nebo vzkaz", r"Uvidí to jen správce webu\. Co a komu se ukáže, rozhodne on\.",
    r"Co to je\? \(nepovinné\)?", "Fotka nebo dokument", "Vzkaz", "Poslat", "Odeslat", "Jsi .{1,60}\\?",
    "Ano, to jsem já", "Zpět", "nejisté spojení", r"V rodokmenu (?:dvakrát|víckrát)(?: – pedigree collapse)?",
    NO_NAME.strip("()"), "pedigree collapse", "je předkem přes", "i přes", "a přes", r"Barvy = rody\.?",
    "prázdné", "zatím neznáme", "bledší a kurzívou", "pravděpodobné nebo jen z cizího stromu", "čárkovaně",
    r"nejisté spojení – nevíme jistě, že osoba \(a její předci\) patří na toto místo",
)  # fmt: skip
_CARD: Final = re.compile("|".join(_PHRASES))
_NEWS_DAYS: Final = 366


class Allowed:
    """What may stand on a page of one edition though it is a detail. The overview has no exceptions of its own, only
    those of the texts it is made of."""

    def __init__(self, exceptions: Exceptions, excused: Iterable[str], private: frozenset[PersonId],
                 known: Known) -> None:  # fmt: skip
        self._exceptions = exceptions
        blocks = [b for text in excused for b in read_html(text, private, known=known).blocks]
        self._texts = {t for b in blocks for t in (*b.texts, b.marked) if t}

    def __call__(self, text: str, place: tuple[int, int] | None) -> bool:
        """`place` is where in `text` the detail is said; None when that is not in one text."""
        if self._exceptions.allows(Edition.VSE.value, "text", ExceptionRule.DETAIL.value, text):
            return True
        if place is None:
            return False
        for known in self._texts:
            at = text.find(known)
            while at >= 0:
                if at <= place[0] and place[1] <= at + len(known):
                    return True
                at = text.find(known, at + 1)
        return False


def with_count(problem: SiteProblem, files: set[str]) -> SiteProblem:
    more = len(files) - 1
    return problem if not more else evolve(problem, message=f"{problem.message} (a v dalších {more})")


def around(text: str, hit: Hit) -> str:
    return f"„{short(text[max(0, hit.start - 30) : hit.end + 30])}“"


def short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 160 else f"{text[:159]}…"


def tells_when(text: str) -> bool:
    return _YEAR.search(text) is not None or _DAY.search(text) is not None


def tells_only_when(text: str) -> bool:
    return tells_when(text) and _ONLY_DATES.fullmatch(text) is not None


def own_date(rows: Iterable[tuple[Block, ...]], before: Block, date: Block) -> str | None:
    """What a table of entries („day | what | who“) says of the entry `before` is in, when the `date` that follows it
    opens the next entry: the date of its own entry, or a dash. None when the `date` may belong to `before`."""
    if before.row is None or date.row is None or before.row == date.row or before.row[0] != date.row[0]:
        return None
    entries = {cells[0].row: cells for cells in rows if cells}
    entry, following = entries.get(before.row, ()), entries.get(date.row, ())
    if len(entry) < 2 or len(following) < 2 or following[0] is not date or _OF_WHOM.search(date.texts[0]):
        return None
    own = entry[0].texts[0]
    return own if tells_when(own) or _NO_DATE.fullmatch(own) else None


def tells_contact(text: str) -> bool:
    return scrub_contacts(text)[1] > 0 or _PHONE.search(text) is not None


def news_dates(release: str) -> frozenset[str]:
    """The days news may have, as the website writes them: a year back from the release."""
    if not is_release_id(release):
        return frozenset()
    last = date.fromisoformat(release[:8])
    days = [last - timedelta(days=n) for n in range(-1, _NEWS_DAYS)]
    return frozenset(f"{d.day}. {d.month}. {d.year}" for d in days)


def sentences(text: str) -> list[str]:
    return [text[start:end] for start, end in read_text(text).sentences]


def objects(value: object) -> Iterator[dict[str, object]]:
    """Every object of parsed JSON."""
    if isinstance(value, dict):
        fields = cast(dict[str, object], value)
        yield fields
        value = list(fields.values())
    if isinstance(value, list):
        for item in cast(list[object], value):
            yield from objects(item)


def says_only_who(text: str, names: Collection[str]) -> bool:
    """Whether a piece of the card of a living person is one of the headings and phrases of the template or a name:
    anything else could be a detail, „učitelka v Lhotce“."""
    if ":" in text:  # „Otec: zatím neznámý“
        return all(says_only_who(part, names) for part in text.split(":"))
    plain = text.strip(' \n,;:·•–—-→←()„“"|/')
    return not plain or plain in names or _CARD.fullmatch(plain) is not None


def picture_problem(path: Path) -> str | None:
    """A picture has nothing beside the picture (EXIF says where it was taken)."""
    data = path.read_bytes()
    if path.suffix == ".pdf":
        return None if data.startswith(b"%PDF-") else "není PDF"
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return "není obrázek WebP"
    at = 12
    while at + 8 <= len(data):
        if data[at : at + 4] in (b"EXIF", b"XMP "):
            return "obrázek má v sobě EXIF nebo XMP"
        size = int.from_bytes(data[at + 4 : at + 8], "little")
        at += 8 + size + size % 2
    return None
