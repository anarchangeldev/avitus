"""Finds living people named in free texts (plan 6, decisions 5–7), declined and with the surname first too.

The forms of all names are prepared once; a text is then read in one pass over its words, however many people there are.
"""

import functools
import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator
from datetime import date
from enum import StrEnum
from typing import Final, NamedTuple

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Couple, NameFact, Person
from rodokmen.model.config import ProjectConfig
from rodokmen.model.enums import Certainty, FactKind, Sex
from rodokmen.model.ids import EntityId, FactId, PersonId, RelationshipId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.values import PersonName
from rodokmen.rules.kin_words import is_kin_word
from rodokmen.rules.name_claims import Claims
from rodokmen.rules.name_forms import (
    Gender,
    SurnameForm,
    SurnameKind,
    fits,
    fold,
    given_forms,
    surname_bases,
    surname_form,
    surname_forms,
    surname_word,
)
from rodokmen.rules.name_text import WORD, Text, Word, read_text, sentence_at, without_marks
from rodokmen.rules.privacy import LivingLimits, is_private, is_private_in, limits_of, named_partner_may_live
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_PARTICLES: Final = frozenset({"von", "van", "der", "den", "zum", "zur", "roz"})
_REACH: Final = 2  # the other word of a name is the next one, or there is one more between them
_FAR: Final = 3  # … or two more, both with a capital: „Eva Marie Sofie Nováková“
_AND: Final = frozenset({"a", "i"})  # „Jan, Petr a Eva Novákovi“

_YEAR: Final = re.compile(r"(?<!\d)(?:1[5-9]|20)\d\d(?!\d)")
_MONTHS: Final = "ledna|unora|brezna|dubna|kvetna|cervna|cervence|srpna|zari|rijna|listopadu|prosince"
_DAY: Final = re.compile(
    r"(?<!\d)(?:0?[1-9]|[12]\d|3[01])\s?\.\s*"
    rf"(?:(?:0?[1-9]|1[0-2])\s?\.|(?:{_MONTHS})\b)"
    r"(?:\s*(?P<year>(?:1[5-9]|20)\d\d)(?!\d))?"
)
_BARE_PHONE: Final = re.compile(
    r"(?<!\d)[1-9]\d\d[^\S\n]?\d{3}[^\S\n]?\d{3}(?!\d)"
)  # next to a name it needs no „tel.“

type _Name = tuple[str, SurnameForm]


class Hit(Frozen):
    person: PersonId
    start: int
    end: int
    namesake: bool
    """The words may also name somebody who is not private: of the same name, or the grammar allows only them."""


class LoneKind(StrEnum):
    RELATIVE = "relative"  # „babička Eva“, and nobody but the living has the name
    GIVEN = "given"  # „Eva“
    SURNAME = "surname"  # of a private person known by nothing else
    UNKNOWN = "unknown"  # „Evička Nováková“: a surname only the living have, with a word nobody is called


class Lone(NamedTuple):
    """A piece of a name; except for `RELATIVE` only a reader can tell whose it is."""

    text: str  # as written
    kind: LoneKind


class _Named(NamedTuple):
    """One given name with one surname of somebody."""

    person: PersonId
    sex: Sex
    given: str
    surname: SurnameForm
    hidden: bool  # they may be living


class _Pair(NamedTuple):
    given: int  # the indices of the two words
    surname: int
    name: _Name
    gender: Gender
    initial: bool = False  # „E. Nováková“


class _Reading(NamedTuple):
    """A text with the names in it."""

    text: Text
    pairs: list[_Pair]  # whole names, then those with an initial


