"""rodokmen place geocode --house / --houses: where houses stand, as a draft for `write`; writes no data."""

from pathlib import Path

from pydantic import JsonValue

from rodokmen.archives.base import ArchiveContext
from rodokmen.archives.ruian import RuianHouse, find_houses
from rodokmen.errors import RodokmenError
from rodokmen.model.common import Place
from rodokmen.model.enums import Hierarchy, PlaceKind
from rodokmen.model.ids import PlaceId
from rodokmen.model.kinds import EntityKind
from rodokmen.net.client import Client
from rodokmen.net.http import Fetcher
from rodokmen.net.rules import load_rules
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.book_map import places_named
from rodokmen.queries.house_places import buildings, is_locatable, unlocated, village_names
from rodokmen.queries.houses import house_key
from rodokmen.queries.resolve import resolve_id
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import find
from rodokmen.storage.store import Store
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding

_ESTIMATE = (
    "Je to dnešní dům toho čísla, tehdy mohlo patřit jinému: web ho ukáže jako odhad. Ověříš-li dům na staré mapě, "
    "změň mu coords.source na manual a do note napiš, na které."
)


class HousesFound(Output):
    found: tuple[str, ...]
    several: tuple[str, ...]  # the number is in more parts of the town: nothing is drafted
    missing: tuple[str, ...]  # the pin stays in the middle of the village
    notes: tuple[str, ...]
    draft: Finding | None  # for `write`

    def as_text(self) -> str:
        lines = [*_listed("Nejspíš", self.found), *_listed("Číslo je ve víc částech, nevybírám", self.several)]
        lines += [*_listed("Dnes takový dům není, zůstává střed obce", self.missing), *self.notes]
        if self.draft is None:
            return "\n".join([*lines, "Koncept: žádný."])
        return "\n".join(
            [*lines, "Koncept pro zápis (nic není zapsáno):", self.draft.model_dump_json(exclude_defaults=True)]
        )


def _listed(title: str, items: tuple[str, ...]) -> list[str]:
    return [f"{title}: {len(items)}", *(f"- {item}" for item in items)] if items else []


def run_house_geocode(
    start: Path, village: str | None = None, number: str | None = None, *, fetcher: Fetcher | None = None
) -> HousesFound:
    """The house of one number, or without a village all old houses of the data that have no point yet."""
    project = load_project(start)
    with Store.open(project) as store, store.read():
        if village is None:
            wanted = unlocated(store, project.config)
        else:
            wanted = {_village(store, village): {_number(number or "")}}
        places = [p for id in sorted(wanted, key=id_key) if (p := find(store, Place, id)) is not None]
        known = buildings(store)
    ctx = ArchiveContext(fetcher=fetcher or Client.default(project.root), rules=load_rules(project), root=project.root)
    found: list[str] = []
    several: list[str] = []
    missing: list[str] = []
    drafts: list[Draft] = []
    updates: list[Update] = []
    for place in places:
        assert place.coords is not None  # `is_locatable`
        numbers = sorted(wanted[place.id], key=int)
        houses = find_houses(ctx, village_names(place), place.coords, numbers)
        for n in numbers:
            name = f"{place.current_name} č. p. {n}"
            match houses.get(n, ()):
                case ():
                    missing.append(name)
                case (house,):
                    found.append(f"{name}: {house.coords.lat}, {house.coords.lon} ({house.part})")
                    _add(place.id, house, known.get((place.id, n)), drafts, updates)
                case more:
                    several.append(f"{name}: {', '.join(f'{h.part} ({h.coords.lat}, {h.coords.lon})' for h in more)}")
    draft = Finding(drafts=tuple(drafts), updates=tuple(updates)) if drafts or updates else None
    notes = (_ESTIMATE,) if draft else ()
    return HousesFound(found=tuple(found), several=tuple(several), missing=tuple(missing), notes=notes, draft=draft)


def _add(village: PlaceId, house: RuianHouse, old: Place | None, drafts: list[Draft], updates: list[Update]) -> None:
    coords = house.coords.model_dump(mode="json", exclude_none=True)
    if old is not None:
        updates.append(Update(id=old.id, set={"coords": coords}))
        return
    data: JsonValue = {
        "kind": PlaceKind.BUILDING.value,
        "names": [{"text": f"č. p. {house.number}"}],
        "parents": [{"place": str(village), "hierarchy": Hierarchy.CIVIL.value}],
        "coords": coords,
    }
    drafts.append(Draft(kind=EntityKind.PLACE, key=f"@dum_{village.replace('-', '_')}_{house.number}", data=data))


def _number(text: str) -> str:
    number = house_key(text)
    if not (number.isascii() and number.isdigit()):
        raise RodokmenError("bad_house", f"RÚIAN zná jen celá čísla popisná, ne „{text}“.", "zadej třeba --house 12")
    return number.lstrip("0") or "0"


def _village(store: Store, text: str) -> PlaceId:
    ids = [resolve_id(store, text).id] if text.startswith("mi-") else sorted(places_named(store, text), key=id_key)
    if len(ids) != 1:
        raise RodokmenError("bad_place", f"Obec „{text}“ je v projektu víckrát: {', '.join(ids)}.", "zadej její ID")
    place = find(store, Place, ids[0])
    if place is None or not is_locatable(place):
        raise RodokmenError(
            "no_coords", f"{ids[0]} nemá souřadnice, nebo neleží v Česku.", "nejdřív: rodokmen place geocode OBEC"
        )
    return place.id
