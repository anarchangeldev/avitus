"""What only the full edition has: the records, sources, leads, searches… and the open questions for the family.

Of a record a living person is in only the picture stays. Never shown: a private lead, whom a question is for, and where
the outputs of a search are on the disk.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime

from rodokmen.labels import czech, label
from rodokmen.model.conclusions import Identification
from rodokmen.model.enums import Certainty, DetailKind, PathState, QuestionState, Sex
from rodokmen.model.family import FamilyQuestion
from rodokmen.model.ids import AnyId, LeadId, PersonId, QuestionId, SourceId, id_sort_key
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Coverage, Lead, Search
from rodokmen.model.sources import Persona, Record, Repository, Source
from rodokmen.model.text import Timestamp
from rodokmen.model.values import AgeDetail, PlaceDetail, TextDetail
from rodokmen.queries.facts import conflicts
from rodokmen.site.books import book_maps
from rodokmen.site.context import SiteContext, period_text
from rodokmen.site.fact_rows import values_of, where
from rodokmen.site.gaps import to_find
from rodokmen.site.model import (
    ConflictView,
    Considered,
    Html,
    LeadView,
    MentionView,
    PersonLink,
    QuestionView,
    ReasoningView,
    RecordView,
    Research,
    SearchView,
    SourceView,
)
from rodokmen.site.people import candidate_parents
from rodokmen.site.records import SPONSORS, as_written, record_date, record_title
from rodokmen.site.texts import check, place, plain, to_html, to_inline


def research(ctx: SiteContext) -> Research | None:
    """None in the overview."""
    if not ctx.full:
        return None
    records = sorted(ctx.records.values(), key=ctx.record_order)
    coverage = _coverage(ctx)
    asked = _asked(ctx)
    return Research(
        records=tuple(_record(ctx, r) for r in records),
        sources=tuple(_source(ctx, s, coverage[s.id]) for s in ctx.all(EntityKind.SOURCE, Source)),
        leads=tuple(_lead(ctx, x, asked[x.id]) for x in ctx.leads.values()),
        searches=tuple(_search(ctx, x) for x in ctx.searches),
        reasonings=tuple(
            ReasoningView(
                id=x.id,
                kind=x.kind,
                state=x.state,
                text=to_html(ctx, x.text, entity=x.id, field="text", about=_only_persons(x.about)),
                persons=_persons(ctx, x.about),
            )
            for x in ctx.reasonings
        ),
        conflicts=_conflicts(ctx),
        mentions=_mentions(ctx),
        books=book_maps(ctx),
        to_find=to_find(ctx),
    )


def questions(ctx: SiteContext) -> tuple[QuestionView, ...]:
    """The open ones; none in the overview."""
    if not ctx.full:
        return ()
    return tuple(
        QuestionView(
            id=q.id,
            text=to_inline(ctx, q.text, entity=q.id, field="text", about=q.persons),
            wants_document=q.wants_document,
            persons=ctx.links(q.persons),
            lead=q.lead if q.lead in ctx.leads else None,
        )
        for q in open_questions(ctx)
    )


def open_questions(ctx: SiteContext) -> list[FamilyQuestion]:
    return [q for q in ctx.all(EntityKind.FAMILY_QUESTION, FamilyQuestion) if q.state is QuestionState.OPEN]


def _asked(ctx: SiteContext) -> dict[LeadId, list[QuestionId]]:
    found: dict[LeadId, list[QuestionId]] = defaultdict(list)
    for q in open_questions(ctx):
        if q.lead is not None:
            found[q.lead].append(q.id)
    return found


def _persons(ctx: SiteContext, about: Iterable[AnyId]) -> tuple[PersonLink, ...]:
    return ctx.links(_only_persons(about))


def _only_persons(about: Iterable[AnyId]) -> tuple[PersonId, ...]:
    return tuple(id for id in about if isinstance(id, PersonId))


# ---------------------------------------------------------------- records and sources


def _record(ctx: SiteContext, r: Record) -> RecordView:
    private = ctx.is_private_record(r.id)
    original, czech_text, summary = "", "", ""
    if not private:
        if r.transcript is not None:
            original = plain(ctx, r.transcript.original, entity=r.id, field="transcript.original", recorded=r.date)
            czech_text = plain(ctx, r.transcript.czech, entity=r.id, field="transcript.czech")
        # ours, not of the time of the record: whoever wrote it may name anybody, however old the record is
        summary = to_html(ctx, r.summary, entity=r.id, field="summary")
    return RecordView(
        id=r.id,
        kind=r.kind,
        date=record_date(ctx, r),
        title=record_title(ctx, r),
        source=r.source,
        where=where(ctx, r),
        url=r.url,
        summary=summary,
        original=original,
        czech=czech_text,
        persons=ctx.links(ctx.record_persons.get(r.id, ())),
        media=ctx.media(r.media),
        annotates=r.annotates if r.annotates is not None and ctx.has_record_page(r.annotates) else None,
    )


def _source(ctx: SiteContext, s: Source, coverage: list[Coverage]) -> SourceView:
    archive = ""
    if s.repository is not None:
        repository = ctx.store.get_as(Repository, s.repository)
        archive = plain(ctx, repository.name, entity=repository.id, field="name")
    signature = (
        ("fond ", s.fond, "fond"),
        ("inv. č. ", s.inventory_number, "inventory_number"),
        ("", s.shelfmark, "shelfmark"),
    )
    where_kept = [f"{word}{plain(ctx, text, entity=s.id, field=field)}" for word, text, field in signature if text]
    parts = sorted(
        {(_years(c, s), label(c.thoroughness)) for c in coverage}, key=lambda part: (not part[0], part)
    )  # without years last
    return SourceView(
        id=s.id,
        kind=s.kind,
        title=plain(ctx, s.title, entity=s.id, field="title"),
        years=period_text(s.covers),
        archive=", ".join(x for x in (archive, *where_kept) if x),
        url=s.url,
        coverage=tuple(" ".join(x for x in part if x) for part in parts),
        places=tuple(plain(ctx, ctx.place(p).current_name, entity=p, field="names") for p in s.places),
    )


def _years(c: Coverage, s: Source) -> str:
    """Of the search; without them it went through the whole source."""
    if c.years is None:
        return period_text(s.covers)
    return str(c.years.start) if c.years.start == c.years.end else f"{c.years.start}–{c.years.end}"


def _coverage(ctx: SiteContext) -> dict[SourceId, list[Coverage]]:
    found: dict[SourceId, list[Coverage]] = defaultdict(list)
    for search in ctx.searches:
        for c in search.coverage:
            found[c.source].append(c)
    return found


# ---------------------------------------------------------------- leads and searches


def _lead(ctx: SiteContext, x: Lead, asked: list[QuestionId]) -> LeadView:
    items = "\n".join(f"- {item.text}{f' – {item.note}' if item.note else ''}" for item in x.items)
    parts = (("description", x.description), ("justification", x.justification), ("items", items))
    about = _only_persons(x.about)
    return LeadView(
        id=x.id,
        kind=x.kind,
        state=x.state,
        title=to_inline(ctx, x.title, entity=x.id, field="title", about=about),
        text="".join(to_html(ctx, text, entity=x.id, field=field, about=about) for field, text in parts),
        paths=tuple(
            to_inline(ctx, p.text, entity=x.id, field="paths.text", about=about)
            for p in x.paths
            if p.state is PathState.OPEN
        ),
        persons=_persons(ctx, x.about),
        questions=tuple(asked),
    )


def _search(ctx: SiteContext, x: Search) -> SearchView:
    def html(field: str, text: str | None) -> Html:
        return to_html(ctx, text, entity=x.id, field=field, about=x.persons)

    return SearchView(
        id=x.id,
        started=_day(x.started),
        result=x.result,
        goal=to_inline(ctx, x.goal, entity=x.id, field="goal", about=x.persons),
        finding=html("finding", x.finding),
        next_step=html("next_step", x.next_step),
        sources=x.sources,
        persons=_persons(ctx, x.persons),
    )


def _day(at: Timestamp) -> date:
    return at.date() if isinstance(at, datetime) else at


# ---------------------------------------------------------------- conflicts and mentions


def _conflicts(ctx: SiteContext) -> tuple[ConflictView, ...]:
    """Different values of one fact, and more candidates for one parent."""
    found: list[ConflictView] = []
    for id in ctx.shown:
        if ctx.is_living(id):
            continue
        allowed = {f.id: f for f in ctx.facts(id)}
        for conflict in conflicts(ctx.store, id):
            facts = [allowed[f] for f in conflict.facts if f in allowed]
            values = values_of(ctx, facts)
            if len(values) < 2:
                continue
            found.append(
                ConflictView(
                    person=ctx.link(id),
                    label=czech(conflict.kind).capitalize(),
                    values=tuple(v.words for v in values),
                    decided=any(f.preferred for f in facts),
                )
            )
        for sex, word in ((Sex.M, "Otec"), (Sex.F, "Matka")):
            links = [x for x in candidate_parents(ctx, id) if ctx.persons[x.parent].sex is sex]
            if len(links) > 1:
                links.sort(key=lambda x: (not x.preferred, id_sort_key(x.parent)))
                sure = links[0].preferred and links[0].certainty is not Certainty.DISPUTED
                names = tuple(ctx.name(x.parent) for x in links)
                found.append(ConflictView(person=ctx.link(id), label=word, values=names, decided=sure))
    return tuple(found)


def _mentions(ctx: SiteContext) -> tuple[MentionView, ...]:
    """Everybody the records name, except the living."""
    return tuple(
        _mention(ctx, persona, ctx.records[persona.record])
        for persona in ctx.personas
        if persona.record in ctx.records and not ctx.may_be_living(persona.id)
    )


def _mention(ctx: SiteContext, persona: Persona, record: Record) -> MentionView:
    private = ctx.is_private_record(record.id)
    identification, surname = ctx.identified(persona.id), persona.names[0].surname_id
    name, when = as_written(ctx, persona, record), record_date(ctx, record)
    if identification is None and when:
        # nobody said who it is: the name and the date stand side by side, so they are read together
        check(ctx, f"{name}, {when}", entity=persona.id, field="names", recorded=record.date)
    return MentionView(
        record=record.id,
        name=name,
        role=label(persona.role),
        date=when,
        place="" if private else place(ctx, record.place, entity=record.id),
        surname=surname,
        surname_name=ctx.surnames[surname].name if surname is not None else "",
        person=ctx.link(identification.person) if identification is not None else None,
        sponsor=persona.role in SPONSORS,
        about="" if private else _about(ctx, persona),
        note="" if private else to_inline(ctx, persona.note, entity=persona.id, field="note"),
        certainty=identification.certainty if identification is not None else None,
        reason="" if private or identification is None else _reason(ctx, identification),
        reasoning=identification.reasoning if identification is not None and not private else None,
        considered=() if private else tuple(_considered(ctx, i) for i in ctx.considered(persona.id)),
    )


def _about(ctx: SiteContext, persona: Persona) -> str:
    """„sedlák, Lhotka č. 5, 40 let“"""
    identification = ctx.identified(persona.id)
    ageless = identification is not None and identification.person in ctx.restricted.ageless
    said: list[str] = []
    for d in persona.details:
        match d:
            case TextDetail(kind=DetailKind.OCCUPATION | DetailKind.SOCIAL_STATUS, value=text):
                said.append(text)
            case PlaceDetail(kind=DetailKind.RESIDENCE, value=home):
                said.append(ctx.place_text(home))
            case AgeDetail(value=age) if not ageless:
                said.append(f"věk {age.original}")
            case _:
                pass
    return plain(ctx, ", ".join(dict.fromkeys(x for x in said if x)), entity=persona.id, field="details")


def _reason(ctx: SiteContext, i: Identification) -> Html:
    return to_inline(ctx, i.reason, entity=i.id, field="reason")


def _considered(ctx: SiteContext, i: Identification) -> Considered:
    return Considered(
        person=ctx.link(i.person), state=i.state, certainty=i.certainty, reason=_reason(ctx, i), reasoning=i.reasoning
    )
