"""Scans that wait in a README to be stored (`media add-listed`): the section „Čeká na registraci“.

They stay only on the disk, so each needs a link to the archive. Two ways to write an item of the list:

    - Lhota 03, sn. 46, https://archiv.example/d/12/46: `lhota03_sn046_*`, `lhota03_sn047_a.jpg`

    Adresa snímku je `https://archiv.example/d/ID/SNÍMEK`.
    - **Lhota 03** (12): 46, 47, 50–52

A name of a file says its scan as `_sn046`. In the first way the link may lead to one of the scans
of the item; then each gets the link with its own number.
"""

import re
from collections.abc import Iterator, Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Final

from pydantic import AwareDatetime

from rodokmen.errors import RodokmenError
from rodokmen.git import git_output
from rodokmen.model.base import Frozen
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.ids import Agent, MediaId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.text import ProjectPath, Url
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize
from rodokmen.write.finding import Finding
from rodokmen.write.media import check_new_media, media_draft
from rodokmen.write.media_file import media_facts
from rodokmen.write.resolve import build_entities

_HEADING: Final = re.compile(r"(#+)\s+(.*)")
_TITLE: Final = "ceka na registraci"
_ADDRESS: Final = re.compile(r"https?://[^\s`]*\bID/SNÍMEK\b")
_NUMBERED: Final = re.compile(r"- \*\*(?P<book>[^*]+)\*\* \((?P<id>[^)\s]+)\):(?P<numbers>.*)")
_RANGE: Final = re.compile(r"(\d+)(?:\s*[–-]\s*(\d+))?")
_LINK: Final = re.compile(r"https?://[^\s`]*[^\s`:,.;)]")
_PATTERN: Final = re.compile(r"`([^`]+)`")
_SCAN: Final = re.compile(r"_sn0*(\d+)(?!\d)")
_LAST_NUMBER: Final = re.compile(r"(?<=/)\d+$")


class ListedScan(Frozen):
    path: ProjectPath
    origin: Url
    found: str
    sha256: str
    size: int


class Skipped(Frozen):
    what: str  # a file, or a piece of the list no file belongs to
    why: str


class ListedPlan(Frozen):
    scans: tuple[ListedScan, ...]
    skipped: tuple[Skipped, ...]


class _Item(Frozen):
    """One pattern or number of the list."""

    what: str
    files: tuple[Path, ...]
    link: str | None
    ends_with_scan: bool  # the last number of the link is a scan, not the book
    book: str


def plan_listed(store: Store, readmes: Sequence[Path]) -> ListedPlan:
    """What `store_listed` would store, and what it would leave out and why. Writes nothing."""
    stored = [m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile)]
    by_path, by_content = {m.path: m.id for m in stored}, {m.sha256: m.id for m in stored}
    scans: dict[str, ListedScan] = {}  # by content
    paths: set[str] = set()
    skipped: list[Skipped] = []
    for readme in readmes:
        in_git = _in_git(readme.parent)
        for item in _items(readme):
            if not item.files:
                skipped.append(Skipped(what=f"{readme.parent.name}: {item.what}", why="takový soubor ve složce není"))
            for file in item.files:
                facts = media_facts(store.root, file)
                if facts.path in paths:
                    continue  # two patterns of the list
                paths.add(facts.path)
                old = by_path.get(facts.path) or by_content.get(facts.sha256)
                if old is not None:
                    why = f"už je v databázi jako {old}"
                elif file.name in in_git:
                    why = "je v gitu, zapiš ho přes rodokmen media add"
                elif (same := scans.get(facts.sha256)) is not None:
                    why = f"má stejný obsah jako {same.path}"
                elif item.link is None:
                    why = "v seznamu u něj není odkaz na snímek"
                else:
                    number = _scan_number(file.name)
                    scans[facts.sha256] = ListedScan(
                        path=facts.path,
                        origin=_link_to(item.link, number) if item.ends_with_scan else item.link,
                        found=item.book if number is None else f"{item.book}, sn. {number}",
                        sha256=facts.sha256,
                        size=facts.size,
                    )
                    continue
                skipped.append(Skipped(what=facts.path, why=why))
    return ListedPlan(scans=tuple(scans.values()), skipped=tuple(skipped))


