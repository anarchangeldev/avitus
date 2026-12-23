"""Splitting of GEDCOM name texts into their parts."""

import re

_NEE = re.compile(r"^(?P<married>[^,]+?)\s*,\s*(?:r|roz)\.\s*(?P<birth>[^,\s][^,]*)$")


def split_nee(text: str) -> tuple[str, str] | None:
    """`Nováková, r.Dvořáková` (also `, r. X`, `, roz.X`) -> (`Nováková`, `Dvořáková`): the married surname and the
    birth one (r. = rozená, née). Anything else, including a missing part or a second comma, is not split."""
    m = _NEE.match(text.strip())
    if m is None:
        return None
    married, birth = m["married"].strip(), m["birth"].strip()
    return (married, birth) if married and birth else None


def split_slashes(raw: str) -> tuple[str | None, str | None]:
    """`Anna /Nováková/` -> (`Anna`, `Nováková`); a name without slashes has neither part."""
    if raw.count("/") < 2:
        return None, None
    before, _, rest = raw.partition("/")
    surname = rest.partition("/")[0].strip()
    return before.strip() or None, surname or None
