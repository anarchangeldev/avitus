"""The facts of a dead person as rows of the card, each with the sources it comes from."""

from collections.abc import Hashable, Iterable, Sequence
from html import escape
from typing import Final, NamedTuple

from rodokmen.labels import czech, label
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact
from rodokmen.model.dates import GenDate, Period, known_bounds
from rodokmen.model.enums import SINGLE_FACTS, Certainty, FactKind, NameKind, SourceKind
from rodokmen.model.ids import PersonId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Record, Source
from rodokmen.queries.facts import AnyFact, best_fact, name_text, value_key
from rodokmen.queries.house_places import is_of_old_times
from rodokmen.site.context import SiteContext, date_key, date_text, period_text
from rodokmen.site.coords import ExactCoords, coords_of, exact_coords
from rodokmen.site.model import FactRow, Html, OtherValue, SourceLabel, Spot
from rodokmen.site.texts import place, plain, to_inline

UNKNOWN_YET: Final = "zatím nevíme"
_FIRST: Final = (FactKind.BIRTH, FactKind.BAPTISM)
_LAST: Final = (FactKind.DEATH, FactKind.BURIAL, FactKind.MEMORIAL)
_GAPS: Final = (FactKind.BIRTH, FactKind.DEATH)
_ORDER: Final = {kind: n for n, kind in enumerate(FactKind)}
_NAMES: Final = {
    NameKind.BIRTH: "Rodné jméno",
    NameKind.MARRIED: "Jméno po sňatku",
    NameKind.ALIAS: "Zvaný také",
    NameKind.RELIGIOUS: "Řeholní jméno",
    NameKind.NICKNAME: "Přezdívka",
    NameKind.HOUSE_NAME: "Jméno po chalupě",
}
_WORDS: Final = {
    SourceKind.PARISH_REGISTER_DUPLICATE: "matrika",
    SourceKind.FAMILY_STORY: "od rodiny",
    SourceKind.OTHER: "jiný pramen",
}


class SaidValue(NamedTuple):
    """One value of a fact and the facts that say it, the best one first."""

    facts: tuple[AnyFact, ...]
    date: str
    place: str
    text: Html

    @property
    def words(self) -> str:
        fact = self.facts[0]
        if isinstance(fact, NameFact):
            return name_text(fact.value.name)
        return ", ".join(x for x in (self.date, self.place) if x) or "bez údajů"


def fact_rows(ctx: SiteContext, person: PersonId, facts: Sequence[AnyFact] | None = None) -> tuple[FactRow, ...]:
    """From the birth to the death; between them by date, the undated by the order of `FactKind`. With `facts` only
    those, and no gaps."""
    rows: list[tuple[tuple[int, ...], FactRow]] = []

    def add(values: Sequence[SaidValue]) -> None:
        rows.append((_place_in_order(ctx, values[0].facts[0]), _row(ctx, values)))

    for kind in FactKind:
        own = [f for f in (ctx.facts(person) if facts is None else facts) if f.kind is kind]
        if kind in SINGLE_FACTS and own:
            add(values_of(ctx, own))
        elif kind is FactKind.NAME:
            births = [f for f in own if isinstance(f, NameFact) and f.value.name.kind is NameKind.BIRTH]
            if len(values := values_of(ctx, births)) > 1:  # else it is the name of the card
                add(values)
            for same in _by_value(f for f in own if f not in births).values():
                add([_said(ctx, same)])
        else:
            for same in _by_value(own).values():
                add([_said(ctx, same)])
    if facts is None and person in ctx.numbers:  # an ancestor: the gap is worth seeing
        known = {row.kind for _, row in rows}
        rows += [(_place_in_order(ctx, None, kind), _unknown(kind)) for kind in _GAPS if kind not in known]
    return tuple(row for _, row in sorted(rows, key=lambda t: t[0]))


def _by_value(facts: Iterable[AnyFact]) -> dict[Hashable, list[AnyFact]]:
    found: dict[Hashable, list[AnyFact]] = {}
    for f in facts:
        found.setdefault(value_key(f), []).append(f)
    return found


def values_of(ctx: SiteContext, facts: Sequence[AnyFact]) -> list[SaidValue]:
    """The different values of one kind of fact, the best one first. A source that only says less (no date, no place)
    does not differ: its words go to the value it agrees with."""
    chosen = value_key(_best(ctx, facts)) if facts else None
    found: list[SaidValue] = []
    for _, same in sorted(_by_value(facts).items(), key=lambda t: t[0] != chosen):
        value = _said(ctx, same)
        n = next((n for n, v in enumerate(found) if _agree(v, value)), None)
        if n is None:
            found.append(value)
        else:
            found[n] = _merged(found[n], value)
    return found


