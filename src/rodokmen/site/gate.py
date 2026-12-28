"""The check of a finished release: the second lock on the privacy of the living, independent of the first (plan 6,
task 18). It reads only the files as they would go to the server, never `SiteData` nor the code that composed it."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple, cast
from urllib.parse import unquote, urljoin, urlsplit

from rodokmen.model.ids import PersonId
from rodokmen.project import Project
from rodokmen.rules.living_names import Hit, Lone, LoneKind, NameWatch
from rodokmen.rules.name_claims import Claim, Claims, Mark
from rodokmen.rules.name_text import WORD, without_marks
from rodokmen.rules.old_people import Age, Named
from rodokmen.site.exceptions import Exceptions, exception_block
from rodokmen.site.gate_confidential import check_confidential
from rodokmen.site.gate_people import People, people_of
from rodokmen.site.gate_text import (
    FACTS,
    Allowed,
    around,
    news_dates,
    objects,
    own_date,
    picture_problem,
    says_only_who,
    sentences,
    short,
    tells_contact,
    tells_only_when,
    tells_when,
    with_count,
)
from rodokmen.site.leaks import find_leaks, secrets_of
from rodokmen.site.model import ANONYMOUS, Edition, SiteProblem
from rodokmen.site.release import (
    ACCOUNTS,
    CONFIDENTIAL,
    DEFAULT_PERSON,
    MEDIA_NAME,
    PERSONAL,
    ReleaseDir,
    edition_paths,
    is_release_id,
    manifest_name,
)
from rodokmen.site.release_text import Block, FileText, Unreadable, decoded, marked_as, of_id, placed, read_file

OF_OTHERS: Final = (
    "api", "prihlaseni", "registrace", "ceka", "vstup", "ucet", "sprava", "ucet-web", "media", CONFIDENTIAL,
)  # fmt: skip
"""Addresses of the server's own pages (plan 9); no edition may have a file there."""
_LEADS_OUT: Final = ("/ucet/", "/sprava/", "/api/", f"/{CONFIDENTIAL}/")
_FULL_ONLY: Final = ("vyzkum", "pomozte", "zapis")
_SUFFIXES: Final = frozenset({".html", ".css", ".js", ".json", ".svg", ".woff2", ".wasm", ".pagefind"})
_LEAFLET: Final = frozenset({  # the pictures of the map library itself, version 1.9.4
    "066daca850d8ffbef007af00b06eac0015728dee279c51f3cb6c716df7c42edf",
    "1dbbe9d028e292f36fcba8f8b3a28d5e8932754fc2215b9ac69e4cdecf5107c6",
    "00179c4c1ee830d3a108412ae0d294f55776cfeb085c60129a39aa6fc4ae2528",
    "574c3a5cca85f4114085b6841596d62f00d7c892c7b03f28cbfa301deb1dc437",
    "264f5c640339f042dd729062cfc04c17f8ea0f29882b538e3848ed8f10edb4da",
})  # fmt: skip

_PERSON: Final = re.compile(r"(?<![A-Za-z0-9])os-\d+", re.IGNORECASE)
_RESEARCH_ID: Final = re.compile(r"(?<![A-Za-z0-9])(?:ci|st|hl|uv|so|ot|zt|vy)-\d{4,}")
_FULL_PATH: Final = re.compile(rf"/(?:{'|'.join(_FULL_ONLY)})(?![\w-])(?!/\$\{{)")  # `/zapis/${id}/` is only code
_MEDIA: Final = re.compile(r"/media/(?P<name>[^\"'`\s<>()\\?#,&]*)")
_PICTURE_INSIDE: Final = re.compile(r"data:(?!image/svg)(?:image|video|audio|application)/[\w.+-]+;base64,[\w+/=]{200}")
_CSS_LINK: Final = re.compile(r"url\(\s*[\"']?(?P<link>[^\"')\s]+)")

_ASIDE: Final = frozenset({"header", "nav", "footer", "figure", "svg", "head"})  # not what the page says of its person
_CAPTIONS: Final = (" alt>", " title>", " aria-label>", "caption>")
_NEWS_DAY: Final = re.compile(r"\s*(\d{1,2}\. \d{1,2}\. \d{4})\s")


