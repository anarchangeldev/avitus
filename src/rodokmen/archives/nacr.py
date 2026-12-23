"""National Archive: Prague police registrations 1850-1914 (port of policie_prihlasky.py).

A card has no id of its own: it is the `frame`-th record of a search, and the `volume` of an image request is that
search as `surname[,given[,from[,to]]]` (years of birth; empty parts allowed, e.g. `Novak,,1850`). The same text is
the query of `search`.
"""

import html
import re
import unicodedata
from collections.abc import Mapping

from rodokmen.archives.base import (
    ArchiveContext,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    VolumeHit,
    check_options,
    deliver,
    not_supported,
)
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.net.http import Headers, Response

_BASE = "https://digi.nacr.cz/prihlasky2/"
_RETRIES = 2  # three attempts; the third failure in a row stops the site in the brake
_SHOWN = 20  # without a browser the portal lists only the first ones
_QUERY_HINT = 'Tvar: příjmení[,jméno[,rok od[,rok do]]], např. "Novak,Jan,1850,1870" nebo "Novak,,1850".'
_ROW = re.compile(
    r'record=(\d+)">([^<]*)</a></td>\s*<td class="table_jmeno">([^<]*)</td>\s*<td class="table_rok">([^<]*)<'
)
_PEOPLE = '<div class="seznam_lidi">'
_NOTHING_FOUND = "<div>Nenalezen žádný záznam</div>"  # the whole answer of an empty search, without any count

type Row = tuple[str, str, str, str]
"""A line of the results as the portal writes it: record number, surname, given name, year of birth."""


class _Query(Frozen):
    surname: str
    given: str = ""
    year_from: str = ""
    year_to: str = ""


class _Search(Frozen):
    session: str
    answers: tuple[Response, ...]  # their cookies belong to the following requests
    page: str


class NacrAdapter:
    name = "prihlasky"
    site = "digi.nacr.cz"

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        check_options(options, ())
        page = _search(ctx, _parse_query(query)).page
        if _NOTHING_FOUND in page:
            return SearchResult(hits=(), total=0)
        total = re.search(r"záznamů:\s*(\d+)", page)
        rows = _rows(page)
        if total is None or (int(total.group(1)) and not rows):
            raise _unreadable(
                "unexpected_answer", "Portál nevrátil výsledky hledání – buď nic nenašel, nebo se změnil web."
            )
        count = int(total.group(1))
        notes: list[str] = []
        if len(rows) < count:
            notes.append(f"zobrazeno jen {len(rows)} z {count} – zúži hledání jménem nebo roky narození")
        if unread := max(0, min(count, _SHOWN) - len(rows)):
            notes.append(f"nepřečtené řádky výsledků: {unread} – zkontroluj je na portálu (možná se změnil web)")
        hits = tuple(
            VolumeHit(
                id=record,
                title=html.unescape(f"{surname.strip()} {given.strip()}".strip()),
                years=year.strip() or None,
            )
            for record, surname, given, year in rows
        )
        return SearchResult(hits=hits, total=count, complete=not notes, notes=tuple(notes))

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        not_supported(self, "volume", "Karty najdeš hledáním (search) a stáhneš jako snímek (image).")

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        query = _parse_query(req.volume)
        order = req.frame
        if order < 1:
            raise RodokmenError("usage", "Pořadí karty začíná od 1.", "Použij pořadí z výsledků hledání.")
        search = _search(ctx, query)
        url = f"{_BASE}?session={search.session}&action=image&record={order}"
        card = _get(ctx, url, _cookies(*search.answers))
        picture = re.search(r'src="images/((\d+)-(\d+)\.jpg)"', card.text(), re.I)
        if picture is None:
            raise RodokmenError("card_not_found", f"karta č. {order} nenalezena (je pořadí z tohoto hledání?)")
        # above the listed results there is no row to compare with; the card is still checked against the search
        row = next((row for row in _rows(search.page) if row[0] == str(order)), None)
        people = verify_card(card.text(), order, query.surname, query.given, query.year_from, query.year_to, row)
        name = picture.group(1)
        box, folio = str(int(picture.group(2))), str(int(picture.group(3)))  # the file name pads them with zeros
        scan = ctx.fetcher.get(
            f"{_BASE}images/{name}", headers=_cookies(*search.answers, card), image=True, retries=_RETRIES
        )
        if scan.status != 200 or not scan.body.startswith(b"\xff\xd8"):  # a throttling portal sends a page instead
            raise RodokmenError(
                "no_image",
                f"portál nevrátil obrázek karty (HTTP {scan.status}, přiškrcuje?) – zkus to později, nic se neuložilo",
            )
        return deliver(
            ctx,
            self,
            evolve(req, level=0),  # the portal gives cards only 1000 x 1333 px: halved they cannot be read
            scan.cache_path or scan.body,
            link=_permalink(ctx, box, folio),
            from_cache=scan.from_cache,
            notes=(
                f"Národní archiv, Policejní ředitelství I, konskripce, karton {box}, obraz {folio}",
                f"na kartě: {', '.join(people)} – hledaná osoba je {_marked_person(card.text())}; přesto ověř čtením",
            ),
        )

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        not_supported(self, "link", "Trvalý odkaz na kartu vypíše její stažení (image).")


