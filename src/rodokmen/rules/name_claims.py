"""Whose name the words of a text are. The search for the living (`rules.living_names`) sees two words that go together;
this says that the given name is already a part of the whole name of somebody else: „Matyáš Jan Novák“ of 1693 is no
Jan Novák, and „Jan Tichý“ next to the label „Novákovi“ is no Jan Novák either.

Only the given name counts: „Eva a Jan Novákovi“ says Eva Nováková, whoever Jan is.

A name in a text is of somebody old when their whole name stands there, also declined, and nobody else in the database
but the old can be called that or longer; or when the years of that person stand right behind it. A link to their card
(`Mark`) proves the same, if it says exactly their name. Everything unclear stays with the living.
"""

import re
from collections import defaultdict
from collections.abc import Collection, Iterable
from itertools import pairwise
from typing import Final, NamedTuple

from rodokmen.model.enums import Sex
from rodokmen.rules.name_forms import (
    Gender,
    SurnameForm,
    fits,
    fold,
    given_forms,
    surname_bases,
    surname_form,
    surname_forms,
    surname_word,
)
from rodokmen.rules.name_text import Word, read_text
from rodokmen.rules.old_people import Age, FullName, Named
from rodokmen.stem import surname_stem

_DIGITS_BEFORE: Final = re.compile(r"^\d+")
_DIGITS_AFTER: Final = re.compile(r"\d+$")
_DAY: Final = r"(?:\d{1,2}\.\s*){0,2}"
_BEHIND: Final = re.compile(
    rf"[\s(]*(?P<sign>[*†]?)\s*(?:(?:asi|kolem|před|po)\s+)?{_DAY}(?P<first>1[0-9]\d\d|20\d\d)(?!\d)"
    rf"(?:\s*[–-]\s*†?\s*(?:(?:asi|kolem|před|po)\s+)?{_DAY}(?P<second>1[0-9]\d\d|20\d\d)(?!\d))?"
)


type Span = tuple[int, int]


class Mark(NamedTuple):
    """A place in a text that is proved to be a name of `person`, or the label of a family line (None)."""

    start: int
    end: int
    person: str | None
    exact: bool = True  # all that is marked is the name; else it is declined or among other words, or only a given one

    @property
    def span(self) -> Span:
        return self.start, self.end


class Claim(NamedTuple):
    start: int
    end: int
    person: Named
    longer: bool = False  # than one given name and one surname
    fitting: bool = True  # to the sex of the person; who may live is watched for in any case

    @property
    def span(self) -> Span:
        return self.start, self.end


class Claims(NamedTuple):
    old: tuple[Claim, ...] = ()
    by_mark: tuple[Claim, ...] = ()  # of the old
    marked: tuple[Claim, ...] = ()  # the dead who are not old, by a mark
    loose: tuple[Claim, ...] = ()  # the dead by a mark that is not exact: it says only which of the namesakes is meant
    dated: tuple[Claim, ...] = ()  # the dead of any age, by their years
    labels: tuple[Mark, ...] = ()
    doubtful: tuple[Claim, ...] = ()  # names of the dead that prove nothing here
    living: tuple[Claim, ...] = ()  # whole names of those who live, unless proved to be of somebody else

    def owner(self, given: Span, surname: Span) -> Claim | None:
        """Who else the given name belongs to, so that with this surname it names nobody living. A dead person who is
        not old only next to the label of a line."""
        for claim in self.old:
            # the two words are the whole name: then somebody living is called the same, and only a proof decides
            same = not claim.longer and _within(surname, claim.span)
            if _within(given, claim.span) and (not same or self._proved(claim)):
                return claim
        if any(_within(surname, label.span) for label in self.labels):
            return next((claim for claim in self.marked if _within(given, claim.span)), None)
        return None

    def proves(self, span: Span) -> bool:
        """Whether it is said which of the people of one name is meant: of both the words the span begins and ends
        with."""
        proved = [claim.span for claim in (*self.marked, *self.dated, *self.by_mark, *self.loose)]
        return all(any(start <= at < end for start, end in proved) for at in (span[0], span[1] - 1))

    def _proved(self, claim: Claim) -> bool:
        return any(_within(claim.span, c.span) for c in (*self.dated, *self.by_mark))


