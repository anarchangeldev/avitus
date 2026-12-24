"""Where a place lies: the village, and the very house or grave when somebody has found it."""

from typing import NamedTuple

from rodokmen.model.conclusions import AttributeFact, EventFact
from rodokmen.model.enums import PlaceKind
from rodokmen.model.ids import PlaceId
from rodokmen.model.values import Coords
from rodokmen.queries.house_places import house_of, is_estimate
from rodokmen.site.context import SiteContext


class ExactCoords(NamedTuple):
    place: PlaceId  # the house or the cemetery
    coords: Coords
    grave: bool
    guess: bool


def exact_coords(ctx: SiteContext, fact: EventFact | AttributeFact) -> ExactCoords | None:
    """Of the place of the fact when it is a house or a cemetery, else of the house of its number in the village; a
    house nobody has found lies somewhere in its village."""
    if fact.value.place is None or fact.value.place.place is None:
        return None
    found = ctx.place(fact.value.place.place)
    if found.kind is PlaceKind.CEMETERY:
        return ExactCoords(found.id, found.coords, grave=True, guess=False) if found.coords is not None else None
    if found.kind is not PlaceKind.BUILDING:
        house = house_of(fact)
        found = ctx.buildings.get(house) if house is not None else None
    if found is None or found.coords is None:
        return None
    return ExactCoords(found.id, found.coords, grave=False, guess=is_estimate(found))


def coords_of(ctx: SiteContext, place: PlaceId) -> Coords | None:
    """Of the village: the nearest coordinates that are not those of a single house."""
    queue = [place]
    for id in queue:  # grows while walked: the nearest first
        found = ctx.place(id)
        if found.coords is not None and found.kind is not PlaceKind.BUILDING:
            return found.coords
        queue += [parent.place for parent in found.parents if parent.place not in queue]
    return None
