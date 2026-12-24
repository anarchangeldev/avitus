"""What the pages of the sample share (links, texts, records) and the part that only the full edition has."""

import re
from collections.abc import Iterable
from datetime import date
from html import escape

from rodokmen.labels import czech
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Identification
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import (
    Certainty,
    IdentificationState,
    PersonaRole,
    QuestionState,
    RecordKind,
)
from rodokmen.model.family import FamilyQuestion
from rodokmen.model.ids import EntityId, PersonId, RecordId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Lead, Reasoning, Search
from rodokmen.model.sources import Persona, Record, Source
from rodokmen.model.text import replace_marks
from rodokmen.site.media import picture_stem
from rodokmen.site.model import (
    ANONYMOUS,
    BookMapView,
    BookView,
    Company,
    ConflictView,
    Considered,
    Edition,
    GapGroup,
    GapView,
    Html,
    LeadView,
    MediaView,
    Mention,
    MentionView,
    PersonLink,
    PersonResearch,
    QuestionView,
    ReasoningView,
    RecordView,
    Research,
    SearchView,
    SourceView,
    Sponsor,
    ToFind,
    WeakLinkView,
)
from tests.site.entities import sample_entities
from tests.site.family import (
    PEOPLE,
    PLACES,
    SURNAMES,
    pid,
)

ROLES = {
    PersonaRole.CHILD: "dítě",
    PersonaRole.GROOM: "ženich",
    PersonaRole.BRIDE: "nevěsta",
    PersonaRole.WITNESS: "svědek",
    PersonaRole.SOLDIER: "voják",
    PersonaRole.DEPICTED: "na snímku",
    PersonaRole.PRINCIPAL: "hlavní osoba",
}


