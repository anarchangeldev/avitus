"""What of the calendar of history the website shows: milestones for all, and a few events on the card of a person.

It says what went on in the land where the person lived, never that it touched the person.
"""

from collections.abc import Iterable, Set
from typing import Final

from rodokmen.model.conclusions import AttributeFact, EventFact
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import PersonId
from rodokmen.queries.calendar import HistoricEvent
from rodokmen.queries.lands import areas_of, land_of
from rodokmen.site.context import SiteContext
from rodokmen.site.model import Milestone, TimesRow

_ON_CARD: Final = 3  # more would be the same lesson of history on every card


def milestones(events: Iterable[HistoricEvent]) -> tuple[Milestone, ...]:
    """By the year; a long event may give its end as well."""
    found: list[Milestone] = []
    for e in events:
        if e.kind != "milník" or e.short is None or e.regions:
            continue
        found.append(Milestone(year=e.start, text=e.short, weight=e.weight))
        if e.end is not None and e.short_end is not None:
            found.append(Milestone(year=e.end, text=e.short_end, weight=e.weight))
    return tuple(sorted(found, key=lambda m: m.year))


def lived_through(
    events: Iterable[HistoricEvent], born: int, last: int, areas: Set[str], land: str | None
) -> tuple[TimesRow, ...]:
    """What began between the years: first of the region, then curiosities, which few people know, then the rest."""
    fitting = [e for e in events if e.short and born < e.start <= last and e.concerns(areas, land)]
    fitting.sort(key=lambda e: (not e.regions, e.kind != "zajímavost", -e.weight, e.start))
    chosen = sorted(fitting[:_ON_CARD], key=lambda e: e.start)
    return tuple(
        TimesRow(year=e.start, years=e.years, age=e.start - born, text=e.short or "", url=next(iter(e.sources), None))
        for e in chosen
    )


def times_of(ctx: SiteContext, id: PersonId) -> tuple[TimesRow, ...]:
    """Nothing after the last year the person is known to have lived."""
    dated = [
        (f.kind, f.value.date.start.year)
        for f in ctx.facts(id)
        if isinstance(f, EventFact) and f.value.date is not None and f.value.date.start is not None
    ]
    birth = ctx.fact(id, FactKind.BIRTH) or ctx.fact(id, FactKind.BAPTISM)
    value = birth.value if isinstance(birth, EventFact) else None
    if ctx.is_living(id) or value is None or value.date is None or value.date.start is None:
        return ()
    died = [year for kind, year in dated if kind is FactKind.DEATH]
    last = min(died) if died else max(year for kind, year in dated if kind not in _AFTER_DEATH)
    places = [f.value.place.place for f in ctx.facts(id) if isinstance(f, EventFact | AttributeFact) and f.value.place]
    known = [p for p in places if p is not None]
    home = value.place.place if value.place is not None else None
    land = land_of(ctx.store, home or known[0]) if home or known else None
    areas = frozenset[str]().union(*(areas_of(ctx.store, p) for p in known))
    return lived_through(ctx.calendar, value.date.start.year, last, areas, land)


_AFTER_DEATH: Final = (FactKind.BURIAL, FactKind.MEMORIAL)
