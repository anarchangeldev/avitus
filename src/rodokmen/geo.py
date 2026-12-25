"""Distances between places."""

import math
from typing import Final

from rodokmen.model.values import Coords

SAME_PLACE_KM: Final = 5  # a village comes as a point and as its border: this close and of one name is one place
_EARTH_KM: Final = 6371


def distance_km(a: Coords, b: Coords) -> float:
    """Great-circle distance (haversine)."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * _EARTH_KM * math.asin(math.sqrt(h))
