"""A search of a finished release for what must not be in it: confidential files and notes, and what is known of the
living (docs of the confidential part, chapter 7).

Like the check of the release it trusts nobody who made it: the secrets are read from the files of the database once
more, and they are looked for in the bytes that would go to the server, whatever page, search index, personal file,
list or name of a file they got into. Words are compared, so neither tags, entities nor spaces hide them.

A finding never repeats the secret, only whose it is and where. What anybody may read elsewhere is no secret.
"""

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from datetime import date
from enum import Enum, auto
from pathlib import Path
from typing import Final, NamedTuple, cast

from pydantic import TypeAdapter

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import AttributeFact, AttributeValue, Couple, EventFact, Fact, NameFact
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Restriction
from rodokmen.model.family import Note
from rodokmen.model.ids import MediaId, PersonId
from rodokmen.model.text import replace_marks
from rodokmen.model.values import PlaceRef
from rodokmen.project import Project
from rodokmen.queries.facts import name_text
from rodokmen.rules.living_names import NameWatch
from rodokmen.rules.privacy import is_withheld, limits_of
from rodokmen.rules.withheld_media import with_cuttings
from rodokmen.site.gate_people import people_of
from rodokmen.site.gate_text import objects, sentences, with_count
from rodokmen.site.media import picture_stems
from rodokmen.site.model import SiteProblem
from rodokmen.site.release import CONFIDENTIAL, ReleaseDir
from rodokmen.site.release_text import FileText, Unreadable, read_file

type Words = tuple[str, ...]

_FACT: Final = TypeAdapter[Fact](Fact)
_WORD: Final = re.compile(r"\d+|[^\W\d_]+")
_MARK: Final = " \N{INFORMATION SEPARATOR ONE} "  # in the place of a link, whose words the website chooses
_NAMED: Final = re.compile(r"(?<![a-z0-9])so-\d{4,}|[0-9a-f]{64}")
_CARD: Final = re.compile(r"/osoba/(os-\d+)/|/osobni/[^/]+/(os-\d+)\.json$")
_NEAR: Final = 6  # words between a name and a year that belongs to it
_SHAPE: Final = "<path d>"  # where numbers are only coordinates
_SHA: Final = 64  # letters of a SHA-256
_LONG: Final = 25  # letters of a sentence nobody writes twice by chance
_PICTURES: Final = frozenset({".png", ".webp", ".jpg", ".jpeg", ".gif", ".ico", ".pdf"})  # only a name and content
_MONTHS: Final = (
    "ledna", "února", "března", "dubna", "května", "června",
    "července", "srpna", "září", "října", "listopadu", "prosince",
)  # fmt: skip


class Where(Enum):
    ANYWHERE = auto()
    WHOLE = auto()  # a text that says nothing else, e.g. a short caption
    OWN = auto()  # what the website says of the person
    NAMED = auto()  # OWN, or next to their name
    YEAR = auto()  # OWN, or a few words from their name; many others have the same year


class Secret(NamedTuple):
    id: str  # the entity of the database
    words: Words
    where: Where
    person: PersonId | None = None


class Secrets(NamedTuple):
    texts: tuple[Secret, ...]
    files: Mapping[str, str]  # ID, SHA-256 or the name of the made picture -> ID of the withheld file
    names: Mapping[PersonId, frozenset[Words]]  # of everybody who has a secret of their own


def words(text: str) -> Words:
    """Without case, marks between words and zeros at the start of numbers: „06.10.“ and „6. 10.“ are the same."""
    found = _WORD.findall(unicodedata.normalize("NFC", text).casefold())
    return tuple(w.lstrip("0") or "0" if w.isdecimal() else w for w in found)


# ---------------------------------------------------------------- what is secret


