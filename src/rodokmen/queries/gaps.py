"""What is missing on the ancestral lines: weak links between generations, and events nobody has read in a source yet.

Every ancestor was born, died and mostly married, so an event without a documented fact is something to look for. The
years come from the children, the wedding and the other events; they say where to start, not when it happened.
"""

from collections.abc import Iterable
from enum import StrEnum
from itertools import groupby
from typing import Final

from rodokmen import clock
from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import EventFact, NameFact, ParentChild
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import Certainty, FactKind, RecordKind, RecordState
from rodokmen.model.ids import PersonId, PlaceId, RecordId, RelationshipId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Record
from rodokmen.model.values import PlaceRef
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.facts import AnyFact
from rodokmen.queries.idea_data import IdeaData
from rodokmen.queries.lineage import generation, numbered_ancestors
from rodokmen.queries.next_step import STEP_TEXT, KnownBooks, NextStep, Step
from rodokmen.queries.views import Clipped, PersonRef, clip, person_ref, when_where
from rodokmen.rules.warnings.base import each, find
from rodokmen.storage.store import Store

_CERTAINTY: Final = {
    Certainty.PROBABLE: "pravděpodobné",
    Certainty.FAMILY: "jen z vyprávění rodiny",
    Certainty.FOREIGN_TREE: "jen z cizího stromu",
    Certainty.DISPUTED: "sporné",
}
_YOUNGEST_PARENT, _OLDEST_PARENT, _LONGEST_LIFE = 16, 50, 100
_BEFORE_FIRST_CHILD = 15  # how long before the first known child a wedding is looked for


class Missing(StrEnum):
    DEATH = "death"
    MARRIAGE = "marriage"
    BIRTH = "birth"


_CLOSED_YEARS: Final = {Missing.DEATH: 30, Missing.MARRIAGE: 75, Missing.BIRTH: 100}  # younger books are at offices
EVENT_TEXT: Final = {Missing.DEATH: "úmrtí", Missing.MARRIAGE: "sňatek", Missing.BIRTH: "narození"}


RECORD_KIND: Final = {
    Missing.DEATH: RecordKind.DEATH,
    Missing.MARRIAGE: RecordKind.MARRIAGE,
    Missing.BIRTH: RecordKind.BIRTH,
}
_ENTRIES: Final = (RecordKind.BIRTH, RecordKind.MARRIAGE, RecordKind.BANNS, RecordKind.DEATH)
_STEPS: Final = tuple(Step)
_SHOWN_BOOKS: Final = 3


class WeakLink(Frozen):
    link: RelationshipId
    child: PersonRef
    parent: PersonRef
    generation: int  # of the parent
    certainty: Certainty
    ancestors: int  # who would go with the link, the parent included


class Gap(Frozen):
    person: PersonRef
    partner: PersonRef | None = None
    generation: int
    event: Missing
    certainty: Certainty | None  # of what is known; None = nothing is
    first: int | None  # years to look through
    last: int | None
    place: str | None  # where the nearest known event was
    in_archives: bool  # False = the book may still be at a registry office
    step: Step
    books: tuple[SourceId, ...] = ()  # of `Step.OPEN_BOOK`


class Unread(Frozen):
    """An entry of a register somebody found, and nobody wrote down what it says."""

    record: RecordId
    title: str | None
    kind: RecordKind
    picture: str | None  # in the project
    url: str | None


class GapsOutput(Output):
    links: Clipped[WeakLink]
    gaps: Clipped[Gap]  # from the easiest
    unread: Clipped[Unread]

    def as_text(self) -> str:
        lines = ["Slabá místa linie (na čem visí nejvíc předků):"] if self.links.items else []
        lines += [
            f"- {_name(x.child)} ← {_name(x.parent)}: {_CERTAINTY.get(x.certainty, x.certainty.value)}, "
            f"visí na tom předků: {x.ancestors} ({x.link})"
            for x in self.links.items
        ]
        lines += _more(self.links)
        lines += ["Zápisy bez přepisu, stačí je přečíst:"] if self.unread.items else []
        lines += [_unread_text(u) for u in self.unread.items]
        lines += _more(self.unread)
        for step, gaps in groupby(self.gaps.items, key=lambda g: g.step):
            lines += [STEP_TEXT[step], *(_gap_text(gap) for gap in gaps)]
        return "\n".join([*lines, *_more(self.gaps)]) or "Na linii nic nechybí."


