"""Which stored record stands for which individual or family of a tree file.

A UID is believed most. `external_ref`, the number in the file, comes second: a program may give the number of one
person to another. So a match by number is checked by the name and the year of birth, a family without a UID is looked
up by its partners first, and a person identified with one of ours is never exchanged for somebody else.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Final, NamedTuple

from rodokmen.exchange.persona_names import NO_NAME, UnregisteredName
from rodokmen.exchange.stored_tree import FORMER_NUMBER, StoredTree, former_number
from rodokmen.exchange.wanted import WantedPersona, WantedRecord
from rodokmen.model.base import evolve
from rodokmen.model.enums import DetailKind, RecordKind, RecordState
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import DateDetail, PersonaDetail, PersonaName
from rodokmen.text_norm import normalize

_STRANGERS: Final = 3  # so many different people at least make a tree another one
_TITLE: Final = re.compile(
    r"(akad|arch|bca?|csc|dis|doc|dr|drsc|icdr|ing|judr|mba|mddr|mga|mgr|mudr|mvdr|paeddr|ph\.?d|pharmdr|phdr|phmr|prof"
    r"|rndr|rsdr|thdr|thlic|thmgr)\.?"
)


class Matches(NamedTuple):
    record_of: Mapping[str, Record]  # xref in the file -> the record of the same person or family
    kept: frozenset[str]  # xrefs of individuals whose number has the record of somebody else, identified: hands off
    renumbered: int  # records found under another number
    by_uid: int  # individuals found by UID, the rest by number
    by_number: int
    compared: int  # individuals found by number who can be told from others (`_Likeness.is_another`)…
    disagreeing: int  # …those who are somebody else…
    disagreeing_dated: int  # …and those of them whose years of birth are known and differ
    uids_gone: bool  # both the stored tree and the file have UIDs of individuals, but none in common
    current: int  # individuals the tree had after the last import…
    lost: int  # …and those of them the file does not have
    families_current: int
    families_lost: int

    @property
    def is_another_tree(self) -> bool:
        """Most people with the same number are others. Where only names tell, more than three quarters have to be:
        half of the women may get their married names. More than half is enough when no UID is there again."""
        if self.by_number <= self.by_uid or self.disagreeing < _STRANGERS:
            return False
        most = self.disagreeing * 2 > self.compared
        dated = self.disagreeing_dated >= _STRANGERS and self.disagreeing_dated * 2 > self.compared
        return dated or (most and self.uids_gone) or self.disagreeing * 4 > self.compared * 3


def match_tree(wanted: Sequence[WantedRecord], stored: StoredTree) -> Matches:
    """Match individuals, then families; UIDs in `wanted` must be unique (`without_ambiguous_uids`)."""
    people = [w for w in wanted if w.kind is RecordKind.FAMILY_TREE_PERSON]
    known = [r for r in stored.records if r.kind is RecordKind.FAMILY_TREE_PERSON]
    by_uid = _by_uid(people, known)
    numbers = _by_number(people, known, by_uid, stored)
    found = by_uid | numbers
    likeness = {w.xref: _compare(stored.principal(numbers[w.xref]), w.personas[0]) for w in people if w.xref in numbers}
    kept = frozenset(
        xref
        for xref, alike in likeness.items()
        if alike.is_same is False and (p := stored.principal(numbers[xref])) is not None and p.id in stored.person_of
    )
    families = _Families(people, {x: r for x, r in found.items() if x not in kept}, stored).match(
        [w for w in wanted if w.kind is RecordKind.FAMILY_TREE_FAMILY],
        [r for r in stored.records if r.kind is RecordKind.FAMILY_TREE_FAMILY],
    )
    record_of = found | families
    matched = {r.id for r in record_of.values()}
    current = [r for r in stored.records if r.state is RecordState.CURRENT]
    lost = [r for r in current if r.id not in matched]
    another = [alike.is_another for alike in likeness.values()]
    return Matches(
        record_of=record_of,
        kept=kept,
        renumbered=sum(r.locator.external_ref not in (None, xref) for xref, r in record_of.items()),
        by_uid=len(by_uid),
        by_number=len(numbers),
        compared=len(another) - another.count(None),
        disagreeing=another.count(True),
        disagreeing_dated=sum(alike.is_another is True and alike.born is False for alike in likeness.values()),
        uids_gone=not by_uid and any(w.uid for w in people) and any(r.locator.external_uid for r in known),
        current=_count(current, RecordKind.FAMILY_TREE_PERSON),
        lost=_count(lost, RecordKind.FAMILY_TREE_PERSON),
        families_current=_count(current, RecordKind.FAMILY_TREE_FAMILY),
        families_lost=_count(lost, RecordKind.FAMILY_TREE_FAMILY),
    )


def _count(records: Iterable[Record], kind: RecordKind) -> int:
    return sum(r.kind is kind for r in records)


def without_ambiguous_uids(wanted: Sequence[WantedRecord]) -> tuple[WantedRecord, ...]:
    """A UID that more records of the file have says nothing."""
    counts = Counter((w.kind, w.uid) for w in wanted)
    return tuple(w if w.uid is None or counts[w.kind, w.uid] == 1 else evolve(w, uid=None) for w in wanted)


# ---------------------------------------------------------------- a number the record gave up


def with_former_number(text: str | None, number: str) -> str:
    mark = f"dřívější číslo ve stromu {number}"
    return f"{text}; {mark}" if text else mark


def without_former_number(text: str) -> str:
    return FORMER_NUMBER.sub("", text)


# ---------------------------------------------------------------- individuals


def _by_uid(new: Sequence[WantedRecord], old: Sequence[Record]) -> dict[str, Record]:
    counts = Counter(r.locator.external_uid for r in old)
    known = {uid: r for r in old if (uid := r.locator.external_uid) is not None and counts[uid] == 1}
    return {w.xref: known[w.uid] for w in new if w.uid is not None and w.uid in known}


def _uids_differ(w: WantedRecord, record: Record) -> bool:
    return w.uid is not None and record.locator.external_uid not in (None, w.uid)


def _by_number(
    new: Sequence[WantedRecord], old: Sequence[Record], found: Mapping[str, Record], stored: StoredTree
) -> dict[str, Record]:
    """The record with the number, or one that had it before when only that one agrees. A number whose record has
    another UID is not believed, provided that UIDs of the tree are stable at all: at least one was found again, some
    programs make new ones each time."""
    taken = {r.id for r in found.values()}
    now: dict[str, Record] = {}
    before: defaultdict[str, list[Record]] = defaultdict(list)
    for r in old:
        if r.id in taken:
            continue
        if r.locator.external_ref is not None:
            now[r.locator.external_ref] = r
        elif (number := former_number(r)) is not None:
            before[number].append(r)
    numbers: dict[str, Record] = {}
    for w in new:
        if w.xref in found:
            continue
        holder = [now[w.xref]] if w.xref in now else []
        options = [r for r in (*holder, *before.get(w.xref, ())) if not (found and _uids_differ(w, r))]
        agreeing = [r for r in options if _compare(stored.principal(r), w.personas[0]).is_same]
        if chosen := agreeing or [r for r in options if r in holder]:
            numbers[w.xref] = chosen[0]
    return numbers


class _Likeness(NamedTuple):
    """What a stored individual and one of the file have in common; None = one of them does not say."""

    name: bool | None  # some whole name, without diacritics, case and academic titles
    given: bool | None  # some given name, whatever the surname is
    born: bool | None  # the year of birth

    @property
    def is_same(self) -> bool | None:
        """For one person. A given name alone is too common to say it."""
        if self.name or self.born:
            return True
        return None if self == (None, None, None) else False

    @property
    def is_another(self) -> bool | None:
        """For telling a whole tree from another one: the given names and the years of birth both differ; without the
        years the whole names do, which many people with a new surname may cause too (see `Matches.is_another_tree`)."""
        if self.born is None:
            return None if self.name is None else not self.name
        if self.born or self.given:
            return False
        return True if self.given is False else None


def _compare(stored: Persona | None, wanted: WantedPersona) -> _Likeness:
    if stored is None:
        return _Likeness(None, None, None)
    return _Likeness(
        name=_overlap(_names(stored.names), _names(wanted.names)),
        given=_overlap(_given_names(stored.names), _given_names(wanted.names)),
        born=_overlap(_birth_years(stored.details), _birth_years(wanted.details)),
    )


def _overlap[T](a: set[T], b: set[T]) -> bool | None:
    return bool(a & b) if a and b else None


def _names(names: Sequence[PersonaName | UnregisteredName]) -> set[str]:
    """Without titles; `ml.` and `st.` stay, they tell a son from his father."""
    words = [normalize(name.original).replace(",", " ").split() for name in names if name.original != NO_NAME]
    return {name for w in words if (name := " ".join(word for word in w if not _TITLE.fullmatch(word)))}


def _given_names(names: Sequence[PersonaName | UnregisteredName]) -> set[str]:
    """Single words, without titles (`Ing.`)."""
    texts = [name.given or _without(name.original, name.surname) for name in names if name.original != NO_NAME]
    return {word for text in texts for word in normalize(text).replace("-", " ").split() if word.isalpha()}


def _without(text: str, surname: str | None) -> str:
    return text.replace(surname, " ") if surname else text


def _birth_years(details: Sequence[PersonaDetail]) -> set[int]:
    dates = [d.value.start for d in details if isinstance(d, DateDetail) and d.kind is DetailKind.BIRTH_DATE]
    return {date.year for date in dates if date is not None}


# ---------------------------------------------------------------- families


class _Score(NamedTuple):
    """The better pair sorts first."""

    others: int  # partners that agree, negative
    disagreeing: int
    not_by_children: bool
    renumbered: bool


class _Families:
    def __init__(self, people: Sequence[WantedRecord], record_of: Mapping[str, Record], stored: StoredTree) -> None:
        """`record_of`: the records of the individuals."""
        self._stored = stored
        self._record_of = record_of
        self._children: defaultdict[str, set[str]] = defaultdict(set)  # parent -> children, xrefs
        for w in people:
            for relation in w.personas[0].relations:
                self._children[relation.to[0]].add(w.xref)

    def match(self, new: Sequence[WantedRecord], old: Sequence[Record]) -> dict[str, Record]:
        """By UID, then the best pairs: the same partners under any number, or the same number unless the partners
        and the children all say no."""
        found = _by_uid(new, old)
        stable = bool(found)
        taken = {r.id for r in found.values()}
        index: defaultdict[tuple[str, str], list[Record]] = defaultdict(list)
        for r in old:
            if r.id not in taken:
                for key in self._stored_keys(r):
                    index[key].append(r)
        pairs: list[tuple[_Score, str, Record]] = []
        for w in new:
            if w.xref in found:
                continue
            for r in {r.id: r for key in self._wanted_keys(w) for r in index.get(key, ())}.values():
                score = None if stable and _uids_differ(w, r) else self._score(w, r)
                if score is not None:
                    pairs.append((score, w.xref, r))
        for _, xref, r in sorted(pairs, key=lambda pair: pair[0]):  # stable: a tie goes by the order in the file
            if xref not in found and r.id not in taken:
                found[xref] = r
                taken.add(r.id)
        return found

    def _stored_keys(self, record: Record) -> set[tuple[str, str]]:
        numbers = (record.locator.external_ref, former_number(record))
        keys = {("number", number) for number in numbers if number is not None}
        for role, persona in self._stored.personas(record.id).items():
            person = self._stored.record_of_partner(persona)
            keys.add((role.value, normalize(persona.names[0].original) if person is None else str(person)))
        return keys

    def _wanted_keys(self, w: WantedRecord) -> set[tuple[str, str]]:
        keys = {("number", w.xref)}
        for p in w.personas:
            keys.add((p.role.value, normalize(p.names[0].original)))
            if (principal := self._principal(p.person)) is not None:
                keys |= {(p.role.value, v) for v in (normalize(principal.names[0].original), str(principal.record))}
        return keys

    def _principal(self, xref: str) -> Persona | None:
        record = self._record_of.get(xref)
        return None if record is None else self._stored.principal(record)

    def _score(self, w: WantedRecord, record: Record) -> _Score | None:
        partners = self._stored.personas(record.id)
        same = [self._is_partner(partners[p.role], p) for p in w.personas if p.role in partners]
        agree, disagree = same.count(True), same.count(False)
        by_children = self._children_say_so(w, tuple(partners.values()))
        same_number = w.xref in (record.locator.external_ref, former_number(record))
        if not (disagree == 0 and agree == max(len(partners), len(w.personas))):
            anybody = any(self._is_partner(s, p) for s in partners.values() for p in w.personas)
            if not (same_number and (anybody or by_children or not same)):
                return None
        return _Score(-agree, disagree, not by_children, not same_number)

    def _is_partner(self, stored: Persona, wanted: WantedPersona) -> bool:
        principal = self._principal(wanted.person)
        if principal is not None and self._stored.are_same(stored, principal):
            return True
        if self._stored.record_of_partner(stored) is not None:
            return False
        identified = principal is not None and {stored.id, principal.id} <= self._stored.person_of.keys()
        return not identified and normalize(stored.names[0].original) == normalize(wanted.names[0].original)

    def _children_say_so(self, w: WantedRecord, partners: Sequence[Persona]) -> bool:
        """Some child of the family had the stored partners as its parents."""
        children = set[str].intersection(*(self._children[p.person] for p in w.personas))
        return any(
            (principal := self._principal(child)) is not None and self._stored.has_parents(principal, partners)
            for child in children
        )