class NameWatch:
    def __init__(self, private: Iterable[PersonId], names: Collection[_Named], givens: "_Givens", born_from: int,
                 nameless: Iterable[PersonId] = (), surnames: Iterable[SurnameForm] = ()) -> None:  # fmt: skip
        """`names` are of everyone, each given name with each surname; `nameless` are the private people who have none
        of these, `surnames` what some of them are called."""
        self.private: Final = frozenset(private)
        self.nameless: Final = tuple(nameless)  # `find` cannot find them
        self._born_from = born_from
        self._people: dict[_Name, list[tuple[PersonId, Sex]]] = defaultdict(list)
        self._others: dict[_Name, set[Sex]] = defaultdict(set)
        self._givens_of: dict[SurnameForm, set[str]] = defaultdict(set)
        for who in names:
            self._givens_of[who.surname].add(who.given)
            if who.hidden:
                self._people[who.given, who.surname].append((who.person, who.sex))
            else:
                self._others[who.given, who.surname].add(who.sex)
        self._same_names = {(given, surname.text) for given, surname in self._others}
        self._same_initials = {(given[0], surname) for given, surname in self._same_names}
        self._other_surnames = {surname for _, surname in self._same_names}
        self._private_surnames = {surname for _, surname in self._people}
        self._given: dict[str, set[str]] = defaultdict(set)
        for given in {who.given for who in names}:
            for form in given_forms(given):
                self._given[form].add(given)
        self._private_given = _forms_of(givens.private)
        self._other_given = _forms_of(givens.others)
        self._lone_surnames = frozenset(form for surname in surnames for form, _ in surname_forms(surname))
        self._surname: dict[str, dict[SurnameForm, Gender]] = defaultdict(dict)
        self._stems: dict[str, set[SurnameForm]] = defaultdict(set)
        for surname in self._givens_of:
            for base in surname_bases(surname):
                self._stems[base].add(surname)
            for form, gender in surname_forms(surname):
                same = self._surname[form].setdefault(surname, gender) is gender
                if not same:
                    self._surname[form][surname] = Gender.ANY
        self._surnames_of: dict[str, dict[SurnameForm, Gender]] = {}
        # the check of a release asks `find` and `alone` about the same text; to read it is most of the work
        self._read = functools.lru_cache(maxsize=16)(self._read_names)
        self._is_piece = functools.lru_cache(maxsize=1 << 16)(self._is_piece_of_name)

    @classmethod
    def of(
        cls, store: Store, config: ProjectConfig, *, skip_broken: bool = False, today: date | None = None
    ) -> "NameWatch":
        """`skip_broken` is for `check`, which has to survive a damaged database; the website must not skip anybody."""
        limits = limits_of(config, today)
        facts: dict[PersonId, list[NameFact]] = defaultdict(list)
        rows = store.conn.execute(
            "select distinct person, id from fact where kind = ? and negated = 0", (FactKind.NAME.value,)
        ).fetchall()
        for who, id in rows:
            fact = _read(store, NameFact, FactId(str(id)), skip_broken)
            if fact is not None:
                facts[PersonId(str(who))].append(fact)
        private: list[PersonId] = []
        names: list[_Named] = []
        all_givens = _Givens(set(), set())
        nameless: list[PersonId] = []
        lone_surnames: set[SurnameForm] = set()
        for (text,) in store.conn.execute("select distinct id from person").fetchall():
            person = _read(store, Person, PersonId(str(text)), skip_broken)
            if person is None:
                continue
            hidden = _is_private(store, person, limits, skip_broken)
            # a private person is watched under a disproved name too, but it makes nobody a namesake
            used = [f.value.name for f in facts[person.id] if hidden or f.certainty is not Certainty.DISPROVED]
            givens, surnames = _names(person.display_name, used)
            names += [_Named(person.id, person.sex, g, s, hidden) for g in givens for s in surnames]
            (all_givens.private if hidden else all_givens.others).update(givens)
            if hidden:
                private.append(person.id)
                if not (givens and surnames):
                    nameless.append(person.id)
                    lone_surnames |= surnames
        for id, name in _partners_by_name(store, limits, skip_broken):
            givens, surnames = _names(None, [name])
            names += [_Named(id, Sex.U, g, s, hidden=True) for g in givens for s in surnames]
            all_givens.private.update(givens)
        nameless.sort(key=lambda id: id.number)
        return cls(private, names, all_givens, config.privacy_born_from, nameless, lone_surnames)

    def find(self, text: str, claims: Claims | None = None) -> tuple[Hit, ...]:
        """Private people named in `text` outside its marks, in order. A blank line ends a sentence, so a caller who
        joins texts that do not belong together puts one between them. `claims` say which names in `text`, marks and
        all, are of somebody else."""
        plain, _ = without_marks(text)
        return tuple(hit for hit, _ in self._hits(self._read(plain), claims)) if self._may_name(plain) else ()

    def details(self, text: str, claims: Claims | None = None) -> tuple[Hit, ...]:
        """Where `text` names a private person (also by a mark) in one sentence with a year they may have lived in, a
        day and month, an e-mail or a phone. A day of an older year is no detail."""
        plain, marks = without_marks(text)
        if not (marks or self._may_name(plain)):
            return ()
        named = self._read(plain)
        read = named.text
        hits = [
            *self._hits(named, claims),
            *((Hit(person=id, start=start, end=end, namesake=False), sentence_at(read, start))
              for id, start, end in marks if id in self.private),
        ]  # fmt: skip
        telling = {n for n in {n for _, n in hits} if self.tells(plain[slice(*read.sentences[n])])}
        return tuple(sorted((hit for hit, n in hits if n in telling), key=_order))

    def alone(self, text: str) -> tuple[Lone, ...]:
        """Pieces of names that may be of private people outside the marks, each once."""
        plain, _ = without_marks(text)
        if not self._may_name(plain):
            return ()
        words, pairs = self._read(plain)
        givens, surnames = {p.given for p in pairs}, {p.surname for p in pairs}
        found: list[Lone] = []
        for i, word in enumerate(words.words):
            if not word.capital:
                continue
            before = words.words[i - 1] if i and words.words[i - 1].sentence == word.sentence else None
            if word.folded in self._private_given and i not in givens:
                relative = before is not None and is_kin_word(before.folded) and word.folded not in self._other_given
                found.append(Lone(plain[word.start : word.end], LoneKind.RELATIVE if relative else LoneKind.GIVEN))
            elif i in surnames:
                continue
            elif surname_word(word.folded) in self._lone_surnames:
                found.append(Lone(plain[word.start : word.end], LoneKind.SURNAME))
            elif self._only_private(word.folded) and (beside := _unknown_beside(words.words, i)) is not None:
                start, end = min(word.start, beside.start), max(word.end, beside.end)
                found.append(Lone(plain[start:end], LoneKind.UNKNOWN))
        return tuple(dict.fromkeys(found))

    def _only_private(self, folded: str) -> bool:
        """A surname of the living that nobody else has, „Nováková“ and „Novák“ apart."""
        found = {
            s.text
            for s, gender in self._surnames(folded).items()
            if s in self._private_surnames and gender is not (Gender.MAN if s.feminine else Gender.WOMAN)
        }
        return bool(found - self._other_surnames)

    def _may_name(self, plain: str) -> bool:
        """Whether any word is a piece of a name at all. Most texts of a release are code; they need no more reading."""
        return any(map(self._is_piece, set(WORD.findall(plain))))

    def _is_piece_of_name(self, word: str) -> bool:
        folded = fold(word)
        return (
            folded in self._given
            or folded in self._private_given
            or surname_word(folded) in self._lone_surnames
            or bool(self._surnames(folded))
        )

    def _read_names(self, plain: str) -> _Reading:
        read = read_text(plain)
        pairs = list(self._pairs(read))
        return _Reading(read, [*pairs, *self._initials(read, {pair.surname for pair in pairs})])

    def _hits(self, named: _Reading, claims: Claims | None = None) -> list[tuple[Hit, int]]:
        """With the number of the sentence. Overlapping finds of one person are one hit, a namesake only if all are."""
        read, pairs = named
        taken = {p.surname for p in pairs if p.given == p.surname - 1}
        # „Jan Novák a Eva“: the surname is Jan's; next to it („Novák Eva“) it may still be the one of Eva
        pairs = [p for p in pairs if not (p.given >= p.surname + _REACH and p.surname in taken)]
        # „Eva Malá Karel Novák“: the surname of Eva is the next one
        own = {p.given for p in pairs if p.surname == p.given + 1}
        pairs = [p for p in pairs if not (p.surname == p.given + _FAR and p.given in own)]
        fitting = {(p.given, p.surname) for p in pairs if not p.initial and self._fits_other(read, p)}
        ends = {surname for given, surname in fitting if given < surname}  # of „given surname“ of the others
        starts = {given for given, surname in fitting if given < surname}
        found: dict[PersonId, list[tuple[Hit, int]]] = defaultdict(list)
        for pair in sorted(pairs, key=lambda p: min(p.given, p.surname)):
            given, surname = pair.name
            words = read.words[pair.given], read.words[pair.surname]
            if claims is not None and claims.owner(*((w.start, w.end) for w in words)) is not None:
                continue
            shared = (given, surname.text) in self._same_names or (
                # „Jan Novák, Karel Dvořák“ is not Karel Novák
                pair.surname < pair.given and pair.surname in ends and pair.given in starts
            )
            if pair.initial:
                shared = (given[0], surname.text) in self._same_initials
            for person, sex in self._people.get(pair.name, ()):
                if pair.initial and not _may_be(sex, surname, pair.gender):
                    continue
                namesake = shared or (
                    (pair.given, pair.surname) in fitting
                    and not fits(sex, given, surname, _forms(words), pair.gender)
                )  # fmt: skip
                hit = Hit(
                    person=person,
                    start=min(w.start for w in words),
                    end=max(w.end for w in words),
                    namesake=namesake,
                )
                before = found[person]
                if before and hit.start < before[-1][0].end:
                    last = before.pop()[0]
                    hit = Hit(
                        person=person,
                        start=last.start,
                        end=max(last.end, hit.end),
                        namesake=last.namesake and namesake,
                    )
                before.append((hit, words[0].sentence))
        return sorted((h for hits in found.values() for h in hits), key=lambda h: _order(h[0]))

    def _pairs(self, read: Text) -> Iterator[_Pair]:
        """Every two near words of one sentence that are a given name and a surname of somebody."""
        words = read.words
        for i, word in enumerate(words):
            givens = self._given.get(word.folded)
            if givens is None:
                continue
            for j in range(max(0, i - _FAR), min(len(words), i + _FAR + 1)):
                if j != i and words[j].sentence == word.sentence and _are_near(words, i, j):
                    yield from self._names_of(words, i, j)
        for j, word in enumerate(words):
            if self._surnames(word.folded):
                for i in self._sharing(words, j):
                    yield from self._names_of(words, i, j)

    def _names_of(self, words: list[Word], given_at: int, surname_at: int) -> Iterator[_Pair]:
        for surname, gender in self._surnames(words[surname_at].folded).items():
            for given in self._given.get(words[given_at].folded, ()):
                name = (given, surname)
                if name in self._people or name in self._others:
                    yield _Pair(given_at, surname_at, name, gender)

    def _initials(self, read: Text, named: Collection[int]) -> Iterator[_Pair]:
        """„E. Nováková“, „E. M. Nováková“, „Nováková E.“, unless the surname (its index in `named`) stands with
        a whole name."""
        words = read.words
        for j, word in enumerate(words):
            surnames = self._surnames(word.folded) if word.capital and j not in named else {}
            if not surnames:
                continue
            at = j - 1
            while at >= 0 and words[at].initial and words[at].sentence == word.sentence:
                at -= 1
            whole = at >= 0 and at < j - 1 and words[at].sentence == word.sentence and words[at].folded in self._given
            places = [] if whole else [*range(at + 1, j)]
            if j + 1 < len(words) and words[j + 1].initial and words[j + 1].sentence == word.sentence:
                places.append(j + 1)
            for i in places:
                for surname, gender in surnames.items():
                    for given in self._givens_of[surname]:
                        if given[0] == words[i].folded:
                            yield _Pair(i, j, (given, surname), gender, initial=True)

    def _sharing(self, words: list[Word], surname_at: int) -> Iterator[int]:
        """The given names further before a surname they share: „Jan, Petr a Eva Novákovi“. Another capital word may
        stand among them (a name nobody in the database has), but not a full name: „Jan Novák a Eva Malá“."""
        first = surname_at
        while first > 0 and words[first - 1].sentence == words[surname_at].sentence:
            first -= 1
        at = surname_at - 1
        if at > first and len(words[at].folded) == 1:  # „Eva M. Novákovi“
            at -= 1
        while at >= first and (words[at].capital or words[at].folded in self._given):
            if at < surname_at - _REACH:
                yield at
            while at > first and words[at].folded in self._given and not words[at].listed:
                if words[at - 1].folded not in self._given:
                    break
                at -= 1  # „Jan Karel“
                if at < surname_at - _REACH:
                    yield at
            if words[at].listed:
                at -= 1
            elif at > first and words[at - 1].folded in _AND:
                at -= 2
            else:
                return

    def _surnames(self, folded: str) -> dict[SurnameForm, Gender]:
        known = self._surnames_of.get(folded)
        if known is None:
            word = surname_word(folded)
            known = dict(self._surname.get(word, {}))
            for surname in self._stems.get(surname_stem(word), ()):
                known.setdefault(surname, Gender.WOMAN if word.endswith("ova") else Gender.MAN)
            self._surnames_of[folded] = known
        return known

    def _fits_other(self, read: Text, pair: _Pair) -> bool:
        words = _forms((read.words[pair.given], read.words[pair.surname]))
        return any(fits(sex, *pair.name, words, pair.gender) for sex in self._others.get(pair.name, ()))

    def tells_outside_marks(self, text: str) -> bool:
        """`tells` of a whole text; what a mark gives is not of the living."""
        return self.tells(without_marks(text)[0])

    def has_recent_year(self, text: str) -> bool:
        return any(int(year) >= self._born_from for year in _YEAR.findall(text))

    def tells(self, sentence: str) -> bool:
        """Whether it says a year a private person may have lived in, a day and month, an e-mail or a phone."""
        from rodokmen.gedcom.text import scrub_contacts  # `check` imports this module and has no use for GEDCOM

        if scrub_contacts(sentence)[1] or _BARE_PHONE.search(sentence):
            return True
        if self.has_recent_year(sentence):
            return True
        days = _DAY.finditer(normalize(sentence))
        return any(day["year"] is None or int(day["year"]) >= self._born_from for day in days)


