"""Common stem of a surname (navrh.md 4.4, plan 2 decision 6).

Literal copy of `zjednodus` from the old project's `db/nastroje/vyskyty.py`, with the same `PREPIS` and
`SAMOHLASKY`: a man and a woman share the stem, a different spelling stays apart. The one addition: a surname
without any Latin letter has its lower-cased text as the stem, otherwise all of them would share an empty one.
"""

import unicodedata

SAMOHLASKY = set("aeiouy")
PREPIS = str.maketrans({"ß": "ss", "ł": "l", "ø": "o", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "þ": "th", "ı": "i"})


def surname_stem(text: str) -> str:
    """Procházka/Procházková -> prochazk, Novotný/Novotná -> novotn, Němec/Němcová -> nemc. Only letters a-z
    (foreign letters transcribed, the rest dropped); without them the lower-cased text (Иванов -> иванов), or an
    empty stem when it has no letter at all."""
    s = unicodedata.normalize("NFKD", text.strip().lower().translate(PREPIS))
    s = "".join(c for c in s if "a" <= c <= "z")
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