def secrets_of(project: Project, today: date | None = None, *, only_nowhere: bool = False) -> Secrets:
    """What neither edition may say; with `only_nowhere` what not even the confidential part may: marked `privacy`."""
    root = project.root
    private = frozenset[PersonId]() if only_nowhere else people_of(project, today).private

    def is_hidden(entity: Fact | MediaFile | Note) -> bool:
        return entity.restriction is Restriction.PRIVACY if only_nowhere else is_withheld(entity)

    facts = [_FACT.validate_python(f) for f in _records(root, "fact")]
    hidden = [f for f in facts if is_hidden(f) or (f.person in private and not isinstance(f, NameFact))]
    couples = [Couple.model_validate(c) for c in _records(root, "couple")]
    files = {m.id: m for m in (MediaFile.model_validate(m) for m in _records(root, "media"))}
    withheld = with_cuttings(files, [m.id for m in files.values() if is_hidden(m)])
    notes = [Note.model_validate(n) for n in _records(root, "note")]
    closed = [n for n in notes if is_hidden(n) or _only_about(n, private)]

    hidden_ids = {f.id for f in hidden}
    closed_ids = {n.id for n in closed}
    opened = _Open(
        [f for f in facts if f.id not in hidden_ids],
        [c for c in couples if private.isdisjoint(c.partners)],
        [
            *(t for m in files.values() if m.publish and m.id not in withheld for t in (m.caption, m.found) if t),
            *(n.text for n in notes if n.public and n.id not in closed_ids),
        ],
    )
    secrets = [
        *(s for f in hidden for s in _of_fact(f)),
        *(s for c in couples for s in _of_couple(c, private)),
        *(s for id in sorted(withheld) for s in _of_file(files[id])),
        *(s for n in closed for s in _of_text(n.id, n.text)),
    ]
    born_from = limits_of(project.config, today or clock.now().date()).born_from
    kept = tuple(
        s
        for s in dict.fromkeys(secrets)
        if s.words and not opened.says(s) and not (s.person in private and _is_too_old(s, born_from))
    )
    whose = {s.person for s in kept if s.person is not None}
    names: dict[PersonId, set[Words]] = {p: set() for p in whose}
    for f in facts:
        if isinstance(f, NameFact) and f.person in whose and not is_hidden(f):
            name = words(name_text(f.value.name))
            if len(name) > 1:
                names[f.person].add(name)
    return Secrets(kept, _marks_of(files, withheld), {p: frozenset(n) for p, n in names.items()})


def withheld_names(project: Project) -> frozenset[str]:
    """How the files that neither edition may show can be named among its pictures."""
    files = {m.id: m for m in (MediaFile.model_validate(m) for m in _records(project.root, "media"))}
    withheld = with_cuttings(files, [m.id for m in files.values() if is_withheld(m)])
    marks = (mark for mark in _marks_of(files, withheld) if len(mark) == _SHA)
    return frozenset(name for mark in marks for name in (f"{mark}.webp", f"{mark}-900.webp", f"{mark}.pdf"))


def _records(root: Path, kind: str) -> list[object]:
    found: list[object] = []
    for path in sorted((root / "data" / kind).glob("*.json")):
        if path.name.startswith("."):
            continue
        try:
            found.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise RodokmenError(
                "gate_unreadable", f"{path} nejde přečíst: {exc}", "rodokmen check --integrity"
            ) from exc
    return found


def _is_too_old(secret: Secret, born_from: int) -> bool:
    """A year in which nobody living was born: a mistake in the data, and the year of many an ancestor."""
    return secret.where is Where.YEAR and int(secret.words[0]) < born_from


def _only_about(note: Note, private: frozenset[PersonId]) -> bool:
    people = [i for i in note.about if isinstance(i, PersonId)]
    return bool(people) and private.issuperset(people)


def _marks_of(files: Mapping[MediaId, MediaFile], withheld: Iterable[MediaId]) -> dict[str, str]:
    marks: dict[str, str] = {}
    for id in withheld:
        marks |= dict.fromkeys((id, files[id].sha256, *picture_stems(files[id])), str(id))
    return marks


def _of_fact(fact: Fact) -> Iterator[Secret]:
    def own(text: str) -> Secret:
        return Secret(fact.id, words(text), Where.OWN, fact.person)

    yield from _of_text(fact.id, fact.description)
    match fact:
        case NameFact():
            yield own(name_text(fact.value.name))
        case EventFact():
            yield from _of_event(fact.id, fact.person, fact.value.date, fact.value.place)
            yield from _of_text(fact.id, fact.value.cause)
            if fact.value.cause:
                yield own(fact.value.cause)
        case AttributeFact():
            yield from _of_attribute(fact, fact.value)


def _of_attribute(fact: AttributeFact, value: AttributeValue) -> Iterator[Secret]:
    dates = [value.date, *((value.period.start, value.period.end) if value.period else ())]
    for when in dates:
        if isinstance(when, GenDate):
            yield from _of_event(fact.id, fact.person, when, None)
    yield from _of_event(fact.id, fact.person, None, value.place)
    if value.text:
        yield from _of_text(fact.id, value.text)
        yield Secret(fact.id, words(value.text), Where.OWN, fact.person)