class ResearchSample:
    def __init__(self, edition: Edition) -> None:
        self.full = edition is Edition.VSE
        self.edition = edition
        self.entities = sample_entities()
        self.shown = [n for n, who in PEOPLE.items() if self.full or not who.private]
        self.records = {r.id: r for r in self.all(Record)}
        accepted = [i for i in self.all(Identification) if i.state is IdentificationState.ACCEPTED]
        self.person_of = {i.persona: i.person.number for i in accepted}
        self.personas = self.all(Persona)

    def all[E: Entity](self, cls: type[E]) -> list[E]:
        return [e for e in self.entities if isinstance(e, cls)]

    # ------------------------------------------------------------ links and texts

    def link(self, n: int) -> PersonLink:
        who = PEOPLE[n]
        if who.private and not self.full:
            return PersonLink(id=None, name=ANONYMOUS, living=True)
        return PersonLink(id=pid(n), name=who.name, years="" if who.private else who.years, living=who.private)

    def links(self, persons: Iterable[int]) -> tuple[PersonLink, ...]:
        """In the overview the living are one link."""
        out = [self.link(n) for n in persons]
        return tuple(x for i, x in enumerate(out) if x.id is not None or x not in out[:i])

    def html(self, text: str) -> Html:
        """The marks and as much of the formatting as the sample uses."""

        def mark(id: EntityId, own: str | None, form: str | None) -> str:
            who = PEOPLE[id.number]
            if form is not None:
                return "" if who.private else who.died
            if who.private and not self.full:
                return ANONYMOUS
            return f'<a href="/osoba/{id}/">{who.name if who.private else own or who.name}</a>'

        out = replace_marks(escape(text, quote=False), mark)
        out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
        out = re.sub(r"\*(.+?)\*", r"<em>\1</em>", out)
        return re.sub(r"\[(.+?)\]\((https://[^)]+)\)", r'<a href="\2">\1</a>', out)

    def blocks(self, text: str) -> Html:
        out: list[str] = []
        for block in text.split("\n\n"):
            items = [self.html(line[2:]) for line in block.split("\n") if line.startswith("- ")]
            out.append("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else self.paragraph(block))
        return "".join(out)

    def paragraph(self, text: str | None) -> Html:
        return f"<p>{self.html(text)}</p>" if text else ""

    # ------------------------------------------------------------ only in the full edition

    def company(self, n: int) -> tuple[Company, ...]:
        """The one wedding with a witness."""
        if n not in (8, 9):
            return ()
        witness = Sponsor(name="Šimon Mlynář", role="svědek", about="", again=())
        record = RecordId("ci-000101")
        return (Company(record=record, date="11. 2. 1919", title="Sňatek v Testově", sponsors=(witness,)),)

    def media(self) -> Iterable[MediaView]:
        for m in self.all(MediaFile):
            if m.publish:
                pdf = m.mime == "application/pdf"
                name = m.sha256 if pdf else picture_stem(m)
                yield MediaView(
                    id=m.id,
                    kind=m.kind,
                    url=f"/media/{name}.{'pdf' if pdf else 'webp'}",
                    thumb=None if pdf else f"/media/{name}-900.webp",
                    width=0 if pdf else 300,
                    height=0 if pdf else 200,
                    caption=m.caption or "",
                    side=m.side,
                )

    def open_questions(self) -> list[FamilyQuestion]:
        return [q for q in self.all(FamilyQuestion) if q.state is QuestionState.OPEN]

    def question(self, q: FamilyQuestion) -> QuestionView:
        persons = self.links(p.number for p in q.persons)
        return QuestionView(
            id=q.id, text=self.html(q.text), wants_document=q.wants_document, persons=persons, lead=q.lead
        )

    def with_page(self) -> list[Record]:
        tree = (RecordKind.FAMILY_TREE_PERSON, RecordKind.FAMILY_TREE_FAMILY)
        secret = RecordId("ci-000107")  # what a restricted fact stands on
        return [r for r in self.records.values() if r.kind not in tree and r.id != secret]

    def persons_in(self, id: RecordId) -> list[int]:
        return [self.person_of[p.id] for p in self.personas if p.record == id and p.id in self.person_of]

    def day(self, r: Record) -> str:
        living = any(PEOPLE[n].private for n in self.persons_in(r.id))
        return r.date.original if r.date is not None and not living else ""

    def title(self, r: Record) -> str:
        """A record of a birth without a title is named by the child, unless it lives."""
        kind = czech(r.kind).capitalize()
        child = next((p for p in self.personas if p.record == r.id and p.role is PersonaRole.CHILD), None)
        if r.title or child is None or any(PEOPLE[n].private for n in self.persons_in(r.id)):
            return r.title or kind
        return f"{kind} – {child.names[0].original}"

    def mentions(self, n: int) -> tuple[Mention, ...]:
        with_page = {r.id for r in self.with_page()}
        return tuple(
            Mention(
                record=p.record,
                date=self.day(self.records[p.record]),
                title=self.title(self.records[p.record]),
                role=ROLES[p.role],
                as_written=p.names[0].original,
                certainty=Certainty.PROBABLE,
                reason="shoda jména a místa",
            )
            for p in self.personas
            if self.person_of.get(p.id) == n and p.record in with_page
        )

    def person_research(self, about: PersonId) -> PersonResearch | None:
        leads = tuple(x.id for x in self.all(Lead) if x.public and about in x.about)
        searches = tuple(x.id for x in self.all(Search) if about in x.persons)
        reasonings = tuple(x.id for x in self.all(Reasoning) if about in x.about)
        if not (leads or searches or reasonings):
            return None
        return PersonResearch(leads=leads, searches=searches, reasonings=reasonings)

    def about(self, ids: Iterable[EntityId]) -> tuple[PersonLink, ...]:
        return self.links(id.number for id in ids if isinstance(id, PersonId))

    def research(self) -> Research:
        return Research(
            records=tuple(self.record(r) for r in self.with_page()),
            sources=tuple(self.source_view(s) for s in self.all(Source)),
            leads=tuple(self.lead(x) for x in self.all(Lead) if x.public),
            searches=tuple(self.search(x) for x in self.all(Search)),
            reasonings=tuple(
                ReasoningView(
                    id=x.id, kind=x.kind, state=x.state, text=self.paragraph(x.text), persons=self.about(x.about)
                )
                for x in self.all(Reasoning)
            ),
            conflicts=(
                ConflictView(person=self.link(8), label="Narození", values=("4. 10. 1885", "1884"), decided=True),
                ConflictView(person=self.link(12), label="Otec", values=("Tomáš Hájek", "Jakub Hájek"), decided=False),
            ),
            mentions=tuple(self.mention(p) for p in self.personas if self.is_listed(p)),
            books=(self.books(),),
            to_find=self.to_find(),
        )

    def to_find(self) -> ToFind:
        """Only some of it: `test_site_gaps` says what the website finds."""
        gap = GapView(
            person=self.link(16), partner=None, event=RecordKind.DEATH, years="1850–1914", place="Testov",
            certainty=None, books=(SourceId("zd-0001"),),
        )  # fmt: skip
        link = WeakLinkView(child=self.link(12), parent=self.link(17), certainty=Certainty.DISPUTED, ancestors=1)
        return ToFind(
            groups=(GapGroup(title="Kniha je v databázi", gaps=(gap,)),), links=(link,), unread=(RecordId("ci-000008"),)
        )

    def books(self) -> BookMapView:
        """Of the one book that says what it contains."""
        years = YearRange(start=1850, end=1914)
        source = SourceId("zd-0001")
        book = BookView(
            source=source, label="sign. 1", years=years, index=False, duplicate=False,
            url="https://archiv.example.org/kniha/1", also=("Lhotka",),
        )  # fmt: skip
        return BookMapView(
            place="Testov", kind=RecordKind.BIRTH, books=(book,), no_book=(), duplicate_only=(), read=(years,),
            glanced=(), unread=(),
        )  # fmt: skip

    def record(self, r: Record) -> RecordView:
        persons = self.persons_in(r.id)
        text = not any(PEOPLE[n].private for n in persons)
        folio = f"fol. {r.locator.folio}" if r.locator.folio else ""
        return RecordView(
            id=r.id,
            annotates=r.annotates,
            kind=r.kind,
            date=self.day(r),
            title=self.title(r),
            source=r.source,
            where=folio,
            url=r.url,
            summary=self.paragraph(r.summary) if text else "",
            original=(r.transcript.original or "") if text and r.transcript else "",
            czech=(r.transcript.czech or "") if text and r.transcript else "",
            persons=self.links(persons),
            media=r.media,
        )

    def source_view(self, s: Source) -> SourceView:
        archive = f"Archiv Smyšlenec, {s.shelfmark}" if s.repository is not None else ""
        years = ""
        if s.covers is not None and s.covers.start is not None and s.covers.end is not None:
            years = f"{s.covers.start.original}–{s.covers.end.original}"
        coverage = ("1850–1914 s doklady",) if s.id.number == 1 else ()
        return SourceView(
            id=s.id,
            kind=s.kind,
            title=s.title,
            years=years,
            archive=archive,
            url=s.url,
            coverage=coverage,
            places=tuple(PLACES[p.number].name for p in s.places),
        )

    def lead(self, x: Lead) -> LeadView:
        return LeadView(
            id=x.id,
            kind=x.kind,
            state=x.state,
            title=self.html(x.title),
            text=self.paragraph(x.description),
            paths=tuple(self.html(p.text) for p in x.paths),
            persons=self.about(x.about),
            questions=tuple(q.id for q in self.open_questions() if q.lead == x.id),
        )

    def search(self, x: Search) -> SearchView:
        return SearchView(
            id=x.id,
            started=date(x.started.year, x.started.month, x.started.day),
            result=x.result,
            goal=self.html(x.goal),
            finding=self.paragraph(x.finding),
            next_step=self.paragraph(x.next_step),
            sources=x.sources,
            persons=self.about(x.persons),
        )

    def is_listed(self, p: Persona) -> bool:
        n = self.person_of.get(p.id)
        return p.record in {r.id for r in self.with_page()} and (n is None or not PEOPLE[n].private)

    def mention(self, p: Persona) -> MentionView:
        r = self.records[p.record]
        n = self.person_of.get(p.id)
        place = PLACES[r.place.place.number].name if r.place is not None and r.place.place is not None else ""
        return MentionView(
            record=p.record,
            name=p.names[0].original,
            role=ROLES[p.role],
            date=self.day(r),
            place=place,
            surname=p.names[0].surname_id,
            surname_name=SURNAMES[p.names[0].surname_id.number].masculine if p.names[0].surname_id else "",
            person=self.link(n) if n is not None else None,
            sponsor=p.role is PersonaRole.WITNESS,
            about="",
            note="",
            certainty=Certainty.PROBABLE if n is not None else None,
            reason="shoda jména a místa" if n is not None and self.is_told(r) else "",
            reasoning=None,
            considered=tuple(
                self.considered(i) for i in self.all(Identification) if i.persona == p.id and self.open(i)
            ),
        )

    def is_told(self, r: Record) -> bool:
        return not any(PEOPLE[n].private for n in self.persons_in(r.id))

    def open(self, i: Identification) -> bool:
        return i.state is not IdentificationState.ACCEPTED

    def considered(self, i: Identification) -> Considered:
        return Considered(
            person=self.link(i.person.number), state=i.state, certainty=i.certainty, reason="shoda jména a místa",
            reasoning=None,
        )  # fmt: skip
