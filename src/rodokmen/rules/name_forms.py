"""Czech forms of names: which given names and surnames a word of a text may stand for.

Everything here works on folded words (`fold`). The forms are generous: a wrong form costs a false alarm, a missing one
a leak of a living person's name (plan 6, task 4).
"""

import functools
import re
from collections.abc import Iterator, Mapping
from enum import StrEnum
from typing import Final, NamedTuple

from rodokmen.model.enums import Sex
from rodokmen.stem import PREPIS, surname_stem
from rodokmen.text_norm import normalize

_VOWELS: Final = "aeiouy"
_INVISIBLE: Final = re.compile("[\u00ad\u200b-\u200d\u2060\ufeff]")
_SOFTENED: Final = (("ch", "s"), ("k", "c"), ("h", "z"), ("g", "z"))  # Lenka -> Lence, Olga -> Olze
_MOVING_E: Final = re.compile(r"(?<=[^\Waeiouy\d_])e(?=[^\Waeiouy\d_]$)")  # Marek -> Marka

_GIVEN_ENDINGS: Final = ("", *"aeiyou", "ou", "em", "m", "ovi", "om", "um", "ho", "mu")  # „ho“, „mu“: Jiřího, Renému
_FEMININE: Final = ("ova", "ove", "ovou", "ovu")
_PLURAL: Final = ("ovi", "ovych", "ovym", "ovymi")  # „ovi“ is also the dative of a man
_SURNAME_ENDINGS: Final = (
    *("", *"aueiyo", "em", "um", "ech", "uv", "ych", "ym", "ymi", "ho", "eho", "mu", "emu", "m", "ou"),
    *_FEMININE,
    *_PLURAL,
)


class Gender(StrEnum):
    """Whom a form of a surname may name."""

    MAN = "man"
    WOMAN = "woman"
    ANY = "any"  # also a plural, or not known


class SurnameKind(StrEnum):
    NOUN = "noun"  # Novák, Nováková, Procházka
    ADJECTIVE = "adjective"  # Veselý, Veselá
    SOFT = "soft"  # Krejčí


_GENDERS: Final[Mapping[SurnameKind, Mapping[str, Gender]]] = {
    SurnameKind.NOUN: {
        **dict.fromkeys(("", "a", "u", "e", "o", "em", "uv"), Gender.MAN),
        **dict.fromkeys(_FEMININE, Gender.WOMAN),
    },
    SurnameKind.ADJECTIVE: {
        **dict.fromkeys(("y", "eho", "emu", "em"), Gender.MAN),
        **dict.fromkeys(("a", "e", "ou"), Gender.WOMAN),
    },
    SurnameKind.SOFT: dict.fromkeys(("ho", "mu", "m"), Gender.MAN),
}


class SurnameForm(NamedTuple):
    """A surname of somebody, as far as its forms are concerned."""

    text: str  # folded, `cz` as `c`
    kind: SurnameKind
    feminine: bool  # Nováková, Veselá


@functools.lru_cache(maxsize=1 << 16)
def fold(word: str) -> str:
    """Lower case without diacritics, foreign letters transcribed, characters nobody sees left out."""
    return normalize(_INVISIBLE.sub("", word)).translate(PREPIS)


def surname_word(folded: str) -> str:
    """A folded word as surnames are compared: `surname_stem` takes `cz` for `c` too."""
    return folded.replace("cz", "c")


def surname_form(word: str) -> SurnameForm:
    """Of one word of a surname as written."""
    text, last = surname_word(fold(word)), word.lower()[-1:]
    feminine = _is_ova(text) or last == "á"
    if last in ("ý", "á") and not _is_ova(text):
        kind = SurnameKind.ADJECTIVE
    else:
        kind = SurnameKind.SOFT if last == "í" else SurnameKind.NOUN
    return SurnameForm(text=text, kind=kind, feminine=feminine)


def given_forms(name: str) -> frozenset[str]:
    """All forms of a folded given name."""
    bases = {name, _without_vowel(name), _MOVING_E.sub("", name)}
    return frozenset(base + ending for base in _with_softened(bases) for ending in _GIVEN_ENDINGS)


def surname_forms(surname: SurnameForm) -> Iterator[tuple[str, Gender]]:
    """All forms of a surname; one form may come with more genders."""
    genders = _GENDERS[surname.kind]
    for base in surname_bases(surname):
        for ending in _SURNAME_ENDINGS:
            yield base + ending, genders.get(ending, Gender.ANY)


def surname_bases(surname: SurnameForm) -> frozenset[str]:
    """What the forms start with; a word also belongs to the surname when its `surname_stem` is one of them."""
    text = surname.text
    bare = text[:-3] if _is_ova(text) else _without_vowel(text)
    return _with_softened({surname_stem(text), bare})


def fits(sex: Sex, given: str, surname: SurnameForm, words: tuple[str, str], gender: Gender) -> bool:
    """Whether the grammar allows `words` (a form of `given` and one of `surname`, the latter of `gender`) to name a
    person of `sex`: „Jana Nováka“ is a form of Jana + Nováková word by word, but no woman. True in doubt."""
    first, last = words
    if sex is Sex.M:
        undeclined = surname.kind is SurnameKind.SOFT and first != given and last == surname.text  # Jana Krejčí
        return not undeclined and (gender is not Gender.WOMAN or surname.feminine)
    if sex is Sex.F:
        if first == given[:-1] and given[-1] in _VOWELS:  # „Jan“ is not Jana
            return False
        if gender is not Gender.MAN:
            return True
        if surname.feminine:  # „Jana Novák“, as abroad
            return first == given and last[-1] not in _VOWELS and not last.endswith("em")
        return not last.endswith(("ho", "mu"))
    return True


def _is_ova(text: str) -> bool:
    return len(text) > 5 and text.endswith("ova")


def _without_vowel(text: str) -> str:
    return text[:-1] if len(text) > 2 and text[-1] in _VOWELS else text


def _with_softened(bases: set[str]) -> frozenset[str]:
    softened = {
        base.removesuffix(hard) + soft
        for base in bases
        for hard, soft in _SOFTENED
        if base.endswith(hard) and not (hard == "h" and base.endswith("ch"))
    }
    return frozenset(base for base in bases | softened if len(base) > 1)
