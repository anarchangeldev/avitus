"""Any entity as it is stored, who refers to it, and what its kind says beyond the file (`show <id>`)."""

from collections.abc import Callable
from functools import cache
from typing import Annotated, Literal

from pydantic import Field, JsonValue, TypeAdapter

from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.common import Place
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import DetailKind, Hierarchy, PathState, PlaceKind, Thoroughness
from rodokmen.model.ids import EntityId, LeadId, PersonaId, PersonId, PlaceId, RecordId, SearchId, SourceId, SurnameId
from rodokmen.model.kinds import EntityKind, kind_of
from rodokmen.model.research import Lead, Search
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import DateDetail, PlaceDetail
from rodokmen.output import Output
from rodokmen.queries.coverage import coverages_of
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import Clipped, SearchLine, ShortText, clip, search_line
from rodokmen.rules.integrity import id_key
from rodokmen.storage.layout import entity_path
from rodokmen.storage.store import Store

_UNKNOWN = "?"
_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
_SHORT: TypeAdapter[str] = TypeAdapter(ShortText)


def listed[T](clipped: Clipped[T], line: Callable[[T], str], separator: str = ", ") -> str:
    """The items of a clipped list as text, with the number of those left out."""
    text = separator.join(line(item) for item in clipped.items) or "–"
    return f"{text} (+ další: {clipped.more})" if clipped.more else text


class CoveredYears(Frozen):
    search: SearchId
    years: YearRange | None
    thoroughness: Thoroughness

    def as_text(self) -> str:
        years = f"{self.years.start}–{self.years.end}" if self.years else "bez let"
        return f"{years} {label(self.thoroughness)} ({self.search})"


class SourceExtra(Frozen):
    kind: Literal[EntityKind.SOURCE] = EntityKind.SOURCE
    records: int
    coverage: Clipped[CoveredYears]  # by years, parts without them last

    def lines(self) -> list[str]:
        return [f"Zápisů: {self.records}", f"Prohledáno: {listed(self.coverage, CoveredYears.as_text)}"]


class PlaceAncestor(Frozen):
    id: PlaceId
    name: str
    kind: PlaceKind
    hierarchy: Hierarchy

    def as_text(self) -> str:
        return f"{self.name} ({self.id}, {label(self.hierarchy)})"


class PlaceExtra(Frozen):
    kind: Literal[EntityKind.PLACE] = EntityKind.PLACE
    parents: tuple[PlaceAncestor, ...]  # all superior places, the nearest first
    facts: int
    records: int  # naming the place themselves or through a persona

    def lines(self) -> list[str]:
        parents = ", ".join(p.as_text() for p in self.parents) or "–"
        return [f"Nadřazená místa: {parents}", f"Faktů: {self.facts}, zápisů: {self.records}"]


class LeadPath(Frozen):
    text: str  # cut without `--detail`
    state: PathState
    searches: Clipped[SearchLine]

    def as_text(self) -> str:
        searches = listed(self.searches, _search_text, "; ")
        return f"- {self.text} [{label(self.state)}] – hledání: {searches}"


def _search_text(line: SearchLine) -> str:
    return f"{line.id} {label(line.result) if line.result else 'běží'}: {line.goal}"


class LeadExtra(Frozen):
    kind: Literal[EntityKind.LEAD] = EntityKind.LEAD
    paths: Clipped[LeadPath]

    def lines(self) -> list[str]:
        more = [f"(+ další cesty: {self.paths.more})"] if self.paths.more else []
        return ["Cesty:", *(p.as_text() for p in self.paths.items), *more]


class WanderingLine(Frozen):
    place: str
    decade: int
    count: int  # personas
    first_year: int
    last_year: int
    given_names: Clipped[str]

    def as_text(self) -> str:
        years = f"({self.first_year}–{self.last_year})"
        return f"{self.decade} {self.place} {self.count}× {years}: {listed(self.given_names, str)}"