class _Givens(NamedTuple):
    private: set[str]
    others: set[str]


def _forms_of(givens: Iterable[str]) -> frozenset[str]:
    return frozenset(form for given in givens for form in given_forms(given))


def _are_near(words: list[Word], i: int, j: int) -> bool:
    first, last = sorted((i, j))
    if last - first <= _REACH:
        return True
    between = words[first + 1 : last]
    return all(w.capital and not w.is_mark for w in between) and not any(w.listed for w in (*between, words[last]))


def _may_be(sex: Sex, surname: SurnameForm, gender: Gender) -> bool:
    """Whether the form of the surname can be of them: „J. Nováková“ is not Jan."""
    if sex is Sex.M:
        return gender is not Gender.WOMAN or surname.feminine
    return sex is not Sex.F or gender is not Gender.MAN or surname.kind is SurnameKind.SOFT


def _unknown_beside(words: list[Word], i: int) -> Word | None:
    """A word with a capital next to the surname, the one before it first."""
    if i and not words[i].listed and _is_nameful(words[i - 1], words[i]):
        return words[i - 1]
    if i + 1 < len(words) and not words[i + 1].listed and _is_nameful(words[i + 1], words[i]):
        return words[i + 1]
    return None


def _is_nameful(word: Word, surname: Word) -> bool:
    return word.capital and len(word.folded) > 1 and not word.is_mark and word.sentence == surname.sentence


