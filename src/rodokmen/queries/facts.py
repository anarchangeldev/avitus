"""The facts of a person as they are shown: the preferred one (plan 4 decision 5), conflicts, the display name and
the years of life. Nothing here is stored (typy.md 7).

Candidates are picked from the index of the `Store`; only their files are read.
"""

from collections.abc import Hashable, Iterable, Sequence

from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact, Person
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.enums import SINGLE_FACTS, Certainty, DateModifier, DateQuality, FactKind, NameKind, SourceQuality
from rodokmen.model.ids import FactId, PersonId, SourceId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Source
from rodokmen.model.values import PersonName, PlaceRef
from rodokmen.rules.integrity import id_key
from rodokmen.storage.store import Store

type AnyFact = NameFact | EventFact | AttributeFact

NO_NAME = "(bez jména)"

# lower is better; `disproved` is never a candidate
_CERTAINTY_RANK = {
    Certainty.DOCUMENTED: 0,
    Certainty.PROBABLE: 1,
    Certainty.FAMILY: 2,
    Certainty.FOREIGN_TREE: 2,
    Certainty.DISPUTED: 3,
}
_QUALITY_RANK = {SourceQuality.ORIGINAL: 0, SourceQuality.DERIVATIVE: 1, SourceQuality.AUTHORED: 2}
_NO_QUALITY = len(_QUALITY_RANK)  # evidence without a record in the database
# the groups in which a person has one value only (`cardinality`)
_SINGLE_GROUPS = ((FactKind.NAME, NameKind.BIRTH), *((kind, None) for kind in SINGLE_FACTS))


class Conflict(Frozen):
    kind: FactKind
    name_kind: NameKind | None
    facts: tuple[FactId, ...]  # in ID order
    preferred: FactId | None  # the fact marked as preferred; None = nobody has decided yet


def weakest(certainties: Iterable[Certainty]) -> Certainty:
    """The least certain of them; documented when there is none."""
    return max(certainties, key=_CERTAINTY_RANK.__getitem__, default=Certainty.DOCUMENTED)


def candidate_facts(store: Store, person: PersonId, kind: FactKind) -> tuple[AnyFact, ...]:
    """Facts of `kind` that are neither negated nor disproved, in ID order."""
    return _candidates(store, person, kind, None)


def preferred_fact(store: Store, person: PersonId, kind: FactKind, name_kind: NameKind | None = None) -> AnyFact | None:
    """The candidate to show: marked `preferred`, then the most certain, then the one with the best source, then
    the lowest ID. None without a candidate. `name_kind` narrows names to one kind."""
    return best_fact(store, _candidates(store, person, kind, name_kind))


def conflicts(store: Store, person: PersonId) -> tuple[Conflict, ...]:
    """Kinds with a single value whose candidates have different values (`value_key`), whether or not one of them
    is preferred; `facts` are all the candidates, also those that agree with each other."""
    found: list[Conflict] = []
    for kind, name_kind in _SINGLE_GROUPS:
        facts = _candidates(store, person, kind, name_kind)
        if len({value_key(f) for f in facts}) < 2:
            continue
        preferred = next((f.id for f in facts if f.preferred), None)
        ids = tuple(f.id for f in facts)
        found.append(Conflict(kind=kind, name_kind=name_kind, facts=ids, preferred=preferred))
    return tuple(found)


def value_key(fact: AnyFact) -> Hashable:
    """What the fact says, without how its source words it: two facts of one person and kind with equal keys agree
    (no conflict; a duplicate for rule K17). The key holds neither the kind nor the person, so compare only within
    one kind.

    - date: the `bounds()` days, so the spelling, `quality`, calendar and reading notes do not count; a date that
      cannot be interpreted is its `original` text;
    - place: the `PlaceId`, else the `original` text (the house number does not count);
    - event: date and place (not age or cause); name: kind, given name, prefix, surname, period and other forms
      (not the register link `surname_id`); attribute: text, date, period and place.
    """
    match fact:
        case EventFact(value=event):
            return (_date_key(event.date), _place_key(event.place))
        case NameFact(value=value):
            name = value.name
            forms = frozenset((f.lang, f.given, f.surname) for f in name.forms)
            return (name.kind, name.given, name.prefix, name.surname, _period_key(name.period), forms)
        case AttributeFact(value=attribute):
            when = (_date_key(attribute.date), _period_key(attribute.period))
            return (attribute.text, *when, _place_key(attribute.place))


def display_name(store: Store, person: PersonId) -> str:
    """The manual override, else the preferred birth name, else any preferred name."""
    return shown_name(store, store.get_as(Person, person), candidate_facts(store, person, FactKind.NAME))