type _Look = Callable[[str, Claims | None], tuple[Hit, ...]]


class Verdict(NamedTuple):
    problems: tuple[SiteProblem, ...]  # any of them stops the release
    review: tuple[SiteProblem, ...]  # names let through, by the person; they stop nothing


def check_release(
    release: ReleaseDir,
    project: Project,
    watch: NameWatch,
    exceptions: Exceptions | None = None,
    excused: Mapping[Edition, Iterable[str]] | None = None,
    namesakes: Iterable[str] = (),
) -> Verdict:
    """What must stop the release; without `problems` it may go out.

    A name is of a living person unless it is proved to be of somebody born long ago (`rules.name_claims`).

    Who is living is read from the database again, `watch` only knows the names. Only a detail can be let through:
    `namesakes` are texts of the overview somebody read and confirmed that the name in them is of a dead namesake;
    `excused` are texts (HTML) that have an exception as texts of the database, `exceptions` may also hold for a text
    as it stands on a page of the full edition (entity `vse`, field `text`)."""
    people = people_of(project)
    private = people.private | watch.private
    texts = excused or {}
    allowed = {
        Edition.VSE: Allowed(exceptions or Exceptions(), texts.get(Edition.VSE, ()), private, people.known),
        Edition.PREHLED: Allowed(Exceptions(), texts.get(Edition.PREHLED, ()), private, people.known),
    }
    confirmed = Allowed(Exceptions(), namesakes, private, people.known)
    gate = _Gate(release, watch, private, people, allowed, confirmed)
    gate.compare(people.private)
    found = (*gate.run(), *find_leaks(release, secrets_of(project), watch))
    return Verdict((*found, *check_confidential(release, project, private, watch)), gate.review())


