"""Where a place lies: the country of today and everything above the place."""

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
        last = place.coords.label.rsplit(", ", 1)[-1]
        if last[:1].isupper() and not last.endswith(" kraj"):  # one written by hand may end with a district or a note
            return last
    return next((land for p in place.parents if (land := land_of(store, p.place, below | {id}))), None)


def areas_of(store: Store, id: PlaceId, below: frozenset[PlaceId] = frozenset()) -> frozenset[str]:
    """The names of the place and of what it lies in: „Lhota“, „okres Kolín“, „Česko“."""
    place = find(store, Place, id)
    if place is None or id in below:
        return frozenset()
    label = place.coords.label if place.coords else None
    above = (areas_of(store, p.place, below | {id}) for p in place.parents)
    return frozenset({place.current_name, *(label.split(", ") if label else ())}).union(*above)