def shown_name(store: Store, person: Person, candidates: Sequence[AnyFact]) -> str:
    """`display_name` chosen among `candidates` only."""
    if person.display_name:
        return person.display_name
    shown = [f for f in candidates if isinstance(f, NameFact) and name_text(f.value.name)]
    births = [f for f in shown if f.value.name.kind is NameKind.BIRTH]
    best = best_fact(store, births or shown)
    return name_text(best.value.name) if isinstance(best, NameFact) else NO_NAME


def life_years(store: Store, person: PersonId) -> str:
    """„1801–1870“, „* 1801“, „† 1870“ or „“, from the preferred birth and death; a year that is not sure has one of
    „asi“, „před“ and „po“ before it."""
    return years_text(preferred_fact(store, person, FactKind.BIRTH), preferred_fact(store, person, FactKind.DEATH))


def years_text(birth: AnyFact | None, death: AnyFact | None) -> str:
    born, died = _year(birth), _year(death)
    if born and died:
        return f"{born}–{died}"
    if born:
        return f"* {born}"
    return f"† {died}" if died else ""


def _candidates(store: Store, person: PersonId, kind: FactKind, name_kind: NameKind | None) -> tuple[AnyFact, ...]:
    wanted = name_kind.value if name_kind is not None else None
    rows = store.conn.execute(
        "select id from fact where person = ? and kind = ? and negated = 0 and (? is null or name_kind = ?)",
        (person, kind.value, wanted, wanted),
    )
    ids = sorted((str(r[0]) for r in rows), key=id_key)
    facts = (store.get(FactId(i)) for i in ids)
    kept = (f for f in facts if isinstance(f, NameFact | EventFact | AttributeFact))
    return tuple(f for f in kept if f.certainty is not Certainty.DISPROVED)


def surest_fact(facts: Sequence[AnyFact]) -> AnyFact:
    """The most certain of `facts`, the preferred one among equals: the one to keep when they say the same."""
    return min(facts, key=lambda f: (_CERTAINTY_RANK[f.certainty], not f.preferred))


def best_fact(store: Store, facts: Sequence[AnyFact]) -> AnyFact | None:
    """The first of `facts` (in ID order) by `preferred`, certainty and source quality. Sources are read only
    when the first two do not decide."""
    if not facts:
        return None
    ranks = [(not f.preferred, _CERTAINTY_RANK[f.certainty]) for f in facts]
    top = min(ranks)
    tied = [f for f, rank in zip(facts, ranks, strict=True) if rank == top]
    if len(tied) == 1:
        return tied[0]
    seen: dict[SourceId, int] = {}
    return min(tied, key=lambda f: _quality_rank(store, f, seen))  # `min` keeps the first: the lowest ID


def _quality_rank(store: Store, fact: AnyFact, seen: dict[SourceId, int]) -> int:
    """The rank of the best source among the fact's evidence; `seen` saves reading a source twice."""
    best = _NO_QUALITY
    for evidence in fact.evidence:
        if not isinstance(evidence, EvidenceRef):
            continue
        row = store.conn.execute("select source from record where id = ?", (evidence.record,)).fetchone()
        if row is None:
            continue
        source = SourceId(str(row[0]))
        if source not in seen:
            seen[source] = _QUALITY_RANK[store.get_as(Source, source).quality]
        best = min(best, seen[source])
    return best


def _date_key(date: GenDate | None) -> Hashable:
    if date is None:
        return None
    bounds = date.bounds()
    return date.original if bounds is None else (bounds.earliest, bounds.latest)


def _period_key(period: Period | None) -> Hashable:
    return None if period is None else (_date_key(period.start), _date_key(period.end))


def _place_key(place: PlaceRef | None) -> Hashable:
    if place is None:
        return None
    return place.place or place.original


def name_text(name: PersonName) -> str:
    return " ".join(x for x in (name.given, name.prefix, name.surname) if x)


def _year(fact: AnyFact | None) -> str | None:
    """The year the date starts with, None without an interpreted date. One word at most stands before it, for those
    who read the text again (`name_claims`, the website): „před“, „po“, or „asi“ for any other that is not sure."""
    date = fact.value.date if isinstance(fact, EventFact) else None
    if date is None or date.start is None:
        return None
    year = date.start.year  # the year of `bounds().earliest`, or of `latest` for "before"
    match date.modifier:
        case DateModifier.BEFORE:
            return f"před {year}"
        case DateModifier.AFTER:
            return f"po {year}"
        case _:
            sure = date.quality is DateQuality.STATED and (date.end is None or date.end.year == year)
            return str(year) if sure else f"asi {year}"
