"""Surnames of an imported tree: which are in the register already and which the import has to add.

Over the index of a `Store`: a surname is found by its stem, so the
feminine and the masculine form are one entry.
"""

from collections import Counter
from collections.abc import Iterable, Mapping

from rodokmen.model.base import Frozen
from rodokmen.model.ids import SurnameId, id_sort_key
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store


class NewSurname(Frozen):
    """A surname the register does not have yet."""

    key: str  # local key `@pj_<n>`, until the write gives it an ID
    name: str
    stems: tuple[str, ...]


class SurnamePlan(Frozen):
    ref_of: Mapping[str, SurnameId | str]  # written form -> the existing ID, or the key of a new surname
    new: tuple[NewSurname, ...]  # in order of first use


def plan_surnames(store: Store, texts: Iterable[str]) -> SurnamePlan:
    """Find or plan the surname of every written form; pass repeated forms repeatedly, the most frequent one names
    the new surname. A text without any letter (`?`) is no surname and is not in the plan. A stem claimed by two
    surnames belongs to the one with the lowest ID."""
    known: dict[str, SurnameId] = {}
    rows = store.conn.execute("select surname, stem from surname_stem")
    for surname, stem in sorted(((SurnameId(str(s)), str(t)) for s, t in rows), key=lambda row: id_sort_key(row[0])):
        known.setdefault(stem, surname)
    ref_of: dict[str, SurnameId | str] = {}
    forms_of: dict[str, Counter[str]] = {}  # stem of a new surname -> its written forms
    keys: dict[str, str] = {}
    for text in texts:
        stem = surname_stem(text)
        if not stem:
            continue
        if stem in known:
            ref_of[text] = known[stem]
            continue
        ref_of[text] = keys.setdefault(stem, f"@pj_{len(keys) + 1}")
        forms_of.setdefault(stem, Counter())[text] += 1
    new = tuple(NewSurname(key=keys[stem], name=_name(forms), stems=(stem,)) for stem, forms in forms_of.items())
    return SurnamePlan(ref_of=ref_of, new=new)


def _name(forms: Counter[str]) -> str:
    """The most frequent form (the first one on a tie), a masculine one if any was written; as the conversion does, but
    a feminine ending is recognised in capitals too."""
    masculine = [f for f in forms if not f.lower().endswith(("ová", "á"))]
    return max(masculine or forms, key=lambda f: forms[f])