def verify_card(
    page: str, order: int, surname: str, given: str, year_from: str, year_to: str, row: Row | None
) -> list[str]:
    """A throttling portal may return a card of another search: check the order and the person searched for.

    Returns the people named on the card, or raises `card_mismatch`. `row` is the line of the results with this
    order, None above the listed ones.
    """
    block = re.search(_PEOPLE + r"(.*?</div>)</div>", page, re.S)
    people = [_plain_text(x) for x in re.findall(r"<div>(.*?)</div>", block.group(1) if block else "")]
    person = _marked_person(page)
    number = re.search(r"záznam č\.\s*(\d+)", page)
    errors: list[str] = []
    if not number or number.group(1) != str(order):
        errors.append(f"portál ukazuje záznam č. {number.group(1) if number else '?'}, ne {order}")
    words = _words(person)
    year = re.search(r"\((\d{4})\)\s*$", person)
    if not person:
        errors.append("na kartě není vyznačená hledaná osoba")
    else:
        if not _holds_phrase(surname, words):
            errors.append(f"vyznačená osoba „{person}“ nemá příjmení „{surname}…“")
        if given and not _starts_words(given, words):
            errors.append(f"vyznačená osoba „{person}“ nemá jméno „{given}…“")
        if year and (
            (year_from and int(year.group(1)) < int(year_from)) or (year_to and int(year.group(1)) > int(year_to))
        ):
            errors.append(f"rok narození {year.group(1)} je mimo {year_from}–{year_to}")
        if row and (
            _fold(row[1]) not in _fold(person)
            or (row[3] and row[3] not in person)
            or not all(word in words for word in _words(row[2]))
        ):
            errors.append(f"ve výsledcích je pod č. {order} „{row[1]} {row[2]} ({row[3]})“, na kartě „{person}“")
    if errors:
        raise RodokmenError(
            "card_mismatch",
            "Karta NEODPOVÍDÁ hledání – portál nejspíš přiškrcuje a vrátil cizí kartu. Nic nezapisuj, zkus to "
            "později znovu (celé hledání).\n  "
            + "\n  ".join(errors)
            + (f"\n  na kartě: {', '.join(people)}" if people else ""),
        )
    return people


def _marked_person(page: str) -> str:
    """The person searched for, whom the portal prints in bold; empty when there is none."""
    marked = re.search(_PEOPLE + r".*?<strong>(.*?)</strong>", page, re.S)
    return _plain_text(marked.group(1)) if marked else ""