def gaps(store: Store, project: Project, root: PersonId, limit: int | None) -> GapsOutput:
    """The easiest to find first, then by generation; people who may be living are left to the family."""
    data, books = IdeaData(store, project), KnownBooks(store)
    line = {person: generation(numbers) for person, numbers in numbered_ancestors(store, root)}
    links = _weak_links(data, line)
    found = [
        gap
        for person, depth in line.items()
        if not data.person(person).may_live
        for gap in gaps_of(data, books, person, depth)
    ]
    seen: set[frozenset[PersonId]] = set()
    unique: list[Gap] = []
    for gap in sorted(found, key=lambda g: (_STEPS.index(g.step), g.generation)):
        couple = frozenset({gap.person.id, gap.partner.id} if gap.partner else ())
        if couple and couple in seen:
            continue  # the same wedding from the other side
        seen.add(couple)
        unique.append(gap)
    return GapsOutput(links=clip(links, limit), gaps=clip(unique, limit), unread=clip(_unread(store, project), limit))


def _weak_links(data: IdeaData, line: dict[PersonId, int]) -> list[WeakLink]:
    found: list[WeakLink] = []
    for child, depth in line.items():
        for link in data.parents.get(child, ()):
            certainty = data.store.get_as(ParentChild, RelationshipId(link.id)).certainty
            if certainty is not Certainty.DOCUMENTED:
                parent = PersonId(link.parent)
                found.append(
                    WeakLink(
                        link=RelationshipId(link.id),
                        child=person_ref(data.store, child),
                        parent=person_ref(data.store, parent),
                        generation=depth + 1,
                        certainty=certainty,
                        ancestors=len(_above(data, parent)),
                    )
                )
    return sorted(found, key=lambda x: (-x.ancestors, x.generation))


def _above(data: IdeaData, person: PersonId) -> set[str]:
    found: set[str] = set()
    stack = [str(person)]
    while stack:
        if (who := stack.pop()) not in found:
            found.add(who)
            stack += [link.parent for link in data.parents.get(who, ())]
    return found


def _unread(store: Store, project: Project) -> list[Unread]:
    """Those with a picture here first; one that is nowhere to be seen is left out."""
    found: list[Unread] = []
    for record in each(store, EntityKind.RECORD, Record):
        if record.kind not in _ENTRIES or record.transcript is not None or record.state is not RecordState.CURRENT:
            continue
        files = (find(store, MediaFile, m) for m in record.media)
        picture = next((str(m.path) for m in files if m is not None and (project.root / m.path).is_file()), None)
        if picture or record.url:
            found.append(
                Unread(record=record.id, title=record.title, kind=record.kind, picture=picture, url=record.url)
            )
    return sorted(found, key=lambda u: u.picture is None)


def gaps_of(data: IdeaData, books: KnownBooks, person: PersonId, depth: int) -> list[Gap]:
    """The events of one person nobody documented; `depth` is only repeated in them."""
    store = data.store
    birth, death = data.best(person, FactKind.BIRTH), data.best(person, FactKind.DEATH)
    baptism = data.best(person, FactKind.BAPTISM)
    children = [PersonId(c) for c, links in data.parents.items() if any(x.parent == person for x in links)]
    births = [f for c in children if isinstance(f := data.best(c, FactKind.BIRTH), EventFact)]
    child_years = [y for f in births for y in _years(f.value.date)]
    first_child, last_child = min(child_years, default=None), max(child_years, default=None)
    weddings = [w for w in data.weddings if person in w.couple.partners]
    wedding_years = [y for w in weddings for y in _years(w.event.date)]
    born = _years(_date_of(birth))
    places = [f.value.place for f in (*births, birth, death) if isinstance(f, EventFact) and f.value.place]
    place = _place(store, places)
    town = next((p.place for p in places if p.place is not None), None)
    names = surnames_of(data, person)
    partners = {PersonId(p) for w in weddings for p in w.couple.partners} | {
        PersonId(x.parent) for c in children for x in data.parents[c]
    }
    of_couples = [*names, *(n for p in sorted(partners - {person}) for n in surnames_of(data, p))]
    me = person_ref(store, person)
    result: list[Gap] = []

    def add(event: Missing, certainty: Certainty | None, first: int | None, last: int | None) -> None:
        in_archives = _in_archives(event, last)
        step = _step(books, town, event, (first, last), names if event is Missing.BIRTH else of_couples, in_archives)
        result.append(
            Gap(
                person=me,
                generation=depth,
                event=event,
                certainty=certainty,
                first=first,
                last=last,
                place=place,
                in_archives=in_archives,
                step=step.step,
                books=step.books,
            )
        )

    if not _is_documented(death):
        since = max((*child_years, *wedding_years), default=None)
        oldest = min(born) + _LONGEST_LIFE if born else _plus(first_child, _LONGEST_LIFE - _YOUNGEST_PARENT)
        add(Missing.DEATH, death.certainty if death else None, *_span(_date_of(death), since, oldest))
    if not _is_documented(birth) and not _is_documented(baptism):
        start = min((*child_years, *wedding_years), default=None)
        first, last = _plus(last_child or start, -_OLDEST_PARENT), _plus(start, -_YOUNGEST_PARENT)
        add(Missing.BIRTH, birth.certainty if birth else None, *_span(_date_of(birth), first, last))
    parents = {
        frozenset(PersonId(x.parent) for x in data.parents[c]) for c in children if len(data.parents.get(c, ())) == 2
    }
    for couple in sorted(parents, key=sorted):
        partner = next(iter(couple - {person}), None)
        if partner is None:
            continue
        known_wedding = next((w for w in weddings if partner in w.couple.partners), None)
        if known_wedding is not None and known_wedding.event.certainty is Certainty.DOCUMENTED:
            continue
        when = known_wedding.event.date if known_wedding else None
        span = _span(when, _plus(first_child, -_BEFORE_FIRST_CHILD), first_child)
        in_archives = _in_archives(Missing.MARRIAGE, span[1])
        step = _step(books, town, Missing.MARRIAGE, span, [*names, *surnames_of(data, partner)], in_archives)
        result.append(
            Gap(
                person=me,
                partner=person_ref(store, partner),
                generation=depth,
                event=Missing.MARRIAGE,
                certainty=known_wedding.event.certainty if known_wedding else None,
                first=span[0],
                last=span[1],
                place=place,
                in_archives=in_archives,
                step=step.step,
                books=step.books,
            )
        )
    return result


