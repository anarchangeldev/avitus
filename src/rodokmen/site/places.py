"""The map: where the ancestors lived, by family lines."""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from typing import Final, Literal

from rodokmen.model.conclusions import Couple, CoupleEvent, EventFact, NameFact
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import SINGLE_FACTS, Certainty, CoupleEventKind, DateModifier, FactKind
from rodokmen.model.ids import PersonId, PlaceId, SurnameId
from rodokmen.queries.person import marriage_of
from rodokmen.site.context import SiteContext
from rodokmen.site.coords import coords_of
from rodokmen.site.fact_rows import is_date_of_the_living, is_of_the_living
from rodokmen.site.families import is_living_couple, partner_of
from rodokmen.site.model import MapEvent, MapGroup, MapPartner, MapPlace, PersonLink
from rodokmen.site.texts import plain
from rodokmen.storage.layout import id_key

GENERATION: Final = 25  # years between a parent and the first child, only to guess an order
_LAST: Final = (FactKind.DEATH, FactKind.BURIAL)
_KINDS: Final = (*FactKind, CoupleEventKind.MARRIAGE)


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
    """What the facts and weddings of the ancestors tell with a place, in the order of time. What is known only from the
    birth of a living child is left out whole: it would lead to where the child was born."""
    index = {(p.name, p.lat, p.lon): i for i, p in enumerate(places)}
    found: dict[MapEvent, None] = {}

    def add(
        person: PersonId,
        partner: PersonLink | None,
        kind: FactKind | Literal[CoupleEventKind.MARRIAGE],
        when: GenDate | None,
        where: PlaceId,
        certainty: Certainty,
    ) -> None:
        name = plain(ctx, ctx.place(where).current_name, entity=where, field="names")
        coords = coords_of(ctx, where)
        year = when.start.year if when is not None and when.start is not None else None
        line = ctx.line_of(partner.id) if partner is not None and partner.id is not None else None
        event = MapEvent(
            person=ctx.link(person),
            line=ctx.line_of(person),
            partner=MapPartner(person=partner, line=line) if partner is not None else None,
            kind=kind,
            year=year,
            month=_month(when),
            order=year if year is not None or kind is not FactKind.BIRTH else _birth_guess(ctx, person),
            place=name,
            at=index.get((name, coords.lat, coords.lon)) if coords is not None else None,
            certainty=certainty,
        )
        found[event] = None

    for id in ctx.numbers:
        if ctx.is_living(id):
            continue
        for fact in ctx.facts(id):
            if isinstance(fact, NameFact) or fact.value.place is None or fact.value.place.place is None:
                continue
            if is_of_the_living(ctx, fact) or (fact.kind in SINGLE_FACTS and fact != ctx.fact(id, fact.kind)):
                continue
            add(id, None, fact.kind, fact.value.date, fact.value.place.place, fact.certainty)
    for couple, wedding, place in _weddings(ctx):
        first = next(p for p in couple.partners if p in ctx.numbers)
        add(first, partner_of(ctx, couple, first), CoupleEventKind.MARRIAGE, wedding.date, place, wedding.certainty)
    return tuple(sorted(found, key=_event_key))


def _weddings(ctx: SiteContext) -> Iterator[tuple[Couple, CoupleEvent, PlaceId]]:
    """Of the ancestors, with a place. A wedding is a detail of both, so none where one of them may live."""
    for couple in ctx.couples:
        wedding = marriage_of(couple)
        if wedding is None or wedding.place is None or wedding.place.place is None:
            continue
        if not any(p in ctx.numbers for p in couple.partners) or is_living_couple(ctx, couple):
            continue
        if not is_date_of_the_living(ctx, wedding.evidence, (wedding.date,)):
            yield couple, wedding, wedding.place.place


def _month(when: GenDate | None) -> int | None:
    if when is None or when.modifier is not DateModifier.EXACT or when.start is None:
        return None
    return when.start.month


def _event_key(event: MapEvent) -> tuple[bool, int, int, tuple[object, ...], int, str]:
    order = event.order if event.order is not None else 0
    who = id_key(event.person.id or "")
    return event.order is None, order, _month_guess(event), who, _KINDS.index(event.kind), event.place


def _month_guess(event: MapEvent) -> int:
    """Within one year a birth without a month stays first and a death last."""
    if event.month is not None:
        return event.month
    return 0 if event.kind in (FactKind.BIRTH, FactKind.BAPTISM) else 13 if event.kind in _LAST else 6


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
    for couple, wedding, place in _weddings(ctx):
        if person in couple.partners:
            yield (
                place,
                wedding.date.start.year if wedding.date is not None and wedding.date.start is not None else None,
            )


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
