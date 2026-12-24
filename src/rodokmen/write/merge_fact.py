"""Two facts of one person that say the same (rule K17) become one with the evidence of both."""

from typing import cast

from pydantic import AwareDatetime, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import AttributeFact, EventFact, EventValue, NameFact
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
    if _adds(dropped, kept):
        raise RodokmenError(
            "says_more",
            f"{dropped.id} říká víc (datum nebo místo) než {kept.id}.",
            f"ponech to úplnější: rodokmen fact merge {dropped.id} {kept.id}; "
            f"je-li méně jisté, doplň nejdřív chybějící do {kept.id}: rodokmen edit {kept.id}",
        )
    if not (
        _same_what(facts) and (value_key(kept) == value_key(dropped) or _adds(kept, dropped))
    ) or Certainty.DISPROVED in {f.certainty for f in facts}:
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


def _same_what(facts: tuple[AnyFact, AnyFact]) -> bool:
    return len({(f.person, f.kind, f.negated) for f in facts}) == 1


def _adds(fuller: AnyFact, other: AnyFact) -> bool:
    """Both tell the same event and only `fuller` says when, where, or which place of the register the words mean;
    nothing they both say differs."""
    if not (isinstance(fuller, EventFact) and isinstance(other, EventFact) and _same_what((fuller, other))):
        return False
    more, less = fuller.value, other.value
    if value_key(fuller) == value_key(other):
        return False
    # the key of a fact with only one of the two, so that dates are compared as everywhere else
    same_date = less.date is None or value_key(_only(fuller, "date")) == value_key(_only(other, "date"))
    words = more.place.original if more.place else None
    same_place = (
        less.place is None
        or value_key(_only(fuller, "place")) == value_key(_only(other, "place"))
        or (less.place.place is None and words is not None and less.place.original == words)
    )
    return same_date and same_place


def _only(fact: EventFact, part: str) -> EventFact:
    return evolve(fact, value=EventValue.model_validate({part: getattr(fact.value, part)}))


def _lost(kept: AnyFact, dropped: AnyFact) -> dict[str, JsonValue]:
    old = cast(dict[str, JsonValue], dropped.model_dump(mode="json", exclude_none=True, exclude=set(_OWN)))
    new = kept.model_dump(mode="json", exclude_none=True)
    return {key: value for key, value in old.items() if value and new.get(key) != value}
