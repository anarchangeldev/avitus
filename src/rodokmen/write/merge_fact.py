"""Two facts of one person that say the same (rule K17) become one with the evidence of both."""

from typing import cast

from pydantic import AwareDatetime, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact
from rodokmen.model.enums import Certainty
from rodokmen.model.ids import FactId
from rodokmen.model.lists import IdRedirect
from rodokmen.queries.facts import AnyFact, value_key, weakest
from rodokmen.storage.rows import MARK
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.redirects import get_exact
from rodokmen.write.renumber import repoint

_NOTE = "sloučeno: totéž tvrzení bylo zapsané dvakrát"
_OWN = frozenset({"id", "evidence", "attribution", "preferred"})  # joined, or of the fact as an entity


class MergedFact(Frozen):
    kept: FactId
    removed: FactId
    lost: dict[str, JsonValue]  # what the removed fact said differently
    references: tuple[str, ...]


def merge_fact(store: Store, tx: Transaction, keep: FactId, drop: FactId, now: AwareDatetime) -> MergedFact:
    if keep == drop:
        raise RodokmenError("usage", "Zadej dvě různá tvrzení.", "rodokmen fact merge PONECHAT ODSTRANIT")
    kept, dropped = _fact(tx, keep), _fact(tx, drop)
    _check_same(kept, dropped)
    both = sorted(_marking(store, keep) & _marking(store, drop))
    if both:
        raise RodokmenError(
            "names_both",
            f"Obě tvrzení zmiňuje text {', '.join(both)}; po sloučení by tam bylo jedno dvakrát.",
            f"nejdřív ho přepiš bez {drop}: rodokmen edit {both[0]}",
        )
    references = repoint(store, tx, drop, keep)
    tx.delete(drop)
    evidence = tuple(dict.fromkeys((*kept.evidence, *dropped.evidence)))
    preferred = kept.preferred or dropped.preferred
    tx.put(evolve(kept, evidence=evidence, preferred=preferred, attribution=evolve(kept.attribution, changed=now)))
    tx.add_redirect(IdRedirect.model_validate({"old": drop, "new": (keep,), "note": _NOTE}))
    return MergedFact(kept=keep, removed=drop, lost=_lost(kept, dropped), references=references)


def _marking(store: Store, id: FactId) -> set[str]:
    """Whose texts name the fact by a mark."""
    return {str(r[0]) for r in store.conn.execute("select src from ref where dst = ? and field = ?", (id, MARK))}


def _fact(tx: Transaction, id: FactId) -> AnyFact:
    fact = get_exact(tx, id)
    assert isinstance(fact, NameFact | EventFact | AttributeFact)
    return fact


def _check_same(kept: AnyFact, dropped: AnyFact) -> None:
    facts = (kept, dropped)
    same = len({(f.person, f.kind, f.negated, value_key(f)) for f in facts}) == 1
    if not same or Certainty.DISPROVED in {f.certainty for f in facts}:
        raise RodokmenError(
            "not_same",
            f"{kept.id} a {dropped.id} neříkají totéž o téže osobě (nebo je jedno vyvrácené).",
            "rozpor nech zapsaný a vyber: rodokmen prefer tv-…",
        )
    if kept.certainty is not dropped.certainty and weakest(f.certainty for f in facts) is kept.certainty:
        raise RodokmenError(
            "weaker",
            f"{dropped.id} je jistější ({dropped.certainty}) než {kept.id} ({kept.certainty}).",
            f"rodokmen fact merge {dropped.id} {kept.id}",
        )


def _lost(kept: AnyFact, dropped: AnyFact) -> dict[str, JsonValue]:
    old = cast(dict[str, JsonValue], dropped.model_dump(mode="json", exclude_none=True, exclude=set(_OWN)))
    new = kept.model_dump(mode="json", exclude_none=True)
    return {key: value for key, value in old.items() if value and new.get(key) != value}
