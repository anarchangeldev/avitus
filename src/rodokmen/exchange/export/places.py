"""Places of the export: the name at the time of the event, its district and country, coordinates."""

import re
from collections.abc import Mapping
from typing import Final

from rodokmen.exchange.export.nodes import group, line
from rodokmen.gedcom.lines import GedNode
from rodokmen.model.common import Place
from rodokmen.model.dates import DateBounds, GenDate, Period
from rodokmen.model.enums import Hierarchy, HouseNumberKind
from rodokmen.model.ids import PlaceId
from rodokmen.model.values import Coords, PlaceRef

_POSTCODE: Final = re.compile(r"\d{3} ?\d{2}")


class PlaceWriter:
    def __init__(self, places: Mapping[PlaceId, Place], *, house_in_place: bool) -> None:
        self._places = places
        self._house_in_place = house_in_place

    def nodes(self, ref: PlaceRef, when: DateBounds | None) -> tuple[GedNode, ...]:
        """`PLAC` with `MAP`, and `ADDR` with the house number."""
        house = house_label(ref)
        name = self.full_name(ref, when)
        out: list[GedNode] = []
        if name:
            if house and self._house_in_place:
                village, comma, rest = name.partition(", ")
                name = f"{village} {house}{comma}{rest}"
            coords = self._places[ref.place].coords if ref.place is not None else None
            out.append(line("PLAC", name, *([_map(coords)] if coords is not None else [])))
        if house:
            out.append(line("ADDR", house))
        return tuple(out)

    def full_name(self, ref: PlaceRef, when: DateBounds | None) -> str:
        """„Obec, okres, země“ at that time; the words of the source for a place nobody has assigned."""
        if ref.place is None:
            return ref.original or ""
        place = self._places[ref.place]
        names = [name_at(place, when), *self._above(place, when)]
        if len(names) == 1:
            names += _from_label(place)
        return ", ".join(names)

    def _above(self, place: Place, when: DateBounds | None) -> list[str]:
        names: list[str] = []
        seen = {place.id}
        while True:
            civil = [p for p in place.parents if p.hierarchy is Hierarchy.CIVIL and p.place not in seen]
            parent = next((p for p in civil if p.period is None or _holds(p.period, when)), None)
            if parent is None:
                return names
            seen.add(parent.place)
            place = self._places[parent.place]
            names.append(name_at(place, when))


def bounds_of(date: GenDate | None, period: Period | None = None) -> DateBounds | None:
    """The time a place name has to hold in; of a period its start (else its end)."""
    if date is None and period is not None:
        date = period.start or period.end
    return None if date is None else date.bounds()


def name_at(place: Place, when: DateBounds | None) -> str:
    """The name whose period holds then, else the current one (the first)."""
    dated = (n for n in place.names if n.period is not None and _holds(n.period, when))
    return next((n.text for n in dated), place.current_name)


def house_label(ref: PlaceRef) -> str:
    """As it goes out; a number of no stated kind is taken for „číslo popisné“."""
    number = ref.house_number
    if not number:
        return ""
    if ref.house_number_kind not in (None, HouseNumberKind.CONSCRIPTION):
        return ref.house_text()
    return f"čp. {number}" if number[0].isdigit() else number


def _holds(period: Period, when: DateBounds | None) -> bool:
    """Whether the whole time `when` can fall into `period`; an open side of either does not decide."""
    if when is None:
        return False
    start = period.start.bounds() if period.start is not None else None
    end = period.end.bounds() if period.end is not None else None
    first, last = (start.earliest if start else None), (end.latest if end else None)
    earliest, latest = when.earliest or when.latest, when.latest or when.earliest
    return not ((first and earliest and earliest < first) or (last and latest and latest > last))


def _from_label(place: Place) -> list[str]:
    """District and country from the label of the geocoding, without the postcode, when it starts with the place."""
    label = place.coords.label if place.coords is not None else None
    parts = [p.strip() for p in (label or "").split(",")]
    if parts[0] != place.current_name:
        return []
    return [p for p in parts[1:] if p and not _POSTCODE.fullmatch(p)]


def _map(coords: Coords) -> GedNode:
    return group("MAP", line("LATI", _degrees(coords.lat, "N", "S")), line("LONG", _degrees(coords.lon, "E", "W")))


def _degrees(value: float, positive: str, negative: str) -> str:
    return f"{positive if value >= 0 else negative}{abs(value):.4f}"
