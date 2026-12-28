"""Common stem of a surname (navrh.md 4.4, plan 2 decision 6).

Literal copy of `zjednodus` from the old project's `db/nastroje/vyskyty.py`, with the same `PREPIS` and
`SAMOHLASKY`: a man and a woman share the stem, a different spelling stays apart. The one addition: a surname
without any Latin letter has its lower-cased text as the stem, otherwise all of them would share an empty one.
"""

import unicodedata

SAMOHLASKY = set("aeiouy")
PREPIS = str.maketrans({"ß": "ss", "ł": "l", "ø": "o", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})


_ENDINGS = ("owa", "owi", "ovi", "owe", "ove", "owj", "ow", "ov")
_ACCENTED = ("ov\u00fdch", "ow\u00fdch", "\u00fdch", "\u00e9")  # without the accent they end names like Krause
_LEAST = 3  # letters of the name itself


def _letters(text: str) -> str:
    s = unicodedata.normalize("NFKD", text.strip().lower().translate(PREPIS))
    return "".join(c for c in s if "a" <= c <= "z")


def surname_stem(text: str) -> str:
    """Procházka/Procházková -> prochazk, Novotný/Novotná -> novotn, Němec/Němcová -> nemc. Only letters a-z
    (foreign letters transcribed, the rest dropped); without them the lower-cased text (Иванов -> иванов), or an
    empty stem when it has no letter at all."""
    s = _letters(text)
    if not s:
        return unicodedata.normalize("NFC", text).strip().lower() if any(c.isalpha() for c in text) else ""
    s = s.replace("cz", "c")
    if len(s) > 5 and s.endswith("ova"):
        s = s[:-3]
    elif len(s) > 3 and s[-1] in "ay" and s[-2] not in SAMOHLASKY:
        s = s[:-1]
    if len(s) > 3 and s[-2] == "e" and s[-1] in "kcl" and s[-3] not in SAMOHLASKY:
        s = s[:-2] + s[-1]
    return s


def stems_without_ending(text: str) -> frozenset[str]:
    """The stem of a surname written with a common ending of a woman, a family or a case (Nowakowa, Novákovi, Novotné)
    that `surname_stem` leaves in it: nowak, novak, novotn. Empty when there is no such ending.

    Only for comparing with stems already known: the stored stems stay as `surname_stem` makes them."""
    letters = _letters(text)
    written = unicodedata.normalize("NFC", text.strip().lower())
    ending = next((e for e in _ACCENTED if written.endswith(e)), None)
    if ending == "\u00e9" and letters.endswith(("ove", "owe")):
        ending = "ove"
    ending = ending or next((e for e in _ENDINGS if letters.endswith(e)), None)
    if ending is None or len(letters) - len(ending) < _LEAST:
        return frozenset()
    return frozenset({surname_stem(letters[: -len(ending)])})