def _partners_by_name(store: Store, limits: LivingLimits, skip_broken: bool) -> Iterator[tuple[PersonId, PersonName]]:
    """Those with no entity of their own; the ID is of the partner who has one."""
    rows = store.conn.execute("select distinct id from entity where kind = ?", (EntityKind.COUPLE.value,)).fetchall()
    for (id,) in rows:
        couple = _read(store, Couple, RelationshipId(str(id)), skip_broken)
        if couple is None or couple.partner_name is None or couple.certainty is Certainty.DISPROVED:
            continue
        if _partner_may_live(store, couple, limits, skip_broken):
            yield couple.partners[0], couple.partner_name


def _read[E: (Person, NameFact, Couple)](store: Store, cls: type[E], id: EntityId, skip_broken: bool) -> E | None:
    try:
        return store.get_as(cls, id)
    except RodokmenError:
        if skip_broken:
            return None
        raise


def _is_private(store: Store, person: Person, limits: LivingLimits, skip_broken: bool) -> bool:
    try:
        return is_private_in(store, person, limits)
    except RodokmenError:
        if skip_broken:  # unknown, so the person is private unless known to be dead
            return is_private(person, (), limits)
        raise


def _partner_may_live(store: Store, couple: Couple, limits: LivingLimits, skip_broken: bool) -> bool:
    try:
        return named_partner_may_live(store, couple, limits)
    except RodokmenError:
        if skip_broken:
            return True
        raise