class _Gate:
    def __init__(self, release: ReleaseDir, watch: NameWatch, private: frozenset[PersonId],
                 people: People, allowed: Mapping[Edition, Allowed], confirmed: Allowed) -> None:  # fmt: skip
        self._release = release
        self._watch = watch
        self._private = private
        self._partners = people.partners
        self._known = people.known
        self._old_records = people.old_records
        self._owners = people.owners
        self._in_records = _unwatched(people.everybody, watch)
        self._allowed_in = allowed
        self._confirmed = confirmed  # names somebody read
        self._allowed = allowed[Edition.VSE]  # of the edition that is being read
        self._accounts: frozenset[str] = frozenset()
        self._found: dict[tuple[str, str], tuple[SiteProblem, set[str]]] = {}
        self._hits: dict[tuple[str, str, tuple[Mark, ...]], tuple[Hit, ...]] = {}
        self._gone: dict[tuple[str, str, tuple[Mark, ...]], set[tuple[str, str]]] = {}
        self._claims: dict[tuple[str, tuple[Mark, ...]], Claims] = {}
        self._edition_now = Edition.VSE
        self._old: defaultdict[Edition, Counter[tuple[str, str]]] = defaultdict(Counter)  # (the name, whose it is)
        self._noted_old: set[tuple[str, str]] = set()  # in the block that is being read
        self._alone: dict[str, tuple[Lone, ...]] = {}
        self._media: set[str] = set()
        self._news_days = news_dates(release.id)

    def run(self) -> tuple[SiteProblem, ...]:
        self._layout()
        self._read_accounts()
        for edition in Edition:
            self._allowed = self._allowed_in[edition]
            self._edition_now = edition
            self._edition(edition)
            self._personal(edition)
        self._pictures()
        return tuple(with_count(problem, files) for problem, files in self._found.values())

    def review(self) -> tuple[SiteProblem, ...]:
        """How often a name was let through: of somebody old, and in the overview of a dead namesake without a proof."""
        found: list[SiteProblem] = []
        for edition, said in self._old.items():
            if not said:
                continue
            names = _by_person(said)
            message = f"{names.total()}× jméno předka staršího 100 let, které připomíná žijící osobu: {_counts(names)}."
            hint = "nic, jen pro kontrolu: předek je určený celým jménem, roky nebo odkazem na kartu"
            found.append(SiteProblem(rule="old_name", entity=edition.value, field="", message=message, hint=hint))
        return tuple(found)

    def compare(self, private: frozenset[PersonId]) -> None:
        """Whom the database makes living must be living for the composer too."""
        for id in sorted(private - self._watch.private):
            self._say("living_missed", id, "", f"{id} je podle databáze žijící, skládání webu o tom neví.", _COMPOSER)

    def _say(self, rule: str, file: str, field: str, message: str, hint: str) -> None:
        """The same thing on many pages (a footer) is one finding."""
        problem = SiteProblem(rule=rule, entity=file, field=field, message=message, hint=hint)
        self._found.setdefault((rule, message), (problem, set()))[1].add(file)

    # ------------------------------------------------------------ the folder

    def _layout(self) -> None:
        folder = self._release.path
        if not is_release_id(self._release.id):
            self._say("layout", self._release.id, "", "Vydání nemá jméno podle času (20261222T181800Z).", _REBUILD)
        wanted = {PERSONAL, *(e.value for e in Edition), *(manifest_name(e) for e in Edition)}
        for name in sorted(wanted ^ ({p.name for p in folder.iterdir()} - {CONFIDENTIAL})):  # it has its own check
            what = "chybí" if name in wanted else "nemá co dělat"
            self._say("layout", name, "", f"{name} ve vydání {what}.", _REBUILD)
        for path in folder.rglob("*"):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                self._say("layout", self._name(path), "", f"{self._name(path)} není obyčejný soubor.", _REBUILD)

    def _name(self, path: Path) -> str:
        return path.relative_to(self._release.path).as_posix()

    def _read(self, path: Path) -> FileText | None:
        try:
            return read_file(path, self._private, self._known)
        except Unreadable as exc:
            self._say("unreadable", self._name(path), "", f"{self._name(path)}: {exc}.", _REBUILD)
            return None

    # ------------------------------------------------------------ an edition

    def _edition(self, edition: Edition) -> None:
        folder = self._release.edition(edition)
        paths = edition_paths(folder) if folder.is_dir() else []
        if "/index.html" not in paths or "/404.html" not in paths:
            self._say("layout", edition.value, "", f"Vydání {edition.value} nemá úvod nebo 404.html.", _REBUILD)
        self._manifest(edition, paths)
        known = frozenset(paths)
        for address in paths:
            path = folder / address[1:]
            file = f"{edition.value}{address}"
            top = PurePosixPath(address).parts[1]
            if top in OF_OTHERS:
                self._say("reserved_path", file, "", f"Adresa /{top}/ patří serveru, ne vydání.", _TEMPLATE)
            if not self._suffix(path, file):
                continue
            content = self._read(path)
            if content is None:
                continue
            for where, link in self._links(content, path):
                self._link(file, where, link, address, known)
            if path.suffix == ".pf_fragment":
                content = self._as_on_page(content, folder)
            if edition is Edition.PREHLED:
                self._overview(file, address, content)
            else:
                self._full(file, content)
                self._living_page(file, address, content)
            if _PICTURE_INSIDE.search(content.raw):
                self._say("picture", file, "", f"{file} má v sobě vložený obrázek nebo dokument.", _TEMPLATE)

    def _as_on_page(self, content: FileText, folder: Path) -> FileText:
        """What the search says of a page, with the proofs of names the page has."""
        blocks = content.blocks
        named = any(self._watch.find(b.texts[0]) or self._may_be_in_records(b.texts[0]) for b in blocks)
        if not named or not isinstance(content.data[0], dict):
            return content
        url = cast(dict[str, object], content.data[0]).get("url")
        path = folder / str(url).split("#")[0].strip("/") / "index.html"
        if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
            return content
        page = self._read(path)
        return content if page is None else content._replace(blocks=marked_as(page, blocks))

    def _find(self, look: "_Look", text: str, block: Block) -> tuple[Hit, ...]:
        """Names of the living in one reading of a block, without those of the old."""
        marks = placed(block, text)
        key = look.__name__, text, marks
        if key not in self._hits:
            hits = look(text, None)
            left = look(text, self._claims_in(text, marks)) if hits else ()
            stay = {(h.person, h.start, h.end) for h in left}
            gone = [h for h in hits if (h.person, h.start, h.end) not in stay]
            old = self._claims_in(text, marks).old if gone else ()
            self._hits[key] = left
            self._gone[key] = {
                (_NOT_NAME.split(text[c.start : c.end])[0], c.person.id)
                for c in old
                for h in gone
                if c.start < h.end and h.start < c.end
            }
        self._noted_old |= self._gone[key]
        return self._hits[key]

    def _has_namesake(self, text: str, block: Block, hit: Hit) -> bool:
        """Whether somebody dead is called all that stands there; one of their given names is not enough, but nobody
        can say more of an initial."""
        if not hit.namesake or any(len(word) == 1 for word in WORD.findall(text[hit.start : hit.end])):
            return hit.namesake
        claims = self._claims_in(text, placed(block, text))
        dead = (*claims.old, *claims.marked, *claims.loose, *claims.doubtful)
        return any(c.start < hit.end and hit.start < c.end for c in dead)

    def _is_proved(self, text: str, block: Block, hit: Hit) -> bool:
        """Whether the page, or somebody who read the text, says that the dead one of the two namesakes is meant."""
        span = hit.start, hit.end
        return self._claims_in(text, placed(block, text)).proves(span) or self._confirmed(text, span)

    def _count(self) -> None:
        """What was let through in a block, once however many readings it has."""
        self._old[self._edition_now].update(self._noted_old)
        self._noted_old.clear()

    def _why(self, text: str, block: Block, hit: Hit) -> str:
        """Whose name it might be otherwise, and what is missing for that."""
        claims = self._claims_in(text, placed(block, text))
        near = [c for c in (*claims.old, *claims.doubtful) if c.start < hit.end and hit.start < c.end]
        said = dict.fromkeys(f"{text[c.start : c.end]} ({c.person.id}): {_MISSING[c.person.age]}" for c in near)
        return f"; mohl by to být {'; '.join(list(said)[:3])}" if said else ""

    def _by_records(self, block: Block, text: str) -> list[Claim]:
        """The living under a name that only a record has: a married one, which `NameWatch` does not know."""
        if not self._may_be_in_records(text):
            return []
        claims = self._claims_in(text, placed(block, text))
        watched = {h.person for h in self._watch.find(text)}
        found: list[Claim] = []
        for c in claims.living:
            if not c.fitting or c.person.id in watched or (block.whole and c.span != (0, len(text))):
                continue
            is_shared = any(d.span == c.span for d in claims.doubtful)  # the full edition lets a dead namesake through
            if not self._confirmed(text, c.span) and not (is_shared and self._edition_now is Edition.VSE):
                found.append(c)
        return found

    def _may_be_in_records(self, text: str) -> bool:
        return any(given.search(text) and surname.search(text) for given, surname in self._in_records)

    def _claims_in(self, text: str, marks: tuple[Mark, ...]) -> Claims:
        place = text, marks
        if place not in self._claims:
            self._claims[place] = self._owners.claims(without_marks(text)[0], marks)
        return self._claims[place]

    def _manifest(self, edition: Edition, paths: list[str]) -> None:
        name = manifest_name(edition)
        path = self._release.path / name
        if not path.is_file():
            return  # said by the layout
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            self._say("unreadable", name, "", f"{name} nejde přečíst.", _REBUILD)
            return
        if sorted(lines) != paths:
            self._say("layout", name, "", f"{name} neodpovídá souborům vydání.", _REBUILD)
        if edition is Edition.PREHLED:
            for line in lines:  # `/osoba/jan-novak/`
                self._overview_text(name, "cesta", decoded(line))
                self._overview_blocks(name, [Block("cesta", (decoded(line),))])

    def _suffix(self, path: Path, file: str) -> bool:
        if path.suffix in _SUFFIXES or re.fullmatch(r"\.pf_[a-z]+", path.suffix):
            return True
        if path.suffix != ".png" or hashlib.sha256(path.read_bytes()).hexdigest() not in _LEAFLET:
            self._say("unknown_file", file, "", f"{file}: takový soubor na webu nemá co dělat.", _TEMPLATE)
        return False

    # ------------------------------------------------------------ what the overview may not say

    def _overview(self, file: str, address: str, content: FileText) -> None:
        self._overview_text(file, "", content.raw)
        self._overview_text(file, "cesta", address)
        self._overview_blocks(file, content.blocks)
        if not file.endswith(".pf_fragment"):  # the text of a page with its blocks run together
            self._overview_details(file, content)

    def _overview_text(self, file: str, field: str, text: str) -> None:
        for id in sorted({m[0].lower() for m in _PERSON.finditer(text)}):
            if id in self._private or id in self._accounts:
                self._say("living_id", file, field, f"V „přehledu“ je ID žijící osoby {id}.", _COMPOSER)
        for id in sorted({m[0] for m in _RESEARCH_ID.finditer(text)}):
            self._say("full_only", file, field, f"V „přehledu“ je {id}, které patří jen do „vše“.", _COMPOSER)
        if m := _FULL_PATH.search(text):
            self._say("full_only", file, field, f"V „přehledu“ je odkaz {m[0]}, který patří jen do „vše“.", _TEMPLATE)
        if "/media/" in text:
            self._say("full_only", file, field, "V „přehledu“ je odkaz na obrázek nebo dokument.", _COMPOSER)

    def _overview_blocks(self, file: str, blocks: Iterable[Block]) -> None:
        for block in blocks:
            for text in block.texts:
                for hit in self._find(self._watch.find, text, block):
                    if block.whole and (hit.start, hit.end) != (0, len(text)):
                        continue
                    if self._has_namesake(text, block, hit) and self._is_proved(text, block, hit):
                        continue
                    message = f"V „přehledu“ je jméno žijící osoby {hit.person}: {around(text, hit)}"
                    message += self._why(text, block, hit)
                    self._say("living_name", file, block.where, message, _NAME)
                for c in self._by_records(block, text.replace("_", " ") if block.where == "cesta" else text):
                    said = short(text[max(0, c.start - 30) : c.end + 30])
                    message = f"V „přehledu“ je jméno žijící osoby {c.person.id}: „{said}“"
                    self._say("living_name", file, block.where, message, _NAME)
            self._count()
            for text in block.texts:
                if block.whole or "form" in block.region:  # „Napiš, kdo jsi, třeba ‚Jana, dcera Petra‘“
                    continue
                for piece in self._cached(self._alone, self._watch.alone, text):
                    if piece.kind is LoneKind.RELATIVE:
                        message = f"V „přehledu“ je u slova příbuzenství jméno, které má jen žijící: {piece.text}"
                        self._say("given_name", file, block.where, message, _NAME)

    def _overview_details(self, file: str, content: FileText) -> None:
        """„žijící osoba“ with a year or a day: in one sentence, right after it, in one row and in one object."""
        before = ""
        for block in content.blocks:
            text = self._without_news(block.marked or block.texts[-1])
            if block.whole:
                continue
            for sentence in sentences(text) if ANONYMOUS in text else ():
                if ANONYMOUS in sentence and self._watch.tells(sentence):
                    self._anonymous_detail(file, block.where, text, sentence)
            if block.where.startswith("<"):
                continue
            if before.endswith(ANONYMOUS) and tells_only_when(text):
                self._anonymous_detail(file, block.where, f"{before} | {text}")
            before = text
        for row in content.rows:
            cells = [cell.marked for cell in row]
            who = [c for c in cells if ANONYMOUS in c]
            when = [c for c in cells if ANONYMOUS not in c and self._watch.tells(c)]
            if who and when:
                self._anonymous_detail(file, "<tr>", f"{who[0]} | {when[0]}")
        for fields in (f for value in content.data for f in objects(value)):
            texts = [v for v in fields.values() if isinstance(v, str)]
            if ANONYMOUS in texts and (said := [t for t in texts if self._watch.tells(t)]):
                self._anonymous_detail(file, "json", f"{ANONYMOUS}: {', '.join(said)}")

    def _anonymous_detail(self, file: str, where: str, text: str, sentence: str = "") -> None:
        start = text.find(sentence.strip()) if sentence else -1
        if self._allowed(text, (start, start + len(sentence.strip())) if start >= 0 else None):
            return
        message = f"V „přehledu“ je u žijící osoby datum nebo spojení: „{short(sentence or text)}“"
        self._say("living_detail", file, where, message, _DATE)

    # ------------------------------------------------------------ what the full edition may not say

    def _full(self, file: str, content: FileText) -> None:
        self._media |= {m["name"] for m in _MEDIA.finditer(content.raw) if not (file.endswith(".js") and "$" in m[0])}
        if file.endswith(".pf_fragment"):
            return  # the text of a page with its blocks run together: neighbours would look like one sentence
        before: Block | None = None
        for block in content.blocks:
            self._count()
            if block.whole:
                continue
            for text in map(self._without_news, (block.marked,) if block.marked else block.texts):
                for hit in self._find(self._watch.details, text, block):
                    # a dead namesake has dates; texts are checked before, with exceptions
                    if not self._has_namesake(text, block, hit):
                        self._detail(file, block, hit.person, text, hit)
                for c in self._by_records(block, text):
                    if any(text[c.start : c.end] in s and self._watch.tells(s) for s in sentences(text)):
                        self._detail(file, block, c.person.id, text)
            if block.where.startswith("<"):
                continue  # an attribute says nothing about what stands before it
            when = block.texts[0]
            if before is not None and tells_only_when(when):
                when = own_date(content.rows, before, block) or when  # an entry of a table has a date of its own
            if before is not None and tells_only_when(block.texts[0]) and tells_when(when):
                for hit in self._find(self._watch.find, before.texts[-1], before):
                    if not self._has_namesake(before.texts[-1], before, hit):
                        self._detail(file, before, hit.person, f"{before.texts[0]} | {when}")
                for c in self._by_records(before, before.texts[-1]):
                    self._detail(file, before, c.person.id, f"{before.texts[0]} | {when}")
            before = block
        self._count()
        for fields in (f for value in content.data for f in objects(value)):
            self._data(file, fields)

    def _cached[T](self, cache: dict[str, tuple[T, ...]], look: Callable[[str], tuple[T, ...]], text: str
                   ) -> tuple[T, ...]:  # fmt: skip
        found = cache.get(text)
        if found is None:
            found = cache[text] = look(text)
        return found

    def _without_news(self, text: str) -> str:
        """News begin with the day a living person came to the website, at most a year before the release."""
        begin = _NEWS_DAY.match(text)
        return text[begin.end() :] if begin is not None and begin[1] in self._news_days else text

    def _detail(self, file: str, block: Block, person: str, text: str, hit: Hit | None = None) -> None:
        if self._allowed(text, (hit.start, hit.end) if hit is not None else None):
            return
        message = f"U žijící osoby {person} je podrobnost (datum, e-mail nebo telefon): „{short(text)}“"
        if hit is not None:
            message += self._why(text, block, hit)
        self._say("living_detail", file, block.where, message, exception_block("vse", "text", "detail", text))

    def _data(self, file: str, fields: dict[str, object]) -> None:
        """A date next to a living person in the data of a script."""
        texts = [v for v in fields.values() if isinstance(v, str)]
        said = [t for t in texts if tells_only_when(t)]
        if not self._old_records.isdisjoint(str(fields.get(key)) for key in ("id", "record")):
            said = [t for t in said if self._watch.tells(t)]  # the day of the record is of nobody living
        if said:
            named = {t for t in texts if t in self._private}
            blocks = [Block("json", (t,), marks=of_id(fields, t, self._private, self._known)) for t in texts]
            hits = ((b, h) for b in blocks for h in self._find(self._watch.find, b.texts[0], b))
            named |= {h.person for b, h in hits if not self._has_namesake(b.texts[0], b, h)}
            named |= {PersonId(c.person.id) for b in blocks for c in self._by_records(b, b.texts[0])}
            self._count()
            for person in sorted(named):
                self._detail(file, Block("json", ()), person, f"{person}: {', '.join(said)}")

    def _living_page(self, file: str, address: str, content: FileText) -> None:
        """Nothing but the name, the relatives and pictures. Years of the dead relatives are inside their links, and
        those are not in `marked`."""
        parts = PurePosixPath(address).parts
        if len(parts) < 3 or parts[1] != "osoba" or parts[2] not in self._private or not address.endswith(".html"):
            return
        names = {b.texts[0] for b in content.blocks if "h1" in b.region and b.where == "text"} | self._partners
        for block in content.blocks:
            text = block.texts[-1]
            is_caption = "figure" in block.region or block.where.endswith(_CAPTIONS)
            if is_caption and self._watch.tells(text) and not self._allowed(text, (0, len(text))):
                message = f"Popisek na stránce žijící osoby {parts[2]} říká datum nebo spojení: „{short(text)}“"
                self._say("living_page", file, block.where, message, _CAPTION)
            if not block.marked or block.region & _ASIDE:
                continue
            said = tells_when(block.marked) or tells_contact(block.marked) or FACTS.match(block.texts[0])
            rest = block.rest if block.where == "text" else ()  # not the inside of an attribute
            if said or not all(says_only_who(decoded(piece), names) for piece in rest):
                message = f"Stránka žijící osoby {parts[2]} říká víc než jméno a příbuzné: „{short(block.texts[0])}“"
                self._say("living_page", file, block.where, message, _COMPOSER)
        for where, link in content.links:
            if re.match(r"/(?:zapis/|vyzkum/[^/?#])", decoded(link)):
                message = f"Stránka žijící osoby {parts[2]} odkazuje na výzkum ({link})."
                self._say("living_page", file, where, message, _COMPOSER)

    # ------------------------------------------------------------ links and pictures

    def _links(self, content: FileText, path: Path) -> Iterator[tuple[str, str]]:
        yield from content.links
        if path.suffix == ".css":
            yield from (("url()", m["link"]) for m in _CSS_LINK.finditer(path.read_text(encoding="utf-8")))

    def _link(self, file: str, where: str, link: str, address: str, known: frozenset[str]) -> None:
        link = link.strip()
        parts = urlsplit(link)
        if parts.scheme or parts.netloc or not parts.path:
            return
        target = unquote(urlsplit(urljoin(address, link)).path)
        if target.startswith((*_LEADS_OUT, "/media/")):  # pictures are checked together
            return
        if target in known or f"{target.rstrip('/')}/index.html" in known:
            return
        self._say("broken_link", file, where, f"Odkaz {target} nikam nevede.", _TEMPLATE)

    def _pictures(self) -> None:
        for name in sorted(self._media - self._release.prepared):
            self._say("missing_media", f"/media/{name}", "", f"/media/{name} není mezi připravenými soubory.", _REBUILD)
        for name in sorted(self._release.prepared - self._media):
            message = f"{name} je připravený, ale žádná stránka ho neukazuje."
            self._say("orphan_media", f"/media/{name}", "", message, "vypni souboru publish, nebo ho dej na stránku")
        for name in sorted(self._release.prepared):
            path = self._release.media / name
            if MEDIA_NAME.fullmatch(name) is None or not path.is_file() or path.is_symlink():
                self._say("missing_media", f"/media/{name}", "", f"{name} chybí nebo má špatné jméno.", _REBUILD)
            elif problem := picture_problem(path):
                self._say("unreadable", f"/media/{name}", "", f"{name}: {problem}.", _REBUILD)

    # ------------------------------------------------------------ personal files

    def _read_accounts(self) -> None:
        """The one list with the names of the living, for the service. It stands outside both editions."""
        name = f"{PERSONAL}/{ACCOUNTS}"
        path = self._release.path / name
        try:
            value: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._say("unreadable", name, "", f"{name} chybí nebo nejde přečíst.", _REBUILD)
            return
        rows = cast(list[object], value) if isinstance(value, list) else [None]
        ids: list[str] = []
        for row in rows:
            fields = cast(dict[str, object], row) if isinstance(row, dict) else {}
            id, person, relation = fields.get("id"), fields.get("name"), fields.get("relation")
            shaped = set(fields) == {"id", "name", "relation"} and isinstance(relation, str | None)
            if not (shaped and isinstance(id, str) and _PERSON.fullmatch(id) and isinstance(person, str) and person):
                self._say("layout", name, "", f"{name} nemá tvar [{{id, name, relation}}].", _REBUILD)
                return
            if id not in self._private:
                self._say("layout", name, id, f"{id} v {name} není žijící osoba.", _COMPOSER)
            ids.append(id)
        self._accounts = frozenset(ids)
        if len(self._accounts) != len(ids):
            self._say("layout", name, "", f"V {name} je někdo dvakrát.", _COMPOSER)

    def _personal(self, edition: Edition) -> None:
        folder = self._release.personal(edition)
        wanted = {f"{name}.json" for name in (*self._accounts, DEFAULT_PERSON)}
        files = {p.name for p in folder.iterdir()} if folder.is_dir() else set[str]()
        for name in sorted(wanted ^ files):
            what = "chybí" if name in wanted else "přebývá"
            self._say("layout", f"{PERSONAL}/{edition.value}/{name}", "", f"Osobní soubor {name} {what}.", _REBUILD)
        for name in sorted(wanted & files):
            content = self._read(folder / name)
            if content is None:
                continue
            file = f"{PERSONAL}/{edition.value}/{name}"
            fields = cast(dict[str, object], content.data[0]) if isinstance(content.data[0], dict) else {}
            if fields.get("format") != 1 or fields.get("release") != self._release.id:
                self._say("layout", file, "", f"{file} je z jiného vydání nebo má jiný tvar.", _REBUILD)
            if edition is Edition.PREHLED:  # its name has the ID of the viewer, but nobody ever gets the name
                self._overview_text(file, "", content.raw)
                self._overview_blocks(file, content.blocks)
            else:
                self._full(file, content)
        extra = {p.name for p in self._release.path.glob(f"{PERSONAL}/*")} - {ACCOUNTS, *(e.value for e in Edition)}
        for name in sorted(extra):
            self._say("layout", f"{PERSONAL}/{name}", "", f"{PERSONAL}/{name} tu nemá co dělat.", _REBUILD)


