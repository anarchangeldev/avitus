"""The country of today a place lies in."""

from rodokmen.model.common import Place
from rodokmen.model.enums import PlaceKind
from rodokmen.model.ids import PlaceId
from rodokmen.rules.warnings.base import find
from rodokmen.storage.store import Store


def land_of(store: Store, id: PlaceId, below: frozenset[PlaceId] = frozenset()) -> str | None:
    place = find(store, Place, id)
    if place is None or id in below:
        return None
    if place.kind is PlaceKind.COUNTRY:
        return place.current_name
    if place.coords and place.coords.label:  # „Lhota, okres Kolín, Česko“
        return place.coords.label.rsplit(", ", 1)[-1]
    return next((land for p in place.parents if (land := land_of(store, p.place, below | {id}))), None)
