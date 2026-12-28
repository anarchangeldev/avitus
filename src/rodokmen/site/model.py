"""What the website is built from: `SiteData`, one per edition (navrh-web.md ch. 7).

The overview (`prehled`) must not even hold what it must not show, so privacy is a property of the type: `SiteData`
knows both the edition and the whole content, and its validator refuses a set that says more about a living person
than the edition may (`site.edition_rules`). It sees only structure; names in free text are found by
`rules.living_names` and by the check of the finished release.

`python -m rodokmen.site.model` prints the JSON Schema; `npm run types` in `webapp/` makes the TypeScript types of it.
"""

import json
import sys
from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self, override

from pydantic import Field, model_validator
from pydantic.json_schema import GenerateJsonSchema

from rodokmen.model.base import Frozen
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    IdentificationState,
    LeadKind,
    LeadState,
    MediaKind,
    MediaSide,
    ReasoningKind,
    ReasoningState,
    RecordKind,
    SearchResult,
    Sex,
    SourceKind,
)
from rodokmen.model.ids import (
    ArticleId,
    LeadId,
    MediaId,
    PersonId,
    QuestionId,
    ReasoningId,
    RecordId,
    RelationshipId,
    SearchId,
    SourceId,
    SurnameId,
)
from rodokmen.model.text import Url


class Edition(StrEnum):
    PREHLED = "prehled"
    VSE = "vse"


class TreeRelation(StrEnum):
    """How a person of the tree belongs to its root."""

    ROOT = "root"
    ANCESTOR = "ancestor"
    BLOOD = "blood"
    PARTNER = "partner"
    PARTNER_FAMILY = "partner_family"
    CANDIDATE = "candidate"


class NewsKind(StrEnum):
    PERSON = "person"
    BIRTH = "birth"
    MARRIAGE = "marriage"
    DEATH = "death"
    ARTICLE = "article"
    PICTURE = "picture"
    HOUSE = "house"
    PARENTS = "parents"


ANONYMOUS: Final = "žijící osoba"
SHOWN: Final = 20  # broken rules named in the error
type Html = str  # only from `texts.to_html`: escaped, with the tags p br strong em ul li a


class PersonLink(Frozen):
    id: PersonId | None  # None = no page: the anonymous living person, or a partner known only by name
    name: str
    years: str = ""
    living: bool = False


class SourceLabel(Frozen):
    certainty: Certainty
    label: str
    detail: str | None
    record: RecordId | None
    url: Url | None


class OtherValue(Frozen):
    date: str
    place: str
    text: Html
    sources: tuple[SourceLabel, ...]


class Spot(Frozen):
    """Where on the map a fact of a dead person happened."""

    name: str
    lat: float
    lon: float
    exact: bool  # the very house or grave; else only the middle of the village
    guess: bool  # today's house of the same number, not found on an old map


class FactRow(Frozen):
    kind: FactKind
    label: str
    date: str
    place: str
    text: Html
    sources: tuple[SourceLabel, ...]
    others: tuple[OtherValue, ...]
    spot: Spot | None  # None = nobody knows where it lies, or it would tell something of the living


class Slot(Frozen):
    number: Annotated[int, Field(ge=1)]  # Ahnentafel
    person: PersonLink
    certainty: Certainty
    line: SurnameId | None


class CoupleView(Frozen):
    family: RelationshipId | None
    partner: PersonLink | None
    marriage: str
    children: tuple[PersonLink, ...]


class MediaView(Frozen):
    id: MediaId
    kind: MediaKind
    url: str
    thumb: str | None
    width: int
    height: int
    caption: str
    side: MediaSide | None


class Mention(Frozen):
    record: RecordId
    date: str
    title: str
    role: str
    as_written: str
    certainty: Certainty
    reason: Html  # why we think it is the person; empty unless there is a doubt


class Sponsor(Frozen):
    """A godparent or a witness at the person's own baptism or wedding."""

    name: str  # as the scribe wrote it
    role: str
    about: str  # occupation; empty when the record says none
    again: tuple[RecordId, ...]  # the other records where the surname sponsors somebody


class Company(Frozen):
    record: RecordId
    date: str
    title: str
    sponsors: tuple[Sponsor, ...]


class PersonResearch(Frozen):
    leads: tuple[LeadId, ...]
    searches: tuple[SearchId, ...]
    reasonings: tuple[ReasoningId, ...]


class Milestone(Frozen):
    """An event everybody knows, of the calendar of history."""

    year: int
    text: str
    weight: Annotated[int, Field(ge=1, le=3)]


class TimesRow(Frozen):
    """What went on in the land in the life of a person; not a fact about them."""

    year: int
    years: str
    age: int
    text: str
    url: Url | None  # what it was verified by


