"""One surname in the spelling of several centuries: Worzech and Vořech, Schiedl and Šídl, Hradeyt and Hradejt."""

import re
from typing import Final

from rodokmen.stem import surname_stem

# in this order: the longer groups of letters first
_SOUNDS: Final = tuple(
    (re.compile(written), said)
    for written, said in (
        ("tzsch|tsch|zsch", "c"),
        ("sch", "s"),
        ("tz|cz", "c"),
        ("rz", "r"),
        ("ck", "k"),
        ("ph", "f"),
        ("th|dt", "t"),
        ("w", "v"),
        ("aj|ay|ai|ej|ey|ei", "ei"),
        ("au", "ou"),
        ("ie", "i"),
        ("[yj]", "i"),
        (r"(.)\1+", r"\1"),
    )
)
_LONG_ENOUGH: Final = 5  # one letter of a shorter name makes a different name


def sound_of(surname: str) -> str:
    """What stays of a surname when the spelling is left out; empty for one without a stem."""
    text = surname_stem(surname)
    for written, said in _SOUNDS:
        text = written.sub(said, text)
    return text


def one_letter_apart(a: str, b: str) -> bool:
    """One letter other, added or left out, in names long enough for it to be a slip of the pen or of the eye."""
    if min(len(a), len(b)) < _LONG_ENOUGH or abs(len(a) - len(b)) > 1 or a == b:
        return False
    same = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))
    return a[same + (len(a) >= len(b)) :] == b[same + (len(b) >= len(a)) :]