def _step(
    books: KnownBooks,
    town: PlaceId | None,
    event: Missing,
    years: tuple[int | None, int | None],
    surnames: list[str],
    in_archives: bool,
) -> NextStep:
    """An event of unknown years may be anywhere: that alone does not leave it to the registry office."""
    if not in_archives and years[1] is not None:
        return NextStep(step=Step.AT_OFFICE)
    return books.step(town, RECORD_KIND[event], *years, surnames)


def surnames_of(data: IdeaData, person: PersonId) -> list[str]:
    facts = [f for f in data.facts.get(person, ()) if isinstance(f, NameFact)]
    return list(dict.fromkeys(f.value.name.surname for f in facts if f.value.name.surname))


def _in_archives(event: Missing, last: int | None) -> bool:
    return last is not None and last + _CLOSED_YEARS[event] < clock.local(clock.now()).year


def _is_documented(fact: AnyFact | None) -> bool:
    return isinstance(fact, EventFact) and fact.certainty is Certainty.DOCUMENTED


def _date_of(fact: AnyFact | None) -> GenDate | None:
    return fact.value.date if isinstance(fact, EventFact) else None


def _span(when: GenDate | None, first: int | None, last: int | None) -> tuple[int | None, int | None]:
    """The years of a date; an open end („před 1820“) is closed by what the rest of the life allows."""
    bounds = None if when is None else when.bounds()
    if bounds is None:
        return first, last
    return (bounds.earliest.year if bounds.earliest else first, bounds.latest.year if bounds.latest else last)


def _years(when: GenDate | None) -> tuple[int, ...]:
    bounds = None if when is None else when.bounds()
    return () if bounds is None else tuple(d.year for d in (bounds.earliest, bounds.latest) if d is not None)


def _plus(year: int | None, years: int) -> int | None:
    return None if year is None else year + years


def _place(store: Store, places: Iterable[PlaceRef]) -> str | None:
    return next((text for place in places if (text := when_where(store, None, place))), None)


def _name(person: PersonRef) -> str:
    return f"{person.name} ({person.id})"


def _gap_text(gap: Gap) -> str:
    who = _name(gap.person) + (f" a {_name(gap.partner)}" if gap.partner else "")
    ends = [str(year or "?") for year in dict.fromkeys((gap.first, gap.last))]
    years = "" if ends == ["?"] else f" {'–'.join(ends)}"
    known = "" if gap.certainty is None else f", zatím {_CERTAINTY.get(gap.certainty, gap.certainty.value)}"
    place = f", hledat od: {gap.place}" if gap.place else ""
    books = (
        f" ({', '.join(gap.books[:_SHOWN_BOOKS])}{'…' if len(gap.books) > _SHOWN_BOOKS else ''})" if gap.books else ""
    )
    return f"- {EVENT_TEXT[gap.event]}{years}: {who}{known}{place}{books}"


def _unread_text(entry: Unread) -> str:
    return f"- {entry.record} {entry.title or label(entry.kind)}: {entry.picture or entry.url}"


def _more(clipped: Clipped[WeakLink] | Clipped[Gap] | Clipped[Unread]) -> list[str]:
    return [f"… a {clipped.more} dalších (--detail)"] if clipped.more else []
