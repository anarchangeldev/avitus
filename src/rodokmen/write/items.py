"""One item of a list of objects changed on its own: who sends the whole list back overwrites what somebody else
changed in another item meanwhile. The item is named by its position and checked by what it says now."""

from collections import Counter
from collections.abc import Sequence
from typing import Annotated, cast

from pydantic import BaseModel, Field, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.kinds import Entity


class ItemChange(Frozen):
    field: str
    index: Annotated[int, Field(ge=0)]
    expect: Annotated[dict[str, JsonValue], Field(min_length=1)]  # values the item has now
    set: dict[str, JsonValue] = Field(default_factory=dict)
    unset: tuple[str, ...] = ()

    @property
    def path(self) -> str:
        return f"{self.field}.{self.index}"


def item_problems(e: Entity, changes: Sequence[ItemChange]) -> list[str]:
    """What is wrong with the changes of items before the new values are validated; the fields exist."""
    problems = [f"{path}: je v úpravě víckrát" for path, n in Counter(c.path for c in changes).items() if n > 1]
    for change in changes:
        items = cast(object, getattr(e, change.field))
        if not isinstance(items, tuple) or not all(isinstance(i, BaseModel) for i in cast(tuple[object, ...], items)):
            problems.append(f"{change.field}: není seznam objektů, change_items nejde")
            continue
        items = cast(tuple[BaseModel, ...], items)
        if change.index >= len(items):
            problems.append(f"{change.path}: položka neexistuje (položek: {len(items)}, čísluje se od 0)")
            continue
        problems += _key_problems(change, type(items[change.index]))
    return problems


def _key_problems(change: ItemChange, kind: type[BaseModel]) -> list[str]:
    keys = dict.fromkeys((*change.expect, *change.set, *change.unset))
    problems = [f"{change.path}.{key}: neznámé pole" for key in keys if key not in kind.model_fields]
    problems += [f"{change.path}.{key}: je v set i unset" for key in change.unset if key in change.set]
    if not change.set and not change.unset:
        problems.append(f"{change.path}: úprava položky nic nemění (chybí set i unset)")
    return problems


def changed_lists(id: str, e: Entity, changes: Sequence[ItemChange]) -> dict[str, list[object]]:
    """The new values of the lists, only the named items differ. Call after `item_problems`; an item that does not
    say what the sender expects is refused (`changed_since`)."""
    lists: dict[str, list[object]] = {}
    for change in changes:
        items = lists.setdefault(change.field, list(cast(tuple[object, ...], getattr(e, change.field))))
        item = cast(BaseModel, items[change.index])
        _check_expected(id, change, item.model_dump(mode="json"))
        kept = {key: value for key, value in item.model_dump().items() if key not in change.unset}
        items[change.index] = kept | change.set
    return lists


def _check_expected(id: str, change: ItemChange, now: dict[str, object]) -> None:
    other = [key for key, value in change.expect.items() if now[key] != value]
    if other:
        said = ", ".join(f"{change.path}.{key} je {now[key]!r}" for key in other)
        raise changed_since(id, f"položka se mezitím změnila nebo posunula: {said}")


def changed_since(id: str, what: str) -> RodokmenError:
    """The sender's picture of the entity is old."""
    return RodokmenError(
        "changed_since",
        f"{id}: {what}. Nic se nezapsalo.",
        hint=f"načti ji znovu (rodokmen show {id}) a úpravu sestav podle toho, co v ní je teď",
    )
