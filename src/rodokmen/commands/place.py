"""rodokmen place geocode: coordinates of a village from OpenStreetMap as a draft for `write`; writes no data."""

from dataclasses import dataclass
from pathlib import Path

from pydantic import JsonValue

from rodokmen.archives.base import ArchiveContext
from rodokmen.archives.nominatim import (
    FAR_KM,
    Candidate,
    GeocodeResult,
    NamedCoords,
    geocode,
)
from rodokmen.errors import RodokmenError
from rodokmen.geo import SAME_PLACE_KM, distance_km
from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.enums import CoordsSource, PlaceKind
from rodokmen.model.ids import PlaceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.values import Coords
from rodokmen.net.client import Client
from rodokmen.net.http import Fetcher
from rodokmen.net.rules import load_rules
from rodokmen.output import Output
from rodokmen.project import Project, find_config, load_project
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding

# kinds a geocoded village may be; UNKNOWN: places converted from the old project often have no kind
_SETTLEMENT_KINDS = frozenset(
    {PlaceKind.MUNICIPALITY, PlaceKind.TOWN_PART, PlaceKind.VILLAGE, PlaceKind.SETTLEMENT, PlaceKind.UNKNOWN}
)
_OSM_KINDS = {
    "city": PlaceKind.MUNICIPALITY,
    "town": PlaceKind.MUNICIPALITY,
    "municipality": PlaceKind.MUNICIPALITY,  # the border of the municipality itself
    "village": PlaceKind.VILLAGE,
    "hamlet": PlaceKind.SETTLEMENT,
    "suburb": PlaceKind.TOWN_PART,
    "quarter": PlaceKind.TOWN_PART,
    "neighbourhood": PlaceKind.TOWN_PART,
    "borough": PlaceKind.TOWN_PART,
    "city_district": PlaceKind.TOWN_PART,
    "locality": PlaceKind.LOCALITY,
}
# their point is somewhere in the middle of a large area, a distance from it says nothing
_WIDE_KINDS = frozenset(
    {
        PlaceKind.COUNTRY,
        PlaceKind.LAND,
        PlaceKind.REGION,
        PlaceKind.DISTRICT,
        PlaceKind.MANOR,
        PlaceKind.JUDICIAL_DISTRICT,
        PlaceKind.DEANERY,
        PlaceKind.DIOCESE,
    }
)
_SOURCES = {CoordsSource.OSM: "z OpenStreetMap", CoordsSource.RUIAN: "z RÚIAN", CoordsSource.MANUAL: "zadané ručně"}


class ExistingPlace(Frozen):
    """A place of the project the coordinates may belong to."""

    id: str
    name: str
    kind: PlaceKind
    coords: Coords | None = None


class PlaceGeocodeOutput(Output):
    warnings: tuple[str, ...]  # first, so that it is read first
    notes: tuple[str, ...]
    name: str
    candidates: tuple[Candidate, ...]
    existing: tuple[ExistingPlace, ...]
    draft: Finding | None  # for `write`; None = a person has to choose first, or there is no project

    def as_text(self) -> str:
        lines = [f"!!! {warning}" for warning in self.warnings]
        lines.append(f"Kandidáti pro „{self.name}“:")
        for number, found in enumerate(self.candidates, 1):
            distance = "" if found.km is None else f"; {found.km:.0f} km od {found.from_place}"
            lines.append(f"  {number}. {found.display_name}")
            lines.append(f"     souřadnice {found.coords.lat}, {found.coords.lon}{distance}")
        for place in self.existing:
            at = "bez souřadnic" if place.coords is None else f"{place.coords.lat}, {place.coords.lon}"
            lines.append(f"V projektu: {place.id} {place.name} ({place.kind.value}), {at}")
        lines += self.notes
        if self.draft is None:
            lines.append("Koncept: žádný.")
        else:
            lines.append("Koncept pro zápis (nic není zapsáno):")
            lines.append(self.draft.model_dump_json(exclude_defaults=True))
        return "\n".join(lines)


@dataclass(frozen=True)
class _Places:
    """What the project knows, read before the network is asked."""

    others: tuple[NamedCoords, ...] = ()
    near: NamedCoords | None = None
    existing: tuple[Place, ...] = ()  # the places that may be the geocoded one
    other_kinds: tuple[Place, ...] = ()  # of the name, but no settlement: only `--place` picks them