def _of_couple(couple: Couple, private: frozenset[PersonId]) -> Iterator[Secret]:
    if private.isdisjoint(couple.partners):
        return
    for event in couple.events:
        yield from _of_text(couple.id, event.description)
        for person in couple.partners:
            yield from _of_event(couple.id, person, event.date, event.place)


def _of_event(id: str, person: PersonId, when: GenDate | None, place: PlaceRef | None) -> Iterator[Secret]:
    for day in _days(when):
        yield from (Secret(id, way, Where.NAMED, person) for way in day)
    for part in (when.start, when.end) if when is not None else ():
        if part is not None:
            yield Secret(id, (str(part.year),), Where.YEAR, person)
    if place is not None and place.house_number:
        yield Secret(id, words(place.house_text()), Where.OWN, person)


def _days(when: GenDate | None) -> Iterator[tuple[Words, ...]]:
    """The very days of a date, each in all the ways it is written."""
    for part in (when.start, when.end) if when is not None else ():
        if isinstance(part, PartialDate) and part.month is not None and part.day is not None:
            day, month, year = str(part.day), str(part.month), str(part.year)
            yield (day, month, year), (day, _MONTHS[part.month - 1], year), (year, month, day)


def _of_file(file: MediaFile) -> Iterator[Secret]:
    for text in (file.caption, file.found, file.why):
        yield from _of_text(file.id, text)
    if file.caption:
        yield Secret(file.id, words(file.caption), Where.WHOLE)


def _of_text(id: str, text: str | None) -> Iterator[Secret]:
    """Its long sentences, also as they are between two links."""
    if not text:
        return
    for sentence in sentences(replace_marks(text, lambda _id, own, _form: own or _MARK)):
        for piece in sentence.split(_MARK):
            if len(piece.strip()) >= _LONG:
                yield Secret(id, words(piece), Where.ANYWHERE)


class _Open:
    """What anybody may read, so it betrays nothing."""

    def __init__(self, facts: Iterable[Fact], couples: Iterable[Couple], texts: Iterable[str]) -> None:
        facts, couples = list(facts), list(couples)
        dates = [f.value.date for f in facts if not isinstance(f, NameFact)]
        dates += [e.date for c in couples for e in c.events]
        self._days = {way for when in dates for day in _days(when) for way in day}
        own = [s for f in facts for s in _of_fact(f)] + [
            s for c in couples for s in _of_couple(c, frozenset(c.partners))
        ]
        self._own = {(s.person, s.words) for s in own if s.where in (Where.OWN, Where.YEAR)}
        said = [*texts, *(f.description for f in facts if f.description)]
        said += [e.description for c in couples for e in c.events if e.description]
        self._whole = {words(t) for t in said}
        self._said = " | ".join(" ".join(words(replace_marks(t, lambda _i, own, _f: own or ""))) for t in said)
        self._said = f" {self._said} "

    def says(self, secret: Secret) -> bool:
        match secret.where:
            case Where.ANYWHERE:
                return f" {' '.join(secret.words)} " in self._said
            case Where.WHOLE:
                return secret.words in self._whole
            case Where.OWN | Where.YEAR:
                return (secret.person, secret.words) in self._own
            case Where.NAMED:
                return secret.words in self._days


# ---------------------------------------------------------------- where it got


def find_leaks(
    release: ReleaseDir, secrets: Secrets, watch: NameWatch | None = None, *, confidential: bool = False
) -> tuple[SiteProblem, ...]:
    """Every secret that is in the release or among the pictures next to it, once, with the number of files. `watch`
    knows the names of the living also declined. The confidential part is searched only when asked, and then alone."""
    return _Search(release, secrets, watch).run(confidential=confidential)