def _within(inner: Span, outer: Span) -> bool:
    return outer[0] <= inner[0] and inner[1] <= outer[1]


def _overlap(a: Span, b: Span) -> bool:
    return a[0] < b[1] and b[0] < a[1]


class _Surname(NamedTuple):
    form: SurnameForm
    said: dict[str, Gender]
    bases: frozenset[str]


class _Known(NamedTuple):
    """One name of somebody, word by word."""

    person: Named
    given: tuple[tuple[str, frozenset[str]], ...]  # folded, and its forms
    surname: tuple[_Surname, ...]


class NameOwners:
    def __init__(self, people: Iterable[Named]) -> None:
        self._people: Final = {who.id: who for who in people}
        self._starting: Final[dict[str, list[tuple[_Known, bool]]]] = defaultdict(list)  # is the surname first?
        self._surnames: Final[dict[str, _Surname]] = {}
        for who in self._people.values():
            for name in who.names:
                known = self._read(who, name)
                for form in known.given[0][1]:
                    self._starting[form].append((known, False))
                for form in {*known.surname[0].said, *known.surname[0].bases}:
                    self._starting[form].append((known, True))

    def person(self, id: str) -> Named | None:
        return self._people.get(id)

    def only(self, text: str, id: str) -> Span | None:
        """Where the whole name of that dead person is, if it is there just once."""
        who = self._people.get(id)
        if who is None or who.age is Age.PRIVATE:
            return None
        spans = {c.span for c in self._named(text) if c.person.id == id}
        longest = [span for span in spans if not any(_is_part(span, other) for other in spans)]
        return longest[0] if len(longest) == 1 else None

    def claims(self, text: str, marks: Collection[Mark] = ()) -> Claims:
        found = self._named(text)
        rivals = [c for c in found if c.person.age is not Age.OLD]
        old: list[Claim] = []
        by_mark: list[Claim] = []
        marked: list[Claim] = []
        loose: list[Claim] = []
        dated: list[Claim] = []
        doubtful: list[Claim] = []
        for mark in marks:
            who = self._people.get(mark.person) if mark.person is not None else None
            if who is None or who.age is Age.PRIVATE:
                continue
            # „Jan Tichý“ in the link and „Novák“ behind it may be a living Jan Tichý Novák
            living = [c.span for c in rivals if c.person.age is Age.PRIVATE]
            if any(_overlap(span, mark.span) and not _within(span, mark.span) for span in living):
                continue
            exact = by_mark if who.age is Age.OLD else marked
            (exact if mark.exact else loose).append(Claim(mark.start, mark.end, who))
        for claim in found:
            if claim.person.age is Age.PRIVATE:
                continue
            others = [c for c in rivals if _overlap(c.span, claim.span) and not _is_part(c.span, claim.span)]
            by_years = _says_years(claim.person, text[claim.end :]) and all(_within(c.span, claim.span) for c in others)
            if by_years:
                dated.append(claim)
            if claim.person.age is Age.OLD and (by_years or not others):
                old.append(claim)
            else:
                doubtful.append(claim)
        labels = tuple(mark for mark in marks if mark.person is None)
        taken = [c.span for c in (*old, *by_mark, *marked, *loose, *dated)]
        living = [c for c in rivals if c.person.age is Age.PRIVATE and not any(_within(c.span, t) for t in taken)]
        return Claims(
            old=(*old, *by_mark), by_mark=tuple(by_mark), marked=tuple(marked), loose=tuple(loose),
            dated=tuple(dated), labels=labels, doubtful=tuple(doubtful), living=tuple(living),
        )  # fmt: skip

    def _named(self, text: str) -> list[Claim]:
        """Every whole name in the text, of anybody."""
        words = read_text(text).words
        found: dict[tuple[int, int, str], Claim] = {}
        for i, word in enumerate(words):
            plain = _plain(word, first=True, last=False)
            starting = {plain, surname_word(plain), surname_stem(surname_word(plain))}
            for known, surname_first in (known for form in starting for known in self._starting.get(form, ())):
                there = self._ends(text, words, i, known, surname_first=surname_first)
                if there is None:
                    continue
                end, fitting = there
                start = word.start + _digits(_DIGITS_BEFORE, text[word.start : word.end])
                key = start, end, known.person.id
                if key not in found or (fitting and not found[key].fitting):
                    found[key] = Claim(start, end, known.person, len(known.given) + len(known.surname) > 2, fitting)
        return list(found.values())

    def _ends(self, text: str, words: list[Word], at: int, known: _Known, *, surname_first: bool
              ) -> tuple[int, bool] | None:  # fmt: skip
        """Where the name that begins with the word `at` ends, if all of it is there, and whether it is `fitting`."""
        size = len(known.given) + len(known.surname)
        here = words[at : at + size]
        if len(here) < size or any(text[a.end : b.start].strip() for a, b in pairwise(here)):
            return None
        if any(word.sentence != here[0].sentence for word in here):
            return None
        plain = [_plain(word, first=n == 0, last=n == size - 1) for n, word in enumerate(here)]
        cut = len(known.surname) if surname_first else len(known.given)
        first, second = plain[:cut], plain[cut:]
        given, surname = (second, first) if surname_first else (first, second)
        if not all(word in forms for word, (_, forms) in zip(given, known.given, strict=True)):
            return None
        surname = [surname_word(word) for word in surname]
        whoever = known.person.age is Age.PRIVATE  # is watched for as widely as `living_names` does
        for word, name in zip(surname, known.surname, strict=True):
            if word not in name.said and not (whoever and surname_stem(word) in name.bases):
                return None
        fitting = self._agrees(known, given, surname)
        if not whoever and not fitting:
            return None  # „Jana Nováka“ is no Jana Nováková
        return here[-1].end - _digits(_DIGITS_AFTER, text[here[-1].start : here[-1].end]), fitting

    def _agrees(self, known: _Known, given: list[str], surname: list[str]) -> bool:
        if known.person.sex is Sex.U:
            return True
        last, word = known.surname[-1], surname[-1]
        return all(
            fits(known.person.sex, name, last.form, (said, word), last.said.get(word, Gender.ANY))
            for said, (name, _) in zip(given, known.given, strict=True)
        )

    def _read(self, who: Named, name: FullName) -> _Known:
        given = tuple((word, frozenset({word}) | given_forms(word)) for word in map(fold, name[0]))
        return _Known(who, given, tuple(map(self._surname, name[1])))

    def _surname(self, word: str) -> _Surname:
        if word not in self._surnames:
            form = surname_form(word)
            said: dict[str, Gender] = {}
            for text, gender in surname_forms(form):
                if said.setdefault(text, gender) is not gender:
                    said[text] = Gender.ANY
            said.setdefault(form.text, Gender.ANY)
            self._surnames[word] = _Surname(form, said, surname_bases(form))
        return self._surnames[word]


def _is_part(name: Span, whole: Span) -> bool:
    """A name inside a longer one."""
    return _within(name, whole) and name != whole


def _plain(word: Word, *, first: bool, last: bool) -> str:
    """Without the digits that the page glues to it: „Novák1693“."""
    folded = word.folded
    if first:
        folded = _DIGITS_BEFORE.sub("", folded)
    if last:
        folded = _DIGITS_AFTER.sub("", folded)
    return folded


def _digits(pattern: re.Pattern[str], word: str) -> int:
    found = pattern.search(word)
    return len(found[0]) if found else 0


def _says_years(who: Named, behind: str) -> bool:
    """Whether the years right behind the name are theirs. One year without a sign has to be the one of the birth: the
    year an ancestor died may well be the one a namesake was born."""
    years = _BEHIND.match(behind)
    if years is None:
        return False
    first, second = int(years["first"]), years["second"]
    if second is not None:
        return first in who.births and int(second) in who.deaths
    return first in (who.deaths if years["sign"] == "†" else who.births)