class PersonPage(Frozen):
    id: PersonId
    name: str
    surname_unknown: bool  # `name` is a given name only
    sex: Sex
    years: str
    living: bool
    line: SurnameId | None
    certainty: Certainty
    also: tuple[int, ...]  # the other places in the pedigree (pedigree collapse)
    uncertain: Html | None
    facts: tuple[FactRow, ...]
    notes: tuple[Html, ...]
    father: PersonLink | None
    mother: PersonLink | None
    parents_family: RelationshipId | None
    couples: tuple[CoupleView, ...]
    siblings: tuple[PersonLink, ...]
    ancestors: tuple[Slot, ...]
    articles: tuple[ArticleId, ...]
    media: tuple[MediaId, ...]
    mentions: tuple[Mention, ...]
    company: tuple[Company, ...]
    times: tuple[TimesRow, ...]
    research: PersonResearch | None


class FamilyPage(Frozen):
    id: RelationshipId
    partners: tuple[PersonLink, ...]
    marriage: str
    children: tuple[PersonLink, ...]
    records: tuple[RecordId, ...]


class LinePage(Frozen):
    id: SurnameId
    label: str
    color: str
    founder: PersonLink
    text: Html
    spellings: tuple[str, ...]
    members: tuple[Slot, ...]


class TreePerson(Frozen):
    id: str  # `os-…`; `z1`, `z2`… for an anonymous living person
    name: str
    sex: Sex
    years: str
    birth_place: str
    death_place: str
    living: bool
    relation: TreeRelation
    certainty: Certainty


class TreeParent(Frozen):
    parent: str
    child: str
    certainty: Certainty
    preferred: bool


class TreeCouple(Frozen):
    partners: tuple[str, ...]


class Tree(Frozen):
    root: str
    persons: tuple[TreePerson, ...]
    parents: tuple[TreeParent, ...]
    couples: tuple[TreeCouple, ...]


class MapGroup(Frozen):
    line: SurnameId | None  # None = the parents and grandparents of the root
    persons: tuple[PersonLink, ...]


class MapPlace(Frozen):
    name: str
    lat: float
    lon: float
    years: str
    groups: tuple[MapGroup, ...]


class MapPartner(Frozen):
    person: PersonLink
    line: SurnameId | None


class MapEvent(Frozen):
    """Something that happened to an ancestor at a place; what the story of the map is told from."""

    person: PersonLink
    line: SurnameId | None
    partner: MapPartner | None  # at a wedding, when somebody knows who it was
    kind: FactKind | Literal[CoupleEventKind.MARRIAGE]
    year: int | None
    month: Annotated[int, Field(ge=1, le=12)] | None  # only when the date says it for sure
    order: int | None  # to sort by: the year, or a guess from the children where nobody knows it; None = no idea
    place: str
    at: int | None  # index into `SiteData.places`; None = nobody has found where it lies
    certainty: Certainty


class CitedSource(Frozen):
    """What a story stands on; in the overview without a way to our records: a published source by its title, the
    registers by places and years, the rest by a word."""

    label: str
    detail: str | None  # where it is kept and on which picture
    record: RecordId | None
    url: Url | None


class StoryPlace(Frozen):
    """Where a story takes place; whether an ancestor lived there does not matter."""

    name: str
    lat: float
    lon: float


class ArticlePage(Frozen):
    id: ArticleId
    title: str
    html: Html
    teaser: Html | None
    on_home: bool
    persons: tuple[PersonLink, ...]
    sources: tuple[CitedSource, ...]
    places: tuple[StoryPlace, ...]
    copies: bool  # the confidential part has copies of what it cites


class NewsItem(Frozen):
    date: date
    kind: NewsKind
    text: str
    person: PersonLink | None
    article: ArticleId | None


class QuestionView(Frozen):
    id: QuestionId
    text: Html
    wants_document: bool
    persons: tuple[PersonLink, ...]
    lead: LeadId | None


class Stats(Frozen):
    ancestors: int
    documented: int
    generations: int
    records: int


class RecordView(Frozen):
    id: RecordId
    kind: RecordKind
    date: str
    title: str
    source: SourceId
    where: str
    url: Url | None
    summary: Html
    original: str
    czech: str
    persons: tuple[PersonLink, ...]
    media: tuple[MediaId, ...]
    annotates: RecordId | None  # the record in whose margin this note is


class SourceView(Frozen):
    id: SourceId
    kind: SourceKind
    title: str
    years: str
    archive: str
    url: Url | None
    coverage: tuple[str, ...]
    places: tuple[str, ...]  # whose records it holds


class BookView(Frozen):
    source: SourceId
    label: str  # the shelfmark, else the title
    years: YearRange
    index: bool
    duplicate: bool
    url: Url | None
    also: tuple[str, ...]  # the other villages of the book


class BookMapView(Frozen):
    """Which years of one village the known books of one event hold, and which of them somebody has read."""

    place: str
    kind: RecordKind
    books: tuple[BookView, ...]
    no_book: tuple[YearRange, ...]
    duplicate_only: tuple[YearRange, ...]
    read: tuple[YearRange, ...]
    glanced: tuple[YearRange, ...]
    unread: tuple[YearRange, ...]