def run_place_geocode(
    start: Path, name: str, *, near: str | None = None, place: str | None = None, fetcher: Fetcher | None = None
) -> PlaceGeocodeOutput:
    """`name` may carry a neighbouring village after a comma; `place` picks the place of the project to update."""
    short = name.split(",")[0].strip()
    if not short:
        raise RodokmenError("usage", "Chybí název obce.", "Zadej název obce, kterou mám najít.")
    project = load_project(start) if find_config(start) else None
    if project is not None:
        places = _read_places(project, short, near, place)
    elif near is None and place is None:
        places = _Places()
    else:
        raise RodokmenError(
            "project_not_found", "Ve složce není projekt, --near a --place potřebují místa projektu.", "rodokmen init"
        )
    root = project.root if project else None
    ctx = ArchiveContext(fetcher=fetcher or Client.default(root), rules=load_rules(project), root=root)
    result = geocode(ctx, name.strip(), places.others, near=places.near)
    return _output(short, result, places, in_project=project is not None, narrowed="," in name)


def _read_places(project: Project, name: str, near: str | None, picked: str | None) -> _Places:
    near_id, picked_id = (None if text is None else _place_id(text) for text in (near, picked))
    with Store.open(project) as store, store.read():
        places = [entity for entity in store.iter(EntityKind.PLACE) if isinstance(entity, Place)]
        near_place = None if near_id is None else store.get_as(Place, near_id)
        picked_place = None if picked_id is None else store.get_as(Place, picked_id)
    other_kinds: tuple[Place, ...] = ()
    if picked_place is None:
        named = [p for p in places if _is_named(p, name)]
        existing = tuple(p for p in named if p.kind in _SETTLEMENT_KINDS)
        other_kinds = tuple(p for p in named if p.kind not in _SETTLEMENT_KINDS)
    else:
        existing = (picked_place,)
    # the parish or the street of the same name lies in the village that is looked for: no neighbour to measure from
    geocoded = {p.id for p in existing} | {
        p.id for p in places if _is_named(p, name) and p.kind not in _SETTLEMENT_KINDS
    }
    others = tuple(
        _named(p, p.coords)
        for p in places
        if p.coords is not None and p.id not in geocoded and p.kind not in _WIDE_KINDS
    )
    measured_from = None if near_place is None else _near(near_place)
    return _Places(others=others, near=measured_from, existing=existing, other_kinds=other_kinds)


def _is_named(place: Place, name: str) -> bool:
    wanted = normalize(name)
    return any(normalize(n.text) == wanted for n in place.names)


def _place_id(text: str) -> PlaceId:
    try:
        return PlaceId(text)
    except ValueError as exc:
        raise RodokmenError("bad_id", f"{text} není ID místa.", "ID místa vypadá jako mi-0001.") from exc


def _named(place: Place, coords: Coords) -> NamedCoords:
    return NamedCoords(name=place.current_name, coords=coords)


def _near(place: Place) -> NamedCoords:
    if place.coords is None:
        raise RodokmenError(
            "no_coords",
            f"Místo {place.id} ({place.current_name}) nemá souřadnice, nejde od něj měřit.",
            "Zadej do --near místo, které souřadnice má.",
        )
    return _named(place, place.coords)


def _output(
    name: str, result: GeocodeResult, places: _Places, *, in_project: bool, narrowed: bool
) -> PlaceGeocodeOutput:
    """`narrowed` = the query already had a neighbouring village."""
    warnings, notes = list(result.warnings), list[str]()
    several_hits, several_places = len(result.candidates) > 1, len(places.existing) > 1
    if several_hits:
        warnings.insert(0, _several_warning(name, result, narrowed=narrowed))
    elif any(c.km is not None and c.km > FAR_KM for c in result.candidates):
        warnings.append(_far_warning(name, settlement=result.settlement, narrowed=narrowed))
    if several_places:
        ids = ", ".join(p.id for p in places.existing)
        warnings.insert(
            0,
            f"POZOR: v projektu je víc míst „{name}“ ({ids}), koncept nevybírám. "
            "Spusť znovu s --place a ID toho pravého.",
        )
    warnings += _picked_warnings(name, places.existing)
    if result.truncated and not several_hits:
        notes.append("Nominatim vrací nejvýš 5 výsledků a vrátil jich 5: stejnojmenných míst může být víc.")
    if result.candidates[0].km is None:
        notes.append("Vzdálenost od ostatních míst nešlo zkontrolovat: žádné jiné se souřadnicemi k porovnání není.")
    if places.other_kinds:
        listed = ", ".join(f"{p.id} ({p.kind.value})" for p in places.other_kinds)
        notes.append(f"Stejné jméno má i {listed}, to ale není obec; souřadnice mu dáš jen přes --place.")
    draft = None
    if not in_project:
        notes.append("Mimo projekt: jen kandidáti, bez konceptu.")
    elif not result.settlement:
        notes.append("Obec toho jména se nenašla, koncept nedělám: když je místo správné, souřadnice zadej ručně.")
    elif not (several_hits or several_places):
        draft = _draft(name, result.candidates[0], places.existing)
        for place in places.existing:
            _compare_old(place, result.coords, warnings, notes)
    return PlaceGeocodeOutput(
        warnings=tuple(warnings),
        notes=tuple(notes),
        name=name,
        candidates=result.candidates,
        existing=tuple(
            ExistingPlace(id=p.id, name=p.current_name, kind=p.kind, coords=p.coords) for p in places.existing
        ),
        draft=draft,
    )