class SurnameExtra(Frozen):
    kind: Literal[EntityKind.SURNAME] = EntityKind.SURNAME
    wandering: Clipped[WanderingLine]  # places × decades, by the first year

    def lines(self) -> list[str]:
        more = [f"(+ další řádky: {self.wandering.more})"] if self.wandering.more else []
        return ["Výskyty po místech a desetiletích:", *(w.as_text() for w in self.wandering.items), *more]


class PersonExtra(Frozen):
    kind: Literal[EntityKind.PERSON] = EntityKind.PERSON
    hint: str

    def lines(self) -> list[str]:
        return [f"Rada: {self.hint}"]


type ShowExtra = Annotated[
    SourceExtra | PlaceExtra | LeadExtra | SurnameExtra | PersonExtra, Field(discriminator="kind")
]


class ShowOutput(Output):
    id: str
    kind: EntityKind
    redirected_from: str | None
    entity: JsonValue  # the entity file as it is
    backlinks: Clipped[str]  # entities referring to it
    extra: ShowExtra | None

    def as_text(self) -> str:
        moved = f", přesměrováno z {self.redirected_from}" if self.redirected_from else ""
        lines = [
            f"{self.id} ({label(self.kind)}{moved})",
            _JSON.dump_json(self.entity).decode(),
            f"Odkazuje sem: {listed(self.backlinks, str)}",
        ]
        return "\n".join(lines + (self.extra.lines() if self.extra else []))


def show(store: Store, id: EntityId, limit: int | None) -> ShowOutput:
    """The entity `id` means now; lists are cut to `limit` (None = whole)."""
    resolved = resolve_id(store, str(id))
    found = resolved.id
    kind = kind_of(store.get(found))  # raises for a broken or duplicate file
    return ShowOutput(
        id=str(found),
        kind=kind,
        redirected_from=str(resolved.redirected_from) if resolved.redirected_from else None,
        entity=_JSON.validate_json((store.root / entity_path(kind, found)).read_bytes()),
        backlinks=clip(_backlinks(store, found), limit),
        extra=_extra(store, found, limit),
    )


def _backlinks(store: Store, id: EntityId) -> list[str]:
    rows = store.conn.execute(
        "select distinct ref.src from ref join entity on entity.id = ref.src where ref.dst = ?", (id,)
    )
    return sorted((str(r[0]) for r in rows), key=id_key)


def _extra(store: Store, id: EntityId, limit: int | None) -> ShowExtra | None:
    match id:
        case SourceId():
            return _source_extra(store, id, limit)
        case PlaceId():
            return _place_extra(store, id)
        case LeadId():
            return _lead_extra(store, id, limit)
        case SurnameId():
            return _surname_extra(store, id, limit)
        case PersonId():
            return PersonExtra(hint=f"použij `rodokmen person show {id}`")
        case _:
            return None


def _source_extra(store: Store, id: SourceId, limit: int | None) -> SourceExtra:
    (records,) = store.conn.execute("select count(*) from record where source = ?", (id,)).fetchone()
    rows = store.conn.execute("select distinct src from ref where dst = ? and field like 'coverage.%.source'", (id,))
    searches = [store.get_as(Search, SearchId(str(r[0]))) for r in rows]
    covered = [
        CoveredYears(search=s.id, years=c.years, thoroughness=c.thoroughness) for s, c in coverages_of(searches, id)
    ]
    covered.sort(key=_by_years)
    return SourceExtra(records=records, coverage=clip(covered, limit))


def _by_years(c: CoveredYears) -> tuple[bool, int, int, int]:
    start, end = (c.years.start, c.years.end) if c.years else (0, 0)
    return (c.years is None, start, end, c.search.number)