class GapView(Frozen):
    """An event of an ancestor nobody has read in a source yet."""

    person: PersonLink
    partner: PersonLink | None  # of a wedding
    event: RecordKind
    years: str  # to look through; empty when they would tell something of a living person
    place: str
    certainty: Certainty | None  # of what is known; None = nothing is
    books: tuple[SourceId, ...]  # to open


class GapGroup(Frozen):
    title: str  # what to do about them
    gaps: tuple[GapView, ...]


class WeakLinkView(Frozen):
    child: PersonLink
    parent: PersonLink
    certainty: Certainty
    ancestors: int  # who would go with the link


class ToFind(Frozen):
    groups: tuple[GapGroup, ...]  # from the easiest
    links: tuple[WeakLinkView, ...]
    unread: tuple[RecordId, ...]  # records without a transcript


class LeadView(Frozen):
    id: LeadId
    kind: LeadKind
    state: LeadState
    title: Html
    text: Html
    paths: tuple[Html, ...]
    persons: tuple[PersonLink, ...]
    questions: tuple[QuestionId, ...]


class SearchView(Frozen):
    id: SearchId
    started: date
    result: SearchResult | None  # None = still running
    goal: Html
    finding: Html
    next_step: Html
    sources: tuple[SourceId, ...]
    persons: tuple[PersonLink, ...]


class ReasoningView(Frozen):
    id: ReasoningId
    kind: ReasoningKind
    state: ReasoningState
    text: Html
    persons: tuple[PersonLink, ...]


class ConflictView(Frozen):
    person: PersonLink
    label: str
    values: tuple[str, ...]
    decided: bool


class Considered(Frozen):
    """Somebody the persona may be, or turned out not to be."""

    person: PersonLink
    state: IdentificationState
    certainty: Certainty
    reason: Html
    reasoning: ReasoningId | None


class MentionView(Frozen):
    record: RecordId
    name: str
    role: str
    date: str
    place: str
    surname: SurnameId | None  # of the register, to group by; it has a page only when it is one of `SiteData.lines`
    surname_name: str  # as the register calls it; empty without `surname`
    person: PersonLink | None
    sponsor: bool  # a godparent or a witness
    about: str  # occupation, home and age, as the record says
    note: Html
    certainty: Certainty | None  # that it is `person`
    reason: Html  # why
    reasoning: ReasoningId | None
    considered: tuple[Considered, ...]


class Research(Frozen):
    records: tuple[RecordView, ...]
    sources: tuple[SourceView, ...]
    leads: tuple[LeadView, ...]
    searches: tuple[SearchView, ...]
    reasonings: tuple[ReasoningView, ...]
    conflicts: tuple[ConflictView, ...]
    mentions: tuple[MentionView, ...]
    books: tuple[BookMapView, ...]
    to_find: ToFind


class SiteInfo(Frozen):
    title: str
    description: str
    contact: str | None
    intro_title: str
    intro: Html
    intro_image: MediaId | None
    footer: Html


class SiteProblem(Frozen):
    """A finding that stops the release."""

    rule: str
    entity: str
    field: str
    message: str
    hint: str


class SiteData(Frozen):
    format: Literal[1]
    edition: Edition
    release: str
    built: date
    site: SiteInfo
    persons: tuple[PersonPage, ...]
    families: tuple[FamilyPage, ...]
    lines: tuple[LinePage, ...]
    ancestors: tuple[Slot, ...]
    tree: Tree
    places: tuple[MapPlace, ...]
    events: tuple[MapEvent, ...]
    articles: tuple[ArticlePage, ...]
    news: tuple[NewsItem, ...]
    stats: Stats
    history: tuple[Milestone, ...]
    media: tuple[MediaView, ...] = ()
    questions: tuple[QuestionView, ...] = ()
    research: Research | None = None

    @model_validator(mode="after")
    def _keeps_the_edition(self) -> Self:
        from rodokmen.site.edition_rules import broken_rules  # it needs the types above at run time

        if problems := broken_rules(self):
            more = f" (a dalších {len(problems) - SHOWN})" if len(problems) > SHOWN else ""
            raise ValueError(f"vydání {self.edition.value}: " + "; ".join(problems[:SHOWN]) + more)
        return self


# ---------------------------------------------------------------- JSON Schema for the TypeScript types


class _Schema(GenerateJsonSchema):
    """Without a title at every field: `json2ts` would make a type of each."""

    @override
    def field_title_should_be_set(self, schema: Any) -> bool:
        return False

    @override
    def field_is_required(self, field: Any, total: bool) -> bool:
        return True  # the file has every field, also one that holds its default


def json_schema() -> dict[str, Any]:
    """Of the file as `model_dump_json` writes it."""
    return SiteData.model_json_schema(mode="serialization", schema_generator=_Schema)


if __name__ == "__main__":
    json.dump(json_schema(), sys.stdout, ensure_ascii=False, indent=1)
