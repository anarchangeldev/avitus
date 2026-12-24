"""Two sources that are one book become one: the records, searches and leads of both lead to it."""

from typing import Final, cast

from pydantic import AwareDatetime, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.ids import SourceId
from rodokmen.model.lists import IdRedirect
from rodokmen.model.sources import Source
from rodokmen.rules.warnings.same_source import described_differently, is_same
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.merge_record import check_texts
from rodokmen.write.redirects import get_exact
from rodokmen.write.renumber import repoint

_NOTE: Final = "sloučeno: tatáž kniha byla v databázi dvakrát"
_JOINED: Final = ("places", "place_periods", "contains")
_OWN: Final = frozenset({"id", "attribution", *_JOINED})


class MergedSource(Frozen):
    kept: SourceId
    removed: SourceId
    lost: dict[str, JsonValue]  # what the removed one said differently
    references: tuple[str, ...]


def merge_source(store: Store, tx: Transaction, keep: SourceId, drop: SourceId, now: AwareDatetime) -> MergedSource:
    if keep == drop:
        raise RodokmenError("usage", "Zadej dva různé prameny.", "rodokmen source merge PONECHAT ODSTRANIT")
    kept, dropped = _source(tx, keep), _source(tx, drop)
    _check_same(kept, dropped)
    check_texts(store, keep, drop)
    merged = _merged(kept, dropped)
    lost = _lost(merged, dropped)
    references = repoint(store, tx, drop, keep)
    if merged != kept:
        tx.put(evolve(merged, attribution=evolve(kept.attribution, changed=now)))
    tx.delete(drop)
    tx.add_redirect(IdRedirect.model_validate({"old": drop, "new": (keep,), "note": _NOTE}))
    return MergedSource(kept=keep, removed=drop, lost=lost, references=references)


def _source(tx: Transaction, id: SourceId) -> Source:
    source = get_exact(tx, id)
    assert isinstance(source, Source)
    return source


def _check_same(kept: Source, dropped: Source) -> None:
    differs = described_differently(kept, dropped)
    if kept.url and dropped.url and kept.url != dropped.url and not is_same(kept, dropped):
        differs.append("adresa")
    if differs:
        raise RodokmenError(
            "not_same",
            f"{kept.id} a {dropped.id} nejsou tatáž kniha, liší se: {', '.join(differs)}.",
            "je-li to jen překlep, nejdřív ho oprav: rodokmen edit",
        )
    if dropped.imports:
        raise RodokmenError(
            "not_same", f"{dropped.id} je načtený strom, příští načtení by ho nenašlo.", "ponech ho jako první z obou"
        )


def _merged(kept: Source, dropped: Source) -> Source:
    changes: dict[str, object] = {
        field: value for field, value in dropped if field not in _OWN and getattr(kept, field) is None
    }
    for field in _JOINED:
        changes[field] = tuple(dict.fromkeys((*getattr(kept, field), *getattr(dropped, field))))
    return evolve(kept, **changes)


def _lost(merged: Source, dropped: Source) -> dict[str, JsonValue]:
    said = cast(dict[str, JsonValue], dropped.model_dump(mode="json", exclude_defaults=True, exclude=set(_OWN)))
    new = merged.model_dump(mode="json", exclude_defaults=True)
    return {field: value for field, value in said.items() if new.get(field) != value}
