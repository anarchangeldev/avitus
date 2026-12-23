"""Geocoding of places with OpenStreetMap Nominatim (port of tools/mista.py).

The pace (one request in 1.1 s) comes from the archive rules and is kept by the fetcher.
"""

import math
from collections.abc import Sequence
from typing import NamedTuple, NoReturn
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from rodokmen.archives.base import ArchiveContext
from rodokmen.errors import RodokmenError
from rodokmen.model.base import Frozen
from rodokmen.model.enums import CoordsSource
from rodokmen.model.values import Coords
from rodokmen.net.http import Headers
from rodokmen.text_norm import normalize

SITE = "nominatim.openstreetmap.org"
_SEARCH = f"https://{SITE}/search?"
# the usage policy of Nominatim wants an application that says who it is
_HEADERS: Headers = (("User-Agent", "rodokmen/1.0 (family genealogy map, occasional geocoding)"),)
_NEIGHBOURS = "sk,pl,at,de,hu"
FAR_KM = 50  # farther than this from every other place = probably another village of the same name
_EARTH_KM = 6371
SAME_PLACE_KM = 5  # a village comes as a point and as its border: hits this close and of one name are one place
_LIMIT = 5

# types of class "place" that are settlements; "locality" is left out on purpose: an unpopulated named spot
_SETTLEMENTS = frozenset(
    {"city", "town", "village", "hamlet", "suburb", "quarter", "neighbourhood", "isolated_dwelling", "farm"}
    | {"municipality", "borough", "city_district", "cadastral_community"}
)


class NamedCoords(Frozen):
    """Another place of the project, to measure the distance from."""

    name: str
    coords: Coords


class Candidate(Frozen):
    display_name: str
    coords: Coords
    km: float | None = None  # from `near`, else from the nearest other place
    from_place: str | None = None
    osm_type: str | None = None  # "village", "hamlet", "pub"…; of a border the type of the place inside it


class GeocodeResult(Frozen):
    name: str
    display_name: str
    coords: Coords
    settlement: bool  # False = only something else was found (a pub, an island…)
    warnings: tuple[str, ...] = ()
    candidates: tuple[Candidate, ...]
    """Every distinct place of that name, the one above first. More than one = a person has to choose."""
    truncated: bool = False  # the answer was full, there may be more


