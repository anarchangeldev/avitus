"""The ID a user typed: check its shape and follow the redirects of merged entities."""

from pydantic import InstanceOf

from rodokmen.errors import FIND_HINT, RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.ids import EntityId, parse_id
from rodokmen.rules.integrity import id_key
from rodokmen.storage.store import Store, id_hint_for, missing_id


class Resolved(Frozen):
    id: InstanceOf[EntityId]  # pydantic cannot build the abstract `EntityId` itself
    redirected_from: InstanceOf[EntityId] | None


def resolve_id(store: Store, text: str) -> Resolved:
    """The entity `text` means now: itself, or the end of its chain of redirects."""
    try:
        asked = parse_id(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", str(exc), hint=id_hint_for(text) or FIND_HINT) from exc
    current = asked
    seen = {current}
    while not _exists(store, current):
        targets = _targets(store, current)
        if len(targets) != 1:
            successors = _successors(store, current)
            raise missing_id(asked, f"rozděleno na {', '.join(successors)}" if successors else None)
        current = parse_id(targets[0])
        if current in seen:
            raise RodokmenError("internal", f"přesměrování {text} tvoří smyčku", hint="rodokmen check --integrity")
        seen.add(current)
    return Resolved(id=current, redirected_from=asked if current != asked else None)


def _successors(store: Store, old: EntityId) -> list[str]:
    """The existing entities at the ends of all redirects from `old`, in ID order."""
    found: set[str] = set()
    seen: set[str] = set()
    pending = _targets(store, old)
    while pending:
        target = pending.pop()
        if target in seen:
            continue
        seen.add(target)
        if _exists(store, parse_id(target)):
            found.add(target)
        else:
            pending.extend(_targets(store, parse_id(target)))
    return sorted(found, key=id_key)


def _exists(store: Store, id: EntityId) -> bool:
    return store.conn.execute("select 1 from entity where id = ?", (id,)).fetchone() is not None


def _targets(store: Store, old: EntityId) -> list[str]:
    rows = store.conn.execute("select new from redirect where old = ? and new is not null", (old,))
    return sorted({str(r[0]) for r in rows})