def _said(ctx: SiteContext, facts: Sequence[AnyFact]) -> SaidValue:
    best = _best(ctx, facts)
    rest = (f for f in facts if f is not best)
    return SaidValue(facts=(best, *rest), date=fact_date(ctx, best), place=_place(ctx, best), text=_text(ctx, best))


def _agree(a: SaidValue, b: SaidValue) -> bool:
    if isinstance(a.facts[0], EventFact):
        return all(not x or not y or x == y for x, y in ((a.date, b.date), (a.place, b.place)))
    return (a.date, a.place, a.text) == (b.date, b.place, b.text)


def _merged(a: SaidValue, b: SaidValue) -> SaidValue:
    text = a.text if b.text in a.text else _joined(x for x in (a.text, b.text) if x)
    return SaidValue(facts=(*a.facts, *b.facts), date=a.date or b.date, place=a.place or b.place, text=text)


def _best(ctx: SiteContext, facts: Sequence[AnyFact]) -> AnyFact:
    best = best_fact(ctx.store, facts)
    assert best is not None  # `facts` is never empty here
    return best


def _place_in_order(ctx: SiteContext, fact: AnyFact | None, kind: FactKind | None = None) -> tuple[int, ...]:
    kind = fact.kind if fact is not None else kind
    assert kind is not None
    when = None
    if isinstance(fact, EventFact):
        when = fact.value.date
    elif isinstance(fact, AttributeFact):
        when = fact.value.date or (fact.value.period.start if fact.value.period is not None else None)
    if fact is not None and is_of_the_living(ctx, fact):
        when = None
    part = 0 if kind in _FIRST else 2 if kind in _LAST else 1
    return (part, *date_key(when), _ORDER[kind])


def _unknown(kind: FactKind) -> FactRow:
    label = czech(kind).capitalize()
    return FactRow(kind=kind, label=label, date="", place="", text=UNKNOWN_YET, sources=(), others=(), spot=None)


def _row(ctx: SiteContext, values: Sequence[SaidValue]) -> FactRow:
    best, fact = values[0], values[0].facts[0]
    return FactRow(
        kind=fact.kind,
        label=_NAMES[fact.value.name.kind] if isinstance(fact, NameFact) else czech(fact.kind).capitalize(),
        date=best.date,
        place=best.place,
        text=best.text,
        sources=source_labels(ctx, best.facts),
        others=tuple(
            OtherValue(date=v.date, place=v.place, text=v.text, sources=source_labels(ctx, v.facts)) for v in values[1:]
        ),
        spot=next((spot for f in best.facts if (spot := _spot(ctx, f)) is not None), None),
    )


def shown_exactly(ctx: SiteContext, fact: AnyFact) -> ExactCoords | None:
    """The very house or grave only of the old times: in the house of the recently dead somebody living may live."""
    if not ctx.full or isinstance(fact, NameFact) or is_of_the_living(ctx, fact):
        return None
    found = exact_coords(ctx, fact)
    old = found is not None and (found.grave or is_of_old_times(ctx.store, fact, ctx.config.privacy_born_from))
    return found if old else None


def _spot(ctx: SiteContext, fact: AnyFact) -> Spot | None:
    if isinstance(fact, NameFact) or fact.value.place is None or is_of_the_living(ctx, fact):
        return None
    place = fact.value.place.place
    if place is None:
        return None
    name = plain(ctx, ctx.place(place).current_name, entity=place, field="names")
    if (found := shown_exactly(ctx, fact)) is not None:
        return Spot(name=name, lat=found.coords.lat, lon=found.coords.lon, exact=True, guess=found.guess)
    coords = coords_of(ctx, place)
    return Spot(name=name, lat=coords.lat, lon=coords.lon, exact=False, guess=False) if coords is not None else None


def fact_date(ctx: SiteContext, fact: AnyFact) -> str:
    if is_of_the_living(ctx, fact):
        return ""
    match fact:
        case EventFact(value=event):
            return date_text(event.date)
        case AttributeFact(value=attribute):
            return date_text(attribute.date) or period_text(attribute.period)
        case NameFact(value=value):
            return period_text(value.name.period)


def is_of_the_living(ctx: SiteContext, fact: AnyFact) -> bool:
    """The mother lived there when her child was born: the date is the birthday of the child, if the child lives. Her
    own birth and death are hers, whoever else the record names."""
    if fact.kind in (*_FIRST, *_LAST):
        return False
    match fact:
        case EventFact(value=event):
            dates = (event.date,)
        case AttributeFact(value=attribute):
            dates = (attribute.date, *_ends(attribute.period))
        case NameFact(value=value):
            dates = _ends(value.name.period)
    return is_date_of_the_living(ctx, (e for e in fact.evidence if isinstance(e, EvidenceRef)), dates)


