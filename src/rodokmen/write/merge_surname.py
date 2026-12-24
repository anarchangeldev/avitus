"""Two surnames of the register become one: a family entered twice, or a misread name nothing is left of.

Of the spellings of the removed one only those that some record really has are taken over, so that a misreading does not
become a form of the family. The old ID leads to the kept one."""

from typing import Final, cast

from pydantic import AwareDatetime, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.common import Surname
from rodokmen.model.ids import SurnameId
from rodokmen.model.lists import IdRedirect
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.merge_record import check_texts
from rodokmen.write.redirects import get_exact
from rodokmen.write.renumber import repoint

_NOTE: Final = "sloučeno: totéž příjmení bylo v registru dvakrát"
_OWN: Final = frozenset({"id", "stems", "attribution"})


class MergedSurname(Frozen):
    kept: SurnameId
    removed: SurnameId
    stems: tuple[str, ...]  # taken over, records have them
    lost: dict[str, JsonValue]  # what the removed one said differently
    references: tuple[str, ...]


def merge_surname(store: Store, tx: Transaction, keep: SurnameId, drop: SurnameId, now: AwareDatetime) -> MergedSurname:
    if keep == drop:
        raise RodokmenError("usage", "Zadej dvě různá příjmení.", "rodokmen surname merge PONECHAT ODSTRANIT")
    kept, dropped = _surname(tx, keep), _surname(tx, drop)
    if kept.family and dropped.family and kept.family != dropped.family:
        raise RodokmenError(
            "not_same",
            f"{keep} je rod osoby {kept.family} a {drop} rod osoby {dropped.family}.",
            "jsou-li to dva rody, nech je; jinak nejdřív uprav pole family: rodokmen edit",
        )
    check_texts(store, keep, drop)
    stems = tuple(s for s in _used_stems(store, drop) if s not in kept.stems)
    references = repoint(store, tx, drop, keep)
    if stems:
        tx.put(evolve(kept, stems=(*kept.stems, *stems), attribution=evolve(kept.attribution, changed=now)))
    tx.delete(drop)
    tx.add_redirect(IdRedirect.model_validate({"old": drop, "new": (keep,), "note": _NOTE}))
    return MergedSurname(kept=keep, removed=drop, stems=stems, lost=_lost(kept, dropped), references=references)


def _surname(tx: Transaction, id: SurnameId) -> Surname:
    surname = get_exact(tx, id)
    assert isinstance(surname, Surname)
    return surname


def _used_stems(store: Store, id: SurnameId) -> list[str]:
    rows = store.conn.execute("select distinct stem from persona_name where surname_id = ? order by stem", (id,))
    return [str(r[0]) for r in rows]


def _lost(kept: Surname, dropped: Surname) -> dict[str, JsonValue]:
    old = cast(dict[str, JsonValue], dropped.model_dump(mode="json", exclude_none=True, exclude=set(_OWN)))
    new = kept.model_dump(mode="json", exclude_none=True)
    return {key: value for key, value in old.items() if new.get(key) != value}
