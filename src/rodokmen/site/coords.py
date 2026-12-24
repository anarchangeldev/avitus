"""Where a place lies: the village, and the very house or grave when somebody has found it."""

from typing import Final, NamedTuple

from rodokmen.model.enums import PlaceKind
from rodokmen.model.ids import PlaceId
from rodokmen.model.values import Coords
from rodokmen.site.context import SiteContext

_EXACT: Final = (PlaceKind.BUILDING, PlaceKind.CEMETERY)


class ExactCoords(NamedTuple):
    coords: Coords
    grave: bool


def exact_coords(ctx: SiteContext, place: PlaceId) -> ExactCoords | None:
    """Only the place's own: a house without them lies somewhere in its village."""
    found = ctx.place(place)
    if found.kind not in _EXACT or found.coords is None:
        return None
    return ExactCoords(found.coords, found.kind is PlaceKind.CEMETERY)


def coords_of(ctx: SiteContext, place: PlaceId) -> Coords | None:
    """Of the village: the nearest coordinates that are not those of a single house."""
    queue = [place]
    for id in queue:  # grows while walked: the nearest first
        found = ctx.place(id)
        if found.coords is not None and found.kind is not PlaceKind.BUILDING:
            return found.coords
        queue += [parent.place for parent in found.parents if parent.place not in queue]
    return None