def _unwatched(everybody: Iterable[Named], watch: NameWatch) -> list[tuple[re.Pattern[str], re.Pattern[str]]]:
    """How the names begin that the living have and `watch` does not find: most texts need no closer look."""
    living = (name for who in everybody if who.age is Age.PRIVATE for name in who.names)
    names = {(given[0], surname[-1]) for given, surname in living if not watch.find(" ".join((*given, *surname)))}
    return [(_beginning(given), _beginning(surname)) for given, surname in sorted(names)]


def _beginning(name: str) -> re.Pattern[str]:
    return re.compile(re.escape(name[:2]), re.IGNORECASE)  # „Olga“, „Olze“


def _by_person(said: Counter[tuple[str, str]]) -> Counter[tuple[str, str]]:
    """Each once, under the name said the most."""
    of: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for (name, whose), n in said.items():
        of[whose][name] += n
    return Counter({(names.most_common(1)[0][0], whose): names.total() for whose, names in of.items()})


def _counts(names: Counter[tuple[str, str]]) -> str:
    first = names.most_common(_SHOWN)
    more = len(names) - len(first)
    said = ", ".join(f"{name} ({whose}) {n}×" for (name, whose), n in first)
    return f"{said} a dalších {more}" if more else said


_SHOWN: Final = 20
_NOT_NAME: Final = re.compile(r"[\s(]*[*†\d]")  # the years of a link
_MISSING: Final = {
    Age.OLD: "starší 100 let, ale stejně se jmenuje i někdo jiný a chybí odkaz na kartu i souhlasné roky",
    Age.YOUNG: "zemřelý, ale není starší 100 let",
    Age.UNKNOWN: "zemřelý, ale databáze neříká, kdy žil",
}
_REBUILD: Final = "pusť rodokmen web build znovu; když to nepomůže, je chyba v aplikaci"
_TEMPLATE: Final = "chyba v šabloně webu (webapp)"
_COMPOSER: Final = "chyba ve skládání webu (rodokmen.site)"
_CAPTION: Final = "vypusť z popisku obrázku datum, nebo přidej popisku výjimku (pole caption)"
_DATE: Final = "vypusť z textu datum, nebo přidej výjimku textu v databázi"
_NAME: Final = (
    "je-li to žijící, dej místo jména značku {os-…}, nebo ho vypusť; je-li to předek starší 100 let, dej značku na "
    "něj, napiš jeho celé jméno nebo za něj roky, případně mu doplň do databáze datum"
)