def _place_extra(store: Store, id: PlaceId) -> PlaceExtra:
    (facts,) = store.conn.execute(
        """select count(distinct ref.src) from ref join entity on entity.id = ref.src
           where ref.dst = ? and ref.field != 'mark' and entity.kind = ?""",
        (id, EntityKind.FACT.value),
    ).fetchone()
    (records,) = store.conn.execute(
        """select count(distinct coalesce(persona.record, ref.src)) from ref join entity on entity.id = ref.src
           left join persona on persona.id = ref.src
           where ref.dst = ? and ref.field != 'mark' and entity.kind in (?, ?)""",
        (id, EntityKind.RECORD.value, EntityKind.PERSONA.value),
    ).fetchone()
    return PlaceExtra(parents=_ancestor_places(store, id), facts=facts, records=records)


def _ancestor_places(store: Store, id: PlaceId) -> tuple[PlaceAncestor, ...]:
    found: dict[PlaceId, PlaceAncestor] = {}
    queue = list(store.get_as(Place, id).parents)
    for link in queue:  # grows while walked: breadth first
        if link.place in found or link.place == id:
            continue
        place = store.get_as(Place, link.place)
        found[place.id] = PlaceAncestor(id=place.id, name=place.current_name, kind=place.kind, hierarchy=link.hierarchy)
        queue.extend(place.parents)
    return tuple(found.values())


def _lead_extra(store: Store, id: LeadId, limit: int | None) -> LeadExtra:
    paths = [
        LeadPath(
            text=path.text if limit is None else _SHORT.validate_python(path.text),
            state=path.state,
            searches=clip([search_line(store, s) for s in path.searches], limit),
        )
        for path in store.get_as(Lead, id).paths
    ]
    return LeadExtra(paths=clip(paths, limit))


class _Mention(Frozen):
    place: str
    year: int
    given: str


def _surname_extra(store: Store, id: SurnameId, limit: int | None) -> SurnameExtra:
    """Where and when the surname occurs, as the old `vyskyty.py putovani`: personas without a year are left out."""
    rows = store.conn.execute("select distinct persona from persona_name where surname_id = ?", (id,))
    ids = sorted((str(r[0]) for r in rows), key=id_key)

    @cache  # personas share records and places
    def record_of(record: RecordId) -> Record:
        return store.get_as(Record, record)

    @cache
    def place_name(place: PlaceId) -> str:
        return store.get_as(Place, place).current_name

    groups: dict[tuple[str, int], list[_Mention]] = {}
    for persona in ids:
        mention = _mention(store.get_as(Persona, PersonaId(persona)), id, record_of, place_name)
        if mention is not None:
            groups.setdefault((mention.place, mention.year // 10 * 10), []).append(mention)
    lines = [
        WanderingLine(
            place=place,
            decade=decade,
            count=len(found),
            first_year=min(m.year for m in found),
            last_year=max(m.year for m in found),
            given_names=clip(sorted({m.given for m in found}), limit),
        )
        for (place, decade), found in groups.items()
    ]
    lines.sort(key=lambda line: (line.first_year, line.place))
    return SurnameExtra(wandering=clip(lines, limit))


def _mention(
    persona: Persona, surname: SurnameId, record_of: Callable[[RecordId], Record], place_name: Callable[[PlaceId], str]
) -> _Mention | None:
    """The persona's own date and place of the event, else those of its record."""
    record = record_of(persona.record)
    dates = (d.value for d in persona.details if isinstance(d, DateDetail) and d.kind is DetailKind.EVENT_DATE)
    date = next((d for d in dates if d.start), record.date)
    if date is None or date.start is None:
        return None
    places = (d.value for d in persona.details if isinstance(d, PlaceDetail) and d.kind is DetailKind.EVENT_PLACE)
    place = next(places, record.place)
    if place is None:
        where = _UNKNOWN
    elif place.place:
        where = place_name(place.place)
    else:
        where = place.original or _UNKNOWN
    given = next((n.given for n in persona.names if n.surname_id == surname and n.given and n.given.strip()), None)
    return _Mention(place=where, year=date.start.year, given=given.split()[0] if given else _UNKNOWN)
