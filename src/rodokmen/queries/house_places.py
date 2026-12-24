"""Where the houses of the facts stand.

A fact keeps what its source says, the village and the number. The point belongs to a place of the kind `building`
under that village, named „č. p.“ and the number, and is found by the two. How sure it is says its source: `manual`
was put there by a person from an old map, anything else is only today's house of the same number.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import Final

from rodokmen.model.common import Place
from rodokmen.model.conclusions import AttributeFact, EventFact, Person
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates import GenDate, known_bounds
from rodokmen.model.enums import Certainty, CoordsSource, PlaceKind
from rodokmen.model.ids import PlaceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Record
from rodokmen.queries.facts import AnyFact
from rodokmen.queries.houses import house_key, is_house
from rodokmen.rules.privacy import is_private_in, limits_of
from rodokmen.rules.warnings.base import column, each, find, find_fact
from rodokmen.storage.store import Store

type VillageHouse = tuple[PlaceId, str]  # the village and `house_key`

_HOME: Final = "Česko"  # RÚIAN has no other


def is_estimate(place: Place) -> bool:
    """The number may have belonged to another house then."""
    return place.kind is PlaceKind.BUILDING and place.coords is not None and place.coords.source != CoordsSource.MANUAL


def buildings(store: Store) -> dict[VillageHouse, Place]:
    """Of the places, by the village and the number in any of their names."""
    found: dict[VillageHouse, Place] = {}
    for place in each(store, EntityKind.PLACE, Place):
        if place.kind is PlaceKind.BUILDING:
            for name in place.names:
                for parent in place.parents:
                    found.setdefault((parent.place, house_key(name.text)), place)
    return found


def house_of(fact: AnyFact) -> VillageHouse | None:
    if not isinstance(fact, EventFact | AttributeFact) or fact.value.place is None:
        return None
    ref = fact.value.place
    return (ref.place, house_key(ref.house_number or "")) if ref.place is not None and is_house(ref) else None


def is_of_old_times(store: Store, fact: AnyFact, born_from: int) -> bool:
    """Surely before the year `privacy_born_from`: by its own date, without one by all the records it stands on.
    In a later house somebody living may live."""
    if not isinstance(fact, EventFact | AttributeFact):
        return False
    if fact.value.date is not None:
        return _is_before(fact.value.date, born_from)
    records = [find(store, Record, e.record) if isinstance(e, EvidenceRef) else None for e in fact.evidence]
    return bool(records) and all(r is not None and _is_before(r.date, born_from) for r in records)


def _is_before(date: GenDate | None, year: int) -> bool:
    bounds = known_bounds(date) if date is not None else None
    return bounds is not None and bounds.latest is not None and bounds.latest.year < year


def unlocated(store: Store, config: ProjectConfig, facts: Iterable[AnyFact] | None = None) -> dict[PlaceId, set[str]]:
    """The numbers of the old houses of `facts` (of all) that have no point, by a Czech village that has one."""
    known = {house for house, place in buildings(store).items() if place.coords is not None}
    found: dict[PlaceId, set[str]] = defaultdict(set)
    for fact in _facts(store) if facts is None else facts:
        house = _old_house(store, fact, config)
        if house is not None and house not in known:
            found[house[0]].add(house[1])
    return dict(found)


def _old_house(store: Store, fact: AnyFact, config: ProjectConfig) -> VillageHouse | None:
    """The house of the fact when RÚIAN may know it, never one of the living."""
    house = house_of(fact)
    if house is None or not re.fullmatch(r"[1-9][0-9]*", house[1]):
        return None
    if fact.negated or fact.restriction is not None or fact.certainty is Certainty.DISPROVED:
        return None
    person = find(store, Person, fact.person)
    if person is None or is_private_in(store, person, limits_of(config)):
        return None
    if not is_of_old_times(store, fact, config.privacy_born_from):
        return None
    village = find(store, Place, house[0])
    return house if village is not None and is_locatable(village) else None


def is_locatable(village: Place) -> bool:
    coords = village.coords
    return coords is not None and (coords.label is None or coords.label.split(",")[-1].strip() == _HOME)


def village_names(village: Place) -> set[str]:
    """As the register may call it: „Lhota (Testov)“ is Lhota, „Praha-Testov“ is Testov."""
    texts = [n.text for n in village.names]
    if village.coords is not None and village.coords.label:
        texts.append(village.coords.label.split(",")[0])
    plain = {re.sub(r"\s*\(.*?\)", "", text).strip() for text in texts}
    return plain | {text.removeprefix("Praha-").strip() for text in plain}


def _facts(store: Store) -> Iterator[AnyFact]:
    for id in column(store, "select id from fact"):
        if (fact := find_fact(store, id)) is not None:
            yield fact
