"""Names of a tree individual as names of its persona.

The same individual always gives the same names, so a repeated import of the same tree finds nothing to change.
A surname has no register ID yet, `exchange.surnames` finds or plans it.
"""

import re
from typing import Final

from rodokmen.gedcom.names import split_nee
from rodokmen.gedcom.tree import GedName
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.enums import NameKind
from rodokmen.stem import surname_stem

NO_NAME: Final = "(bez jména)"  # stored in projects, must not change


class UnregisteredName(Frozen):
    """A `PersonaName` whose surname has no register ID yet; the surname stands literally in `original` (K2) and has
    a letter, a text like `?` stays only in `original`."""

    original: str
    kind: NameKind = NameKind.BIRTH
    given: str | None = None
    surname: str | None = None


def person_names(names: tuple[GedName, ...]) -> tuple[UnregisteredName, ...]:
    """At least one name. Separate married names (`TYPE married`, Family Tree Builder) come last, whatever their place
    in the file, and give what the same text in `_MARNM` of the birth name would."""
    married = [n for n in names if _is_married(n)]
    found = [form for n in names if n not in married for form in _name_forms(n)]
    if not any(f.kind is NameKind.BIRTH for f in found):
        whole = next((n for n in married if split_nee(_married_text(n))), None)
        if whole is not None:  # `Nováková, r.Dvořáková` is the only place with the birth surname
            married.remove(whole)
            as_birth = evolve(whole, kind=NameKind.BIRTH, surname=_married_text(whole), married=None)
            found = [*_name_forms(as_birth), *found]
    births = tuple(f for f in found if f.kind is NameKind.BIRTH)
    for name in married:
        found.extend(form for form in _married_forms(name, births) if form not in found)
    return tuple(found) or (UnregisteredName(original=NO_NAME),)


def _name_forms(name: GedName) -> list[UnregisteredName]:
    """The name, the other birth surname and the married name. The reader may leave
    `Nováková, r.Dvořáková` whole or split it."""
    surname, married, married_birth = _clean(name.surname), _clean(name.married), None
    if surname and (nee := split_nee(surname)) is not None:
        surname, married = nee[1], married or nee[0]
    if married and (nee := split_nee(married)) is not None:
        married, married_birth = nee
    birth = surname or married_birth
    if married and married_birth and _same_surname(married, birth):
        married = None  # `_MARNM Nováková, r.Nováková`: the married name adds nothing
    kind = NameKind.BIRTH if name.kind is NameKind.MARRIED else name.kind  # see `_is_married`
    forms = _literal(name, kind, birth)
    if married_birth and surname and not _same_surname(married_birth, surname):
        forms.append(_composed(name.given, married_birth, kind))
    if married:
        forms.append(_composed(name.given, married, NameKind.MARRIED))
    return forms


def _is_married(name: GedName) -> bool:
    """Whether it is only a married name. With another surname in `_MARNM` it is the birth name, whatever its type."""
    if name.kind is not NameKind.MARRIED:
        return False
    surname, married = _clean(name.surname), _clean(name.married)
    return surname is None or married is None or _same_surname(_married_part(surname), _married_part(married))


def _married_text(name: GedName) -> str:
    """The surname of a married name, the text with the birth surname (`, r. X`) if there is one."""
    texts = [text for text in (_clean(name.surname), _clean(name.married)) if text]
    return next((text for text in texts if split_nee(text)), texts[0] if texts else "")


def _married_part(text: str) -> str:
    nee = split_nee(text)
    return nee[0] if nee is not None else text


def _married_forms(name: GedName, births: tuple[UnregisteredName, ...]) -> list[UnregisteredName]:
    """What a separate married name adds to the birth names; there is one whenever the text has `, r. X`."""
    text = _married_text(name)
    nee = split_nee(text)
    if nee is None:
        if not text and name.original.strip() in {"", *(f.given for f in births)}:
            return [] if births else _literal(name, NameKind.MARRIED, None)  # beside a birth name it adds nothing
        return _literal(name, NameKind.MARRIED, text or None)
    married, birth = nee
    given = name.given or births[0].given
    known = [f.surname for f in births if f.surname]
    forms: list[UnregisteredName] = []
    if not any(_same_surname(birth, s) for s in known):
        forms.append(_composed(given, birth, NameKind.BIRTH))
    if not any(_same_surname(married, s) for s in known or [birth]):
        forms.append(_composed(given, married, NameKind.MARRIED))
    return forms


def _literal(name: GedName, kind: NameKind, surname: str | None) -> list[UnregisteredName]:
    """The name as written. A surname written there in other letters is taken from there; one that is not there at
    all (`SURN` differs from `NAME`) gets a name of its own, like the married one."""
    original, given = name.original.strip(), name.given
    if surname is not None and not original:
        return [_composed(given, surname, kind)]
    if surname is None or not surname_stem(surname):
        return [UnregisteredName(original=original or NO_NAME, kind=kind, given=given)]
    if surname not in original:
        written = re.search(r"\s+".join(map(re.escape, surname.split())), original, re.IGNORECASE)
        if written is None:
            return [UnregisteredName(original=original, kind=kind, given=given), _composed(given, surname, kind)]
        surname = written[0]
    return [UnregisteredName(original=original, kind=kind, given=given, surname=surname)]


def _composed(given: str | None, surname: str, kind: NameKind) -> UnregisteredName:
    original = " ".join(part for part in (given, surname) if part)
    return UnregisteredName(
        original=original, kind=kind, given=given, surname=surname if surname_stem(surname) else None
    )


def _same_surname(a: str, b: str | None) -> bool:
    return surname_stem(a) == surname_stem(b or "")


def _clean(text: str | None) -> str | None:
    return (text or "").strip() or None