def _plain_text(markup: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", markup)).strip()


def _unaccented(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _fold(text: str) -> str:
    return _unaccented(text).lower()


def _words(text: str) -> list[str]:
    return re.findall(r"[^\s()]+", _fold(text))


def _holds_phrase(surname: str, words: list[str]) -> bool:
    """A surname of several words stands on the card as a phrase: its words in this order, side by side, the last one
    possibly only begun."""
    parts = _words(surname)
    size = len(parts)
    return any(
        words[i : i + size - 1] == parts[:-1] and words[i + size - 1].startswith(parts[-1])
        for i in range(len(words) - size + 1)
    )


def _starts_words(name: str, words: list[str]) -> bool:
    """Whether every word of the name searched for begins some word on the card."""
    return all(any(word.startswith(part) for word in words) for part in _words(name))


def _parse_query(text: str) -> _Query:
    parts = [_unaccented(part).strip() for part in text.split(",")]
    surname, given, year_from, year_to = [*parts, "", "", ""][:4]
    # a surname of several words needs a comma ("van X,"), so that "Novak Jan" is not silently searched as one
    if (
        len(parts) > 4
        or not surname
        or (len(parts) == 1 and len(surname.split()) > 1)
        or any(c.isdigit() for c in surname + given)
        or not all(re.fullmatch(r"(\d{4})?", year, re.A) for year in (year_from, year_to))
    ):
        raise RodokmenError("usage", f"Hledání {text!r} nejde přečíst.", _QUERY_HINT)
    return _Query(surname=surname, given=given, year_from=year_from, year_to=year_to)


def _search(ctx: ArchiveContext, query: _Query) -> _Search:
    start = ctx.fetcher.get(_BASE, image=False, retries=_RETRIES)
    found = re.search(r"session=([0-9a-f]+)", start.text())
    if start.status != 200 or found is None:
        code = "archive_error" if start.status != 200 else "unexpected_answer"
        raise _unreadable(code, f"nepodařilo se otevřít vyhledávání (změnil se web?, HTTP {start.status})")
    session = found.group(1)
    fields = {
        "prijmeni": query.surname,
        "jmeno": query.given,
        "action": "hledani2",
        "odroku": query.year_from,
        "doroku": query.year_to,
    }
    results = ctx.fetcher.post_form(f"{_BASE}?session={session}", fields, headers=_cookies(start), retries=_RETRIES)
    if results.status != 200:
        raise _unreadable("archive_error", f"Hledání na portálu selhalo (HTTP {results.status}).")
    return _Search(session=session, answers=(start, results), page=results.text())


def _cookies(*responses: Response) -> Headers:
    """The cookies of the answers as a request header: the search lives in the session of the portal."""
    jar: dict[str, str] = {}
    for response in responses:
        for key, value in response.headers:
            if key.lower() == "set-cookie":
                name, _, content = value.split(";")[0].strip().partition("=")
                jar[name] = content
    pairs = [f"{name}={content}" for name, content in jar.items()]
    return (("Cookie", "; ".join(pairs)),) if pairs else ()


def _get(ctx: ArchiveContext, url: str, headers: Headers) -> Response:
    response = ctx.fetcher.get(url, headers=headers, image=False, retries=_RETRIES)
    if response.status != 200:
        raise _unreadable("archive_error", f"Portál kartu nevrátil (HTTP {response.status}).")
    return response


def _rows(page: str) -> list[Row]:
    return [(m[1], m[2], m[3], m[4]) for m in _ROW.finditer(page)]


def _permalink(ctx: ArchiveContext, box: str, folio: str) -> str | None:
    group = ctx.rules.group_for(NacrAdapter.site)
    template = group.rule.permalink if group and group.rule else None
    return None if template is None else template.format(volume=box, frame=folio)


def _unreadable(code: str, message: str) -> RodokmenError:
    return RodokmenError(code, message, "Zkus to později, nebo portál zkontroluj v prohlížeči.")