def is_date_of_the_living(ctx: SiteContext, evidence: Iterable[EvidenceRef], dates: Iterable[GenDate | None]) -> bool:
    """A record of a living person proves it and one of the dates may be of that record."""
    dates = tuple(dates)
    records = (ctx.store.get_as(Record, e.record) for e in evidence)
    private = [r.date for r in records if ctx.is_private_record(r.id)]
    return any(_may_be_one_year(when, date) for when in private for date in dates)


def _ends(period: Period | None) -> tuple[GenDate | None, ...]:
    return (period.start, period.end) if period is not None else ()


def _may_be_one_year(record: GenDate | None, date: GenDate | None) -> bool:
    if date is None:
        return False
    a, b = known_bounds(record) if record is not None else None, known_bounds(date)
    if a is None or b is None or None in (a.earliest, a.latest, b.earliest, b.latest):
        return True  # nobody can tell
    assert a.earliest and a.latest and b.earliest and b.latest
    return a.earliest.year <= b.latest.year and b.earliest.year <= a.latest.year


def _place(ctx: SiteContext, fact: AnyFact) -> str:
    return "" if isinstance(fact, NameFact) else place(ctx, fact.value.place, entity=fact.id, field="value.place")


def _text(ctx: SiteContext, fact: AnyFact) -> Html:
    parts: list[Html] = []
    match fact:
        case EventFact(value=event):
            if event.age is not None and fact.person not in ctx.restricted.ageless:
                parts.append(f"věk {to_inline(ctx, event.age.original, entity=fact.id, field='value.age')}")
            if event.cause:
                parts.append(f"příčina: {to_inline(ctx, event.cause, entity=fact.id, field='value.cause')}")
        case AttributeFact(value=attribute):
            parts.append(to_inline(ctx, attribute.text, entity=fact.id, field="value.text"))
        case NameFact(value=value):  # a name is a name of this person, it is not searched
            parts.append(escape(name_text(value.name), quote=False))
    parts.append(to_inline(ctx, fact.description, entity=fact.id, field="description"))
    return _joined(p for p in parts if p)


def _joined(parts: Iterable[Html]) -> Html:
    """„mlynář; do roku 1920“, but „mlynář (podle vnučky)“."""
    return "; ".join(parts).replace("; (", " (")


# ---------------------------------------------------------------- sources


def source_labels(ctx: SiteContext, facts: Iterable[AnyFact]) -> tuple[SourceLabel, ...]:
    """Each once; the overview knows only the words, so there may be fewer."""
    found = (
        _source(ctx, f.certainty, ctx.store.get_as(Record, e.record))
        for f in facts
        for e in f.evidence
        if isinstance(e, EvidenceRef)
    )
    return tuple(dict.fromkeys(found))


def _source(ctx: SiteContext, certainty: Certainty, record: Record) -> SourceLabel:
    source = ctx.store.get_as(Source, record.source)
    word = _word(certainty, source.kind)
    if not ctx.full or record.id in ctx.restricted.records:
        return SourceLabel(certainty=certainty, label=word, detail=None, record=None, url=None)
    title = plain(ctx, source.title, entity=source.id, field="title")
    return SourceLabel(
        certainty=certainty,
        label=word,
        detail=", ".join(x for x in (title, where(ctx, record)) if x),
        record=record.id if ctx.has_record_page(record.id) else None,
        url=record.url,
    )


def _word(certainty: Certainty, kind: SourceKind) -> str:
    """Who says it: a fact that is only from the family is not of the register it was looked for in."""
    if certainty is Certainty.FAMILY:
        return "od rodiny"
    if certainty is Certainty.FOREIGN_TREE:
        return label(certainty)
    return source_word(kind)


def source_word(kind: SourceKind) -> str:
    return _WORDS.get(kind, czech(kind))


def where(ctx: SiteContext, record: Record) -> str:
    """„fol. 7, zápis 3“, without what the title says already; the numbers of a foreign tree are nothing to look up
    by."""
    at = record.locator
    named = (("fol.", at.folio), ("s.", at.page), ("zápis", at.entry), ("snímek", at.frame))
    parts = [
        f"{word} {value}" if value[0].isdigit() else value for word, value in named if value and value != record.title
    ]
    if at.text and at.text != record.title:
        parts.append(at.text)
    return plain(ctx, ", ".join(parts), entity=record.id, field="locator")
