"""Set-like tuple fields: validated into sorted, duplicate-free tuples (typy.md 9.8)."""

from typing import Annotated

from pydantic import AfterValidator

from rodokmen.model.ids import EntityId, id_sort_key


def _sorted_ids[I: EntityId](items: tuple[I, ...]) -> tuple[I, ...]:
    return tuple(sorted(set(items), key=id_sort_key))


def _sorted_strs(items: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(set(items)))


type IdSet[I: EntityId] = Annotated[tuple[I, ...], AfterValidator(_sorted_ids)]
type StrSet = Annotated[tuple[str, ...], AfterValidator(_sorted_strs)]