class _Hit(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lon: float = Field(ge=-180, le=180, allow_inf_nan=False)
    display_name: str
    category: str | None = Field(default=None, alias="class")
    type: str | None = None
    addresstype: str | None = None
    place_rank: int | None = None


_HITS = TypeAdapter(list[_Hit])


class _Found(NamedTuple):
    hits: tuple[_Hit, ...]  # never empty
    settlement: bool
    truncated: bool


def geocode(
    ctx: ArchiveContext, name: str, others: Sequence[NamedCoords], *, near: NamedCoords | None = None
) -> GeocodeResult:
    """Find the village `name`, in Czechia first, then in the neighbouring countries.

    Warns when it is far from `near`, or without it from all of `others` (the other places of the project).
    """
    if not name.strip():
        raise RodokmenError("usage", "Chybí název obce.", "Zadej název obce, kterou mám najít.")
    warnings: list[str] = []
    found = _find(ctx, f"{name}, Česko")
    if found is None:
        found = _find(ctx, name, _NEIGHBOURS)
        if found is not None:
            warnings.append(f"MIMO ČESKO: {name} → {found.hits[0].display_name[:80]} – zkontroluj, že je to ono")
    if found is None:
        raise RodokmenError(
            "not_found",
            f"NENALEZENO: {name}.",
            "Zkus jiný tvar (přidej sousední obec nebo celou obec místo osady), nebo zadej souřadnice ručně.",
        )
    reference = others if near is None else (near,)
    candidates = _distinct([_candidate(hit, reference) for hit in found.hits])
    best = candidates[0]
    if not found.settlement:
        warnings.append(f"POZOR: není obec – zkontrolujte: {name} → {best.display_name[:80]}")
    if best.km is not None and best.km > FAR_KM:
        where = f"nejbližšího místa ({best.from_place})" if near is None else f"místa {best.from_place}"
        warnings.append(f"POZOR: {name} je {best.km:.0f} km od {where} – je to ono? {best.display_name[:80]}")
    return GeocodeResult(
        name=name,
        display_name=best.display_name,
        coords=best.coords,
        settlement=found.settlement,
        warnings=tuple(warnings),
        candidates=candidates,
        truncated=found.truncated,
    )


def _candidate(hit: _Hit, reference: Sequence[NamedCoords]) -> Candidate:
    coords = Coords(lat=round(hit.lat, 4), lon=round(hit.lon, 4), source=CoordsSource.OSM, label=hit.display_name)
    osm_type = hit.addresstype if hit.category == "boundary" else hit.type
    if not reference:
        return Candidate(display_name=hit.display_name, coords=coords, osm_type=osm_type)
    km, place = min((distance_km(coords, place.coords), place.name) for place in reference)
    return Candidate(display_name=hit.display_name, coords=coords, km=round(km, 1), from_place=place, osm_type=osm_type)


def _distinct(candidates: Sequence[Candidate]) -> tuple[Candidate, ...]:
    kept: list[Candidate] = []
    for candidate in candidates:
        if not any(_same_place(candidate, other) for other in kept):
            kept.append(candidate)
    return tuple(kept)


def _same_place(a: Candidate, b: Candidate) -> bool:
    name_a, name_b = (normalize(c.display_name.split(",")[0]) for c in (a, b))
    return name_a == name_b and distance_km(a.coords, b.coords) <= SAME_PLACE_KM


def _find(ctx: ArchiveContext, query: str, countries: str | None = None) -> _Found | None:
    """The settlements of the first answer that has any: settlements are asked for first, then anything; without a
    settlement the other things found."""
    other: _Found | None = None
    for only_settlements in (True, False):
        params = {"q": query, "format": "json", "limit": str(_LIMIT)}
        if only_settlements:
            params["featuretype"] = "settlement"
        if countries:
            params["countrycodes"] = countries
        hits = _ask(ctx, _SEARCH + urlencode(params))
        truncated = len(hits) >= _LIMIT
        if settlements := [hit for hit in hits if _is_settlement(hit)]:
            return _Found(hits=tuple(settlements), settlement=True, truncated=truncated)
        if other is None and hits:
            other = _Found(hits=tuple(hits), settlement=False, truncated=truncated)
    return other


def _ask(ctx: ArchiveContext, url: str) -> list[_Hit]:
    """Only the fetcher retries (a broken connection, once); a bad answer is reported at once."""
    try:
        response = ctx.fetcher.get(url, headers=_HEADERS, image=False, retries=1)
    except RodokmenError as exc:
        if exc.code != "network":
            raise
        _unavailable(exc.message)
    if response.status != 200:
        _unavailable(f"HTTP {response.status}")
    try:
        return _HITS.validate_json(response.body)
    except ValidationError:
        _unavailable("nečekaná odpověď", "unexpected_answer")


def _unavailable(reason: str, code: str = "geocoder_unavailable") -> NoReturn:
    raise RodokmenError(
        code,
        f"Geokodér OpenStreetMap teď neodpovídá ({reason.rstrip('.')}).",
        "Zkus to za chvíli znovu; malé osadě můžeš souřadnice zadat ručně.",
    )


def _is_settlement(hit: _Hit) -> bool:
    if hit.category == "place":
        return hit.type in _SETTLEMENTS
    if (hit.category, hit.type) != ("boundary", "administrative"):
        return False
    if hit.addresstype:  # a village has "municipality", "village"…; a region "state", a district "county"
        return hit.addresstype in _SETTLEMENTS
    return (hit.place_rank or 0) >= 16


def distance_km(a: Coords, b: Coords) -> float:
    """Great-circle distance (haversine)."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * _EARTH_KM * math.asin(math.sqrt(h))
