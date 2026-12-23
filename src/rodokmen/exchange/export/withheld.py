"""Finds the names of people an export withholds in its free texts."""

import re
from collections.abc import Iterable, Mapping
from typing import Final

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import NameFact, Person
from rodokmen.model.ids import PersonId
from rodokmen.model.values import PersonName
from rodokmen.queries.facts import name_text
from rodokmen.text_norm import normalize

_WORD: Final = re.compile(r"\w+")


class NameFinder:
    """Looks up runs of words in a set, so the time grows with the text and not with the number of people. Case and
    diacritics do not matter; other grammatical cases of a name are not found."""

    def __init__(self, names: Iterable[str]) -> None:
        self._names = frozenset(words for name in names if (words := _words(name)))
        self._lengths = sorted({len(words) for words in self._names})

    def found_in(self, text: str) -> bool:
        if not self._names:
            return False
        words = _words(text)
        return any(words[i : i + n] in self._names for n in self._lengths for i in range(len(words) - n + 1))


def full_names(people: Iterable[Person], facts: Mapping[PersonId, Iterable[object]]) -> Iterable[str]:
    """The shown name of `people` and „given surname“ of all their name facts, also with the prefix; a surname alone
    (a married name) goes with every given name."""
    for person in people:
        if len(_words(person.display_name or "")) > 1:  # one word („Mlynář“) would be found everywhere
            yield person.display_name or ""
        names = [f.value.name for f in facts.get(person.id, ()) if isinstance(f, NameFact)]
        all_given = [n.given for n in names if n.given]
        for name in names:
            for given in [name.given] if name.given else all_given:
                yield from spellings(evolve(name, given=given))


def spellings(name: PersonName) -> tuple[str, ...]:
    """A full name without and with its prefix; nothing when the given name or the surname is missing, also „?“: the
    other one alone would be found everywhere."""
    known = _words(name.given or "") and _words(name.surname or "")
    return (f"{name.given} {name.surname}", name_text(name)) if known else ()


def _words(text: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(normalize(text)))
