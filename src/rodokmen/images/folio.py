"""Folio or page number -> frame number, estimated from pairs already seen in the book (port of folio.py)."""

import re
from itertools import pairwise

from rodokmen.errors import RodokmenError

_FOLIO = re.compile(r"(\d+)\s*([rv]?)", re.IGNORECASE)

Pair = tuple[int, int]
"""(order of the page in the book, frame number)."""


def folio_order(text: str, *, pagina: bool) -> int:
    """Order of a page in the book: folio n r = 2n, n v = 2n + 1; a page number (pagina) p = p."""
    match = _FOLIO.fullmatch(text.strip())
    if not match or (pagina and match.group(2)):
        raise _unreadable(text, pagina)
    number = int(match.group(1))
    return number if pagina else 2 * number + (match.group(2).lower() == "v")


def is_folio(text: str) -> bool:
    return _FOLIO.fullmatch(text.strip()) is not None


def folio_pairs(items: list[str], *, pagina: bool) -> tuple[list[Pair], list[str]]:
    """Parse `frame=folio` items into pairs sorted by page order, plus warnings to show the user."""
    known: list[tuple[int, int, str]] = []
    for item in items:
        frame, _, folio = item.partition("=")
        if not frame.strip().isdecimal():
            raise _unreadable(item, pagina)
        known.append((folio_order(folio, pagina=pagina), int(frame), folio.strip()))
    if not known:
        raise folio_missing()
    known.sort()
    warnings: list[str] = []
    for (p0, s0, f0), (p1, s1, f1) in pairwise(known):
        if p0 == p1 and s0 != s1:
            raise _two_frames(f"folio {f0}", s0, s1)
        if s1 < s0:
            warnings.append(
                f"POZOR: snímek {s1} ({f1}) je před snímkem {s0} ({f0}) – jiný oddíl s vlastním číslováním, "
                "nebo překlep? Oddíly počítej zvlášť."
            )
    return [(order, frame) for order, frame, _ in known], warnings


def folio_estimate(pairs: list[Pair], target: int) -> tuple[float, str]:
    """(frame, note) for the page order `target`: linear between the nearest known pairs."""
    known = sorted(set(pairs))
    if not known:
        raise folio_missing()
    for (p0, s0), (p1, s1) in pairwise(known):
        if p0 == p1:
            raise _two_frames("jedno folio", s0, s1)
    if len(known) == 1:  # a single point: two pages per frame (the usual double-page book scan)
        order, frame = known[0]
        if order >= 20 and abs(frame - order) <= order / 10:  # frames keep up with the pages, so one page per frame
            return frame + target - order, ("jen jedna dvojice – podle ní počítám s 1 stranou na snímek; přidej druhou")
        return frame + (target - order) / 2, (
            "jen jedna dvojice – počítám se 2 stránkami na snímek (dvoustrana); přidej druhou"
        )
    for (p0, s0), (p1, s1) in pairwise(known):
        if p0 <= target <= p1:
            return s0 + (s1 - s0) * (target - p0) / (p1 - p0), ""
    before = target < known[0][0]
    (p0, s0), (p1, s1) = known[:2] if before else known[-2:]
    edge = known[0][0] if before else known[-1][0]
    note = f"mimo známé body (o {abs(target - edge)} stran) – přidej dvojici blíž"
    return s0 + (s1 - s0) * (target - p0) / (p1 - p0), note


def _unreadable(text: str, pagina: bool) -> RodokmenError:
    hint = " (s --pagina jen čísla stran, bez r/v)" if pagina else ""
    return RodokmenError(
        "usage",
        f"nerozumím „{text}“ – dvojice piš jako snímek=folio (14=5r, 31=13v), hledané folio jako 30r{hint}",
        "Např. rodokmen image folio 14=5r 31=13v 52=24r 9v 20r",
    )


def folio_missing() -> RodokmenError:
    return RodokmenError(
        "usage",
        "potřebuju aspoň jednu dvojici snímek=folio a aspoň jedno hledané folio",
        "Otevři v knize pár snímků, zapiš jejich folia jako dvojice a přidej hledané folio "
        "(rodokmen image folio --help).",
    )


def _two_frames(folio: str, first: int, second: int) -> RodokmenError:
    return RodokmenError(
        "usage",
        f"{folio} je u dvou snímků ({first} a {second}) – oprav dvojice",
        "Oddíly s vlastním číslováním nemíchej – pro každý spusť příkaz zvlášť.",
    )
