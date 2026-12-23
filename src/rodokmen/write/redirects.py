"""IDs of merged entities inside a transaction: follow them, or refuse them with the ID to use."""

from collections.abc import Callable, Iterable

from rodokmen.errors import RodokmenError
from rodokmen.model.ids import EntityId, parse_id
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect
from rodokmen.storage.rows import MARK, refs_of
from rodokmen.storage.store import Transaction


def follow(tx: Transaction, id: EntityId) -> Entity | None:
    """The entity `id` means now; None when it is gone, or was split into more."""
    ends = (id,) if _exists(tx, id) else _ends(tx.redirects(), id, lambda i: _exists(tx, i))
    return tx.get(ends[0]) if len(ends) == 1 else None


def leads_to(redirects: Iterable[IdRedirect], old: EntityId, new: EntityId) -> bool:
    """Whether `old` is `new`, or was redirected to it."""
    return old == new or new in _ends(redirects, old, lambda i: i == new)


def get_exact(tx: Transaction, id: EntityId, advice: str = "použij") -> Entity:
    """The entity; a redirected ID is refused with the new one (`redirected_id`), `advice` says what to do with
    it. An ID that exists wins over a redirect, as in `queries.resolve`."""
    try:
        return tx.get(id)
    except RodokmenError as exc:
        redirects = tx.redirects() if exc.code == "not_found" else ()
        if all(r.old != id for r in redirects):
            raise
        if targets := ", ".join(_ends(redirects, id, lambda i: _exists(tx, i))):
            message, hint = f"{id} je přesměrované na {targets}.", f"{advice} {targets}"
        else:
            message, hint = f"{id} je zrušené bez náhrady.", f"není co {'upravit' if advice == 'uprav' else 'použít'}"
        raise RodokmenError("redirected_id", message, hint) from exc


def check_references(tx: Transaction, entities: Iterable[Entity]) -> None:
    """No new entity refers to a redirected ID. (A missing one is left to the integrity rules, a mark in a text
    to the warnings.)"""
    redirected = {str(r.old) for r in tx.redirects()}
    if not redirected:
        return
    for entity in entities:
        for target, field in refs_of(entity):
            if field != MARK and target in redirected:
                get_exact(tx, parse_id(target))


def _exists(tx: Transaction, id: EntityId) -> bool:
    try:
        tx.get(id)
    except RodokmenError as err:
        if err.code != "not_found":
            raise
        return False
    return True


def _ends(redirects: Iterable[IdRedirect], old: EntityId, is_end: Callable[[EntityId], bool]) -> tuple[EntityId, ...]:
    """The IDs at the ends of all redirects from `old`, each once, in the order of the redirects."""
    redirects = tuple(redirects)
    ends: dict[EntityId, None] = {}
    seen: set[EntityId] = {old}
    pending = [old]
    while pending:
        current = pending.pop(0)
        for new in (n for r in redirects if r.old == current for n in r.new):
            if new in seen:
                continue
            seen.add(new)
            if is_end(new):
                ends[new] = None
            else:
                pending.append(new)
    return tuple(ends)