class _Search:
    def __init__(self, release: ReleaseDir, secrets: Secrets, watch: NameWatch | None = None) -> None:
        self._release = release
        self._watch = watch
        self._secrets = secrets
        self._found: dict[tuple[str, str], tuple[SiteProblem, set[str]]] = {}
        self._starts: defaultdict[Words, list[Secret]] = defaultdict(list)
        self._known: dict[str, tuple[tuple[Secret, int], ...]] = {}  # the same menus and lists are on every page
        for secret in secrets.texts:
            self._starts[secret.words[:2]].append(secret)
        self._first = frozenset(start[0] for start in self._starts)

    def run(self, *, confidential: bool) -> tuple[SiteProblem, ...]:
        for path in sorted(self._release.path.rglob("*")):
            name = "/" + path.relative_to(self._release.path).as_posix()
            if path.is_file() and name.startswith(f"/{CONFIDENTIAL}/") is confidential:
                self._file(path, name)
        shared = self._release.media.is_dir() and not confidential
        for path in sorted(self._release.media.iterdir()) if shared else ():
            self._picture(path, f"/media/{path.name}")
        return tuple(with_count(problem, files) for problem, files in self._found.values())

    def _file(self, path: Path, name: str) -> None:
        if path.suffix.lower() in _PICTURES:
            self._picture(path, name)
            return
        self._marks(name, name)
        try:
            read = read_file(path, self._secrets.names)
        except Unreadable as exc:
            self._report(
                "leak_unreadable", name, name, f"{name} nejde prohledat: {exc}", "sestav web znovu, nebo soubor vyřaď"
            )
            return
        self._marks(read.raw, name)
        self._text(name, name, None)
        card = _CARD.search(name)
        owner = PersonId(card[1] or card[2]) if card else None
        for block in read.blocks:
            for text in dict.fromkeys(block.texts) if block.where != _SHAPE else ():
                self._text(name, text, owner, marked=block.marked)
        self._objects(name, read)

    def _picture(self, path: Path, name: str) -> None:
        self._marks(name, name)
        self._marks(hashlib.sha256(path.read_bytes()).hexdigest(), name)

    def _marks(self, text: str, name: str) -> None:
        for mark in set(_NAMED.findall(text)):
            if id := self._secrets.files.get(mark):
                self._leak(id, name)

    def _objects(self, name: str, read: FileText) -> None:
        """An object with the ID of a person says all it says of them."""
        for data in read.data:
            for fields in objects(data):
                id = fields.get("id")
                if isinstance(id, str) and id in self._secrets.names:
                    for text in _strings(fields):
                        self._text(name, text, PersonId(id))

    def _text(self, name: str, text: str, owner: PersonId | None, *, marked: str = "") -> None:
        text = unicodedata.normalize("NFC", text)
        found = self._known.get(text)
        if found is None:
            found = self._known[text] = tuple(self._in(words(text)))
        for secret, at in found:
            if self._counts(secret, text, at, owner, marked):
                self._leak(secret.id, name)

    def _in(self, said: Words) -> Iterator[tuple[Secret, int]]:
        for at, first in enumerate(said):
            if first not in self._first:
                continue
            for start in dict.fromkeys((said[at : at + 2], (first,))):
                for secret in self._starts.get(start, ()):
                    if said[at : at + len(secret.words)] == secret.words:
                        yield secret, at

    def _counts(self, secret: Secret, text: str, at: int, owner: PersonId | None, marked: str) -> bool:
        said = words(text)
        match secret.where:
            case Where.ANYWHERE:
                return True
            case Where.WHOLE:
                return said == secret.words
            case Where.OWN:
                return owner == secret.person
            case Where.NAMED:
                return owner == secret.person or self._names(secret.person, text, marked)
            case Where.YEAR:
                if any(_is_year(w) for w in (*said[max(0, at - 1) : at], *said[at + 1 : at + 2])):
                    return False  # „1912–1975“ is the life of a dead relative
                near = _around(text, at)
                return owner == secret.person or self._names(secret.person, near, "")

    def _names(self, person: PersonId | None, text: str, marked: str) -> bool:
        if person is None:
            return False
        if f"{{{person}" in marked:
            return True
        said = f" {' '.join(words(text))} "
        if any(f" {' '.join(name)} " in said for name in self._secrets.names.get(person, ())):
            return True
        return self._watch is not None and any(hit.person == person for hit in self._watch.find(text))

    def _leak(self, id: str, name: str) -> None:
        self._report(
            "secret_leaked", id, name, f"{name} prozrazuje důvěrný údaj ze záznamu {id}.",
            "nevydávej; oprav, co ho tam dalo, a sestav web znovu (soubor v media/ smaž)",
        )  # fmt: skip

    def _report(self, rule: str, id: str, name: str, message: str, hint: str) -> None:
        problem = SiteProblem(rule=rule, entity=id, field=name, message=message, hint=hint)
        self._found.setdefault((rule, id), (problem, set()))[1].add(name)


def _around(text: str, at: int) -> str:
    """The text a few words before and after the word number `at`."""
    spans = [m.span() for m in _WORD.finditer(text)]
    return text[spans[max(0, at - _NEAR)][0] : spans[min(len(spans) - 1, at + _NEAR)][1]]


def _is_year(word: str) -> bool:
    return len(word) == 4 and word.isdecimal()


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in cast(dict[str, object], value).values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in cast(list[object], value):
            yield from _strings(item)
