"""The map: where the ancestors lived, by family lines."""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from typing import Final

from rodokmen.model.conclusions import EventFact, NameFact
from rodokmen.model.enums import SINGLE_FACTS, FactKind
from rodokmen.model.ids import PersonId, PlaceId, SurnameId
from rodokmen.model.values import Coords
from rodokmen.site.context import SiteContext
from rodokmen.site.fact_rows import is_of_the_living
from rodokmen.site.model import MapEvent, MapGroup, MapPlace
from rodokmen.site.texts import plain
from rodokmen.storage.layout import id_key

GENERATION: Final = 25  # years between a parent and the first child, only to guess an order


def map_places(ctx: SiteContext) -> tuple[MapPlace, ...]:
    """The places with coordinates of their own or of a place they lie in."""
    lived: dict[PlaceId, dict[PersonId, list[int]]] = defaultdict(lambda: defaultdict(list))
    for id in ctx.numbers:
        if not ctx.is_living(id):
            for place, year in _stays(ctx, id):
                lived[place][id] += [year] if year is not None else []
    places: list[MapPlace] = []
    for place in sorted(lived, key=id_key):
        coords = coords_of(ctx, place)
        if coords is None:
            continue
        years = [year for found in lived[place].values() for year in found]
        places.append(
            MapPlace(
                name=plain(ctx, ctx.place(place).current_name, entity=place, field="names"),
                lat=coords.lat,
                lon=coords.lon,
                years=_years(years),
                groups=_groups(ctx, list(lived[place])),
            )
        )
    return tuple(places)


def map_events(ctx: SiteContext, places: Sequence[MapPlace]) -> tuple[MapEvent, ...]:
    """What the facts of the ancestors tell with a place, in the order of time. What is known only from the birth of a
    living child is left out whole: it would lead to where the child was born."""
    index = {(p.name, p.lat, p.lon): i for i, p in enumerate(places)}
    found: dict[MapEvent, None] = {}
    for id in ctx.numbers:
        if ctx.is_living(id):
            continue
        for fact in ctx.facts(id):
            if isinstance(fact, NameFact) or fact.value.place is None or fact.value.place.place is None:
                continue
            if is_of_the_living(ctx, fact) or (fact.kind in SINGLE_FACTS and fact != ctx.fact(id, fact.kind)):
                continue
            place, date = fact.value.place.place, fact.value.date
            name = plain(ctx, ctx.place(place).current_name, entity=place, field="names")
            coords = coords_of(ctx, place)
            year = date.start.year if date is not None and date.start is not None else None
            event = MapEvent(
                person=ctx.link(id),
                line=ctx.line_of(id),
                kind=fact.kind,
                year=year,
                order=year if year is not None or fact.kind is not FactKind.BIRTH else _birth_guess(ctx, id),
                place=name,
                at=index.get((name, coords.lat, coords.lon)) if coords is not None else None,
                certainty=fact.certainty,
            )
            found[event] = None
    return tuple(sorted(found, key=_event_key))


def _event_key(event: MapEvent) -> tuple[bool, int, tuple[object, ...], int, str]:
    order = event.order if event.order is not None else 0
    who = id_key(event.person.id or "")
    return event.order is None, order, who, list(FactKind).index(event.kind), event.place


def _birth_guess(ctx: SiteContext, person: PersonId) -> int | None:
    """A generation before the oldest child. Living children do not count: the guess would tell their year."""
    years: list[int] = []
    for child in ctx.children.get(person, ()):
        if not ctx.is_living(child):
            year = _birth_year(ctx, child)
            years += [year] if year is not None else []
    return min(years) - GENERATION if years else None


def _birth_year(ctx: SiteContext, person: PersonId) -> int | None:
    fact = ctx.fact(person, FactKind.BIRTH)
    date = fact.value.date if isinstance(fact, EventFact) else None
    return date.start.year if date is not None and date.start is not None else _birth_guess(ctx, person)


def _stays(ctx: SiteContext, person: PersonId) -> Iterator[tuple[PlaceId, int | None]]:
    """Every place a fact of the person tells of, with its year; of the births and other single facts the best one."""
    for fact in ctx.facts(person):
        if isinstance(fact, NameFact) or fact.value.place is None or fact.value.place.place is None:
            continue
        if fact.kind not in SINGLE_FACTS or fact == ctx.fact(person, fact.kind):
            date = fact.value.date if not is_of_the_living(ctx, fact) else None
            yield fact.value.place.place, date.start.year if date is not None and date.start is not None else None


def _groups(ctx: SiteContext, persons: list[PersonId]) -> tuple[MapGroup, ...]:
    """The parents and grandparents first, then the lines."""
    lines: dict[SurnameId | None, list[PersonId]] = defaultdict(list)
    for id in persons:
        lines[ctx.line_of(id)].append(id)
    order = sorted(lines, key=lambda line: (line is not None, id_key(line or "")))
    return tuple(MapGroup(line=line, persons=ctx.links(ctx.by_age(lines[line]))) for line in order)


def _years(years: list[int]) -> str:
    if not years:
        return ""
    first, last = min(years), max(years)
    return str(first) if first == last else f"{first}–{last}"


def coords_of(ctx: SiteContext, place: PlaceId) -> Coords | None:
    """Of the place, else of the nearest one it lies in."""
    queue = [place]
    for id in queue:  # grows while walked: the nearest first
        found = ctx.place(id)
        if found.coords is not None:
            return found.coords
        queue += [parent.place for parent in found.parents if parent.place not in queue]
    return None