def _names(shown_name: str | None, names: Iterable[PersonName]) -> tuple[set[str], set[SurnameForm]]:
    """Every given name and every surname of a person: a married name goes with all given names."""
    givens: list[str] = []
    surnames: list[str] = []
    for name in names:
        givens += [name.given or "", *(form.given or "" for form in name.forms)]
        surnames += [name.surname or "", *(form.surname or "" for form in name.forms)]
    shown = WORD.findall(shown_name or "")
    if len(shown) > 1:
        givens += shown[:-1]
        surnames.append(shown[-1])
    elif not givens:
        givens += shown
    given_words = {fold(word) for given in givens for word in WORD.findall(given)}
    surname_words = {word for surname in surnames for word in _surname_words(surname)}
    return {g for g in given_words if len(g) > 1}, {surname_form(word) for word in surname_words}


def _surname_words(surname: str) -> list[str]:
    words = [word for word in WORD.findall(surname) if len(fold(word)) > 1]
    return [word for word in words if len(fold(word)) > 2 and fold(word) not in _PARTICLES] or words


def _forms(words: tuple[Word, Word]) -> tuple[str, str]:
    return words[0].folded, surname_word(words[1].folded)


def _order(hit: Hit) -> tuple[int, int, int]:
    return hit.start, hit.end, hit.person.number
