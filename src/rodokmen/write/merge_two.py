"""Two entities that are one thing entered twice become one: places, sources and surnames.

The kept one says what only the removed one said, everything that named the removed one names the kept one, and the old
ID leads to it. What a kind adds to that is in its `Mergeable`: when two are not the same, and how they are joined."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final, cast

from pydantic import AwareDatetime, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.geo import SAME_PLACE_KM, distance_km
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.common import Place, PlaceName, Surname
from rodokmen.model.enums import PlaceKind
from rodokmen.model.ids import EntityId, PlaceId, SourceId, SurnameId
from rodokmen.model.lists import IdRedirect
from rodokmen.model.sources import Source
from rodokmen.rules.name_forms import fold
from rodokmen.rules.warnings.same_source import described_differently, is_same
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.merge_record import check_texts
from rodokmen.write.redirects import get_exact
from rodokmen.write.renumber import repoint


class Merged(Frozen):
    kept: str
    removed: str
    taken: dict[str, JsonValue]  # what the kept one did not have; of a list only what is new in it
    lost: dict[str, JsonValue]  # what the removed one said differently
    references: tuple[str, ...]


@dataclass(frozen=True)
class Mergeable[E: (Place, Source, Surname)]:
    entity: type[E]
    id: type[EntityId]
    command: str
    different: str  # „Zadej dva různé …“
    note: str
    joined: frozenset[str]  # the fields that `join` answers for: nothing of them is lost
    join: Callable[[Store, E, E], E]  # the kept one with what the removed one adds, or `not_same`


def merge_two[E: (Place, Source, Surname)](
    store: Store, tx: Transaction, how: Mergeable[E], keep: EntityId, drop: EntityId, now: AwareDatetime
) -> Merged:
    if keep == drop:
        raise RodokmenError("usage", f"Zadej {how.different}.", f"rodokmen {how.command} merge PONECHAT ODSTRANIT")
    kept, dropped = get_exact(tx, keep), get_exact(tx, drop)
    assert isinstance(kept, how.entity) and isinstance(dropped, how.entity)
    merged = how.join(store, kept, dropped)
    check_texts(store, keep, drop)
    references = repoint(store, tx, drop, keep)
    if merged != kept:
        tx.put(evolve(merged, attribution=evolve(kept.attribution, changed=now)))
    tx.delete(drop)
    tx.add_redirect(IdRedirect.model_validate({"old": drop, "new": (keep,), "note": how.note}))
    before, after, gone = _said(kept), _said(merged), _said(dropped)
    return Merged(
        kept=keep,
        removed=drop,
        taken={field: _new(value, before.get(field)) for field, value in after.items() if before.get(field) != value},
        lost={f: v for f, v in gone.items() if f not in how.joined and after.get(f) != v},
        references=references,
    )


def _said(entity: Place | Source | Surname) -> dict[str, JsonValue]:
    said = entity.model_dump(mode="json", exclude_defaults=True, exclude={"id", "attribution"})
    return cast(dict[str, JsonValue], said)


def _new(value: JsonValue, before: JsonValue) -> JsonValue:
    if isinstance(value, list) and isinstance(before, list):
        return [item for item in value if item not in before]
    return value


def _joined[E: (Place, Source)](kept: E, dropped: E, lists: Iterable[str]) -> E:
    """With the lists of both and what only the removed one said, but no text that names the kept one itself."""
    changes: dict[str, object] = {
        field: value
        for field, value in dropped
        if getattr(kept, field) is None and not (isinstance(value, str) and f"{{{kept.id}" in value)
    }
    for field in lists:
        changes[field] = tuple(dict.fromkeys((*getattr(kept, field), *getattr(dropped, field))))
    return evolve(kept, **changes)


def _refuse(kept: Place | Source, dropped: Place | Source, what: str, differs: list[str]) -> None:
    if differs:
        raise RodokmenError(
            "not_same",
            f"{kept.id} a {dropped.id} nejsou {what}, liší se: {', '.join(differs)}.",
            "je-li to jen překlep nebo jiná podoba jména, nejdřív to oprav: rodokmen edit",
        )


# ---------------------------------------------------------------- places


def _join_places(_: Store, kept: Place, dropped: Place) -> Place:
    ours, theirs = ({p.place for p in place.parents} for place in (kept, dropped))
    if dropped.id in ours or kept.id in theirs:
        raise RodokmenError("not_same", f"{kept.id} a {dropped.id} nejsou totéž místo, jedno leží v druhém.")
    known = [{fold(n.text) for n in place.names} for place in (kept, dropped)]
    differs = [
        name
        for name, differ in (
            ("jméno", not known[0] & known[1]),
            ("druh", PlaceKind.UNKNOWN not in (kept.kind, dropped.kind) and kept.kind is not dropped.kind),
            ("poloha", kept.coords and dropped.coords and distance_km(kept.coords, dropped.coords) > SAME_PLACE_KM),
            ("nadřazené místo", ours and theirs and not ours & theirs),
        )
        if differ
    ]
    _refuse(kept, dropped, "totéž místo", differs)
    merged = _joined(kept, dropped, ("parents", "external_ids"))
    texts = {n.text for n in kept.names}
    more = (n for n in dropped.names if n not in kept.names and not (n.text in texts and _bare(n)))
    return evolve(
        merged,
        names=(*kept.names, *more),
        kind=dropped.kind if kept.kind is PlaceKind.UNKNOWN else kept.kind,
    )


def _bare(name: PlaceName) -> bool:
    """It says only what the place is called, not when or in which register."""
    return name.period is None and name.kind is None


# ---------------------------------------------------------------- sources

_SOURCE_LISTS: Final = ("places", "place_periods", "contains")


def _join_sources(_: Store, kept: Source, dropped: Source) -> Source:
    differs = described_differently(kept, dropped)
    if kept.url and dropped.url and kept.url != dropped.url and not is_same(kept, dropped):
        differs.append("adresa")
    _refuse(kept, dropped, "tatáž kniha", differs)
    if dropped.imports:
        raise RodokmenError(
            "not_same", f"{dropped.id} je načtený strom, příští načtení by ho nenašlo.", "ponech ho jako první z obou"
        )
    return _joined(kept, dropped, _SOURCE_LISTS)


# ---------------------------------------------------------------- surnames


def _join_surnames(store: Store, kept: Surname, dropped: Surname) -> Surname:
    """Of the spellings only those that some record really has: a misreading does not become a form of the family."""
    if kept.family and dropped.family and kept.family != dropped.family:
        raise RodokmenError(
            "not_same",
            f"{kept.id} je rod osoby {kept.family} a {dropped.id} rod osoby {dropped.family}.",
            "jsou-li to dva rody, nech je; jinak nejdřív uprav pole family: rodokmen edit",
        )
    rows = store.conn.execute(
        "select distinct stem from persona_name where surname_id = ? order by stem", (dropped.id,)
    )
    used = (str(stem) for (stem,) in rows.fetchall())
    return evolve(kept, stems=(*kept.stems, *(s for s in used if s not in kept.stems)))


PLACES: Final = Mergeable(
    entity=Place,
    id=PlaceId,
    command="place",
    different="dvě různá místa",
    note="sloučeno: totéž místo bylo v databázi dvakrát",
    joined=frozenset({"names", "kind", "parents", "external_ids"}),
    join=_join_places,
)
SOURCES: Final = Mergeable(
    entity=Source,
    id=SourceId,
    command="source",
    different="dva různé prameny",
    note="sloučeno: tatáž kniha byla v databázi dvakrát",
    joined=frozenset(_SOURCE_LISTS),
    join=_join_sources,
)
SURNAMES: Final = Mergeable(
    entity=Surname,
    id=SurnameId,
    command="surname",
    different="dvě různá příjmení",
    note="sloučeno: totéž příjmení bylo v registru dvakrát",
    joined=frozenset({"stems"}),
    join=_join_surnames,
)