def store_listed(store: Store, plan: ListedPlan, by: Agent, now: AwareDatetime) -> tuple[MediaId, ...]:
    """All of them in one write, or none. They belong to no search: the running one may be about something else."""
    if not plan.scans:
        return ()
    drafts = tuple(
        media_draft(
            store.root,
            Path(scan.path),
            MediaKind.SCAN,
            found=scan.found,
            why=None,
            derived_from=None,
            region=None,
            publish=False,
            origin=scan.origin,
            disk_only=True,
        )
        for scan in plan.scans
    )
    with store.transaction() as tx:
        ids = tuple(tx.new_id(MediaId) for _ in drafts)
        keys = {f"#{n}": id for n, id in enumerate(ids, start=1)}
        entities = build_entities(Finding(drafts=drafts), keys, by, now)
        media = [e for e in entities if isinstance(e, MediaFile)]
        check_new_media(store, media)
        for m in media:
            tx.put(m)
    return ids


# --- the list -----------------------------------------------------------------------------------------------------


def _items(readme: Path) -> Iterator[_Item]:
    files = sorted(p for p in readme.parent.iterdir() if p.is_file() and p.name != readme.name and p.name[0] != ".")
    address: str | None = None
    for line in _section(readme):
        if found := _ADDRESS.search(line):
            address = found[0]
        elif address is not None and (item := _NUMBERED.match(line)):
            book, link = item["book"], address.replace("ID/SNÍMEK", f"{item['id']}/0")
            prefix = normalize(book).replace(" ", "") + "_sn"
            for number in _numbers(item["numbers"]):
                those = tuple(f for f in files if f.name.startswith(prefix) and _scan_number(f.name) == number)
                yield _Item(what=f"{book}, sn. {number}", files=those, link=link, ends_with_scan=True, book=book)
        elif line.startswith("- "):
            link = _LINK.search(line)
            text = line[2 : link.start()] if link else line[2:].partition("`")[0]
            book = re.split(r",\s*sn\.", text)[0].strip(" ,:*") or readme.parent.name
            named = {p: tuple(f for f in files if fnmatchcase(f.name, p)) for p in _PATTERN.findall(line)}
            last = _LAST_NUMBER.search(link[0]) if link else None
            numbers = {_scan_number(f.name) for those in named.values() for f in those}
            to_scan = last is not None and int(last[0]) in numbers
            for pattern, those in named.items():
                url = link[0] if link else None
                yield _Item(what=pattern, files=those, link=url, ends_with_scan=to_scan, book=book)


def _section(readme: Path) -> list[str]:
    """The lines under the heading, up to the next one of the same or a higher level."""
    level, lines = 0, list[str]()
    for line in readme.read_text(encoding="utf-8").splitlines():
        heading = _HEADING.match(line)
        if heading and level and len(heading[1]) <= level:
            level = 0
        if heading and not level and normalize(heading[2]).startswith(_TITLE):
            level = len(heading[1])
        elif level:
            lines.append(line.strip())
    if not lines:
        raise RodokmenError(
            "no_list", f"{readme} nemá oddíl „Čeká na registraci“, nebo je prázdný.", "zadej README se seznamem snímků"
        )
    return lines


def _numbers(text: str) -> Iterator[int]:
    """„46, 47, 50–52, a note“: a piece that is no number is a note."""
    for piece in text.split(","):
        if found := _RANGE.fullmatch(piece.strip()):
            yield from range(int(found[1]), int(found[2] or found[1]) + 1)


def _scan_number(name: str) -> int | None:
    found = _SCAN.search(name)
    return None if found is None else int(found[1])


def _link_to(link: str, number: int | None) -> str:
    return link if number is None else _LAST_NUMBER.sub(str(number), link)


def _in_git(folder: Path) -> frozenset[str]:
    """Names of the files of the folder that git follows; none without git."""
    return frozenset((git_output(folder, "ls-files", "-z") or "").split("\0"))