def _several_warning(name: str, result: GeocodeResult, *, narrowed: bool) -> str:
    more = " (vypsáno z nejvýš 5 výsledků, může jich být víc)" if result.truncated else ""
    if result.settlement:
        found = f"POZOR – SOUSEDNÍ OBEC: obcí „{name}“ je víc{more}, žádnou nevybírám."
    else:
        found = f"POZOR: míst „{name}“ je víc{more}, žádné z nich není obec a žádné nevybírám."
    if narrowed:
        return f"{found} Sousední obec už v názvu je: správný bod vyber ručně ze seznamu kandidátů."
    return f'{found} Spusť znovu se sousední obcí v názvu: rodokmen place geocode "{name}, <sousední obec>".'


def _far_warning(name: str, *, settlement: bool, narrowed: bool) -> str:
    if settlement:
        found = "POZOR – SOUSEDNÍ OBEC: nejspíš jiná obec stejného jména."
    else:
        found = "POZOR: nejspíš jiné místo stejného jména."
    if narrowed:
        return f"{found} Sousední obec už v názvu je: když to není ono, souřadnice zadej ručně."
    return (
        f"{found} Když to není ono, spusť znovu se sousední obcí v názvu: "
        f'rodokmen place geocode "{name}, <sousední obec>".'
    )


def _picked_warnings(name: str, existing: tuple[Place, ...]) -> list[str]:
    """What is odd about a place picked by `--place`; places matched by name never are."""
    warnings: list[str] = []
    for place in existing:
        if not _is_named(place, name):
            warnings.append(
                f"POZOR: místo {place.id} se jmenuje „{place.current_name}“, ne „{name}“ – zkontroluj --place."
            )
        if place.kind not in _SETTLEMENT_KINDS:
            warnings.append(f"POZOR: místo {place.id} není obec (druh {place.kind.value}) – patří mu tyhle souřadnice?")
    return warnings


def _compare_old(place: Place, new: Coords, warnings: list[str], notes: list[str]) -> None:
    """The draft replaces the coordinates of `place`: loud when they were set by hand or are elsewhere."""
    old = place.coords
    if old is None:
        return
    km = distance_km(old, new)
    if km > SAME_PLACE_KM or old.source in (CoordsSource.MANUAL, CoordsSource.RUIAN):
        warnings.append(
            f"POZOR: {place.id} už má souřadnice {old.lat}, {old.lon} ({_SOURCES[old.source]}), nový bod je "
            f"{km:.1f} km od nich – koncept je přepíše. Zkontroluj, který bod platí."
        )
    else:
        notes.append(f"{place.id} už souřadnice má ({old.lat}, {old.lon}), koncept je přepíše.")


def _draft(name: str, found: Candidate, existing: tuple[Place, ...]) -> Finding:
    value: JsonValue = found.coords.model_dump(mode="json", exclude_none=True)
    if existing:
        return Finding(updates=(Update(id=existing[0].id, set={"coords": value}),))
    kind = _OSM_KINDS.get(found.osm_type or "", PlaceKind.UNKNOWN)
    data: JsonValue = {"kind": kind.value, "names": [{"text": name}], "coords": value}
    return Finding(drafts=(Draft(kind=EntityKind.PLACE, key="@obec", data=data),))
