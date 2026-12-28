"""What an edition may say, checked over the finished `SiteData` (its validator calls `broken_rules`).

The rules are about places in the data, not about words: a living person may stand in a link anywhere, but without
years, and in the overview without a name and an ID as well.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from typing import cast

from pydantic import BaseModel

from rodokmen.model.enums import Sex
from rodokmen.model.ids import (
    ID_CLASSES,
    ArticleId,
    EntityId,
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
from rodokmen.site.model import (
    ANONYMOUS,
    CitedSource,
    ConflictView,
    Edition,
    MapEvent,
    MapGroup,
    Mention,
    MentionView,
    NewsKind,
    PersonLink,
    PersonPage,
    SiteData,
    SourceLabel,
    TreeRelation,
)

_OVERVIEW_IDS = (PersonId, RelationshipId, SurnameId, ArticleId)  # anything else is a picture, a source or research
_FULL_ONLY = frozenset(ID_CLASSES) - {cls.prefix for cls in _OVERVIEW_IDS}
_ID_IN_TEXT = re.compile(r"\b(?P<prefix>[a-z]{2})-[0-9]{4,}\b")
_ANONYMOUS_ID = re.compile(r"z[1-9][0-9]*")
_ROOT_LINE = (TreeRelation.ROOT, TreeRelation.ANCESTOR)

type _Found = Iterator[tuple[str, str]]  # (where, what is wrong)


def _walk(value: object, path: str = "") -> Iterator[tuple[str, object]]:
    """Every model and every value inside `value` with its path; an item of a tuple goes by its ID, else by its
    index."""
    if isinstance(value, tuple):
        for i, item in enumerate(cast(tuple[object, ...], value)):
            yield from _walk(item, f"{path}[{getattr(item, 'id', None) or i}]")
        return
    yield path, value
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from _walk(getattr(value, name), f"{path}.{name}" if path else name)


class _Content:
    """The data with every value in them listed once: most rules look for a type wherever it may stand."""

    def __init__(self, data: SiteData) -> None:
        self.data = data
        self.overview = data.edition is Edition.PREHLED
        self.nodes = tuple(_walk(data))
        self.pages = {p.id: p for p in data.persons}

    def each[M: BaseModel](self, cls: type[M]) -> Iterator[tuple[str, M]]:
        return ((path, value) for path, value in self.nodes if isinstance(value, cls))


def broken_rules(data: SiteData) -> list[str]:
    """What the data say that their edition must not, „where: what“ each; empty = nothing."""
    content = _Content(data)
    return [f"{path}: {what}" for rule in _RULES for path, what in rule(content)]


def _filled(m: BaseModel, *fields: str) -> list[str]:
    return [name for name in fields if getattr(m, name) not in ("", (), None)]


def _living_links(content: _Content) -> _Found:
    """A living person in a list, a couple, the fan chart…, wherever a link may stand."""
    for path, link in content.each(PersonLink):
        page = content.pages.get(link.id) if link.id is not None else None
        if page is not None and page.living != link.living:
            yield path, f"odkaz a karta {link.id} se neshodnou, jestli osoba žije"
        if not link.living:
            if link.name == ANONYMOUS:
                yield path, f"„{ANONYMOUS}“ bez living"
            continue
        if link.years:
            yield path, "žijící má roky"
        if content.overview and (link.id is not None or link.name != ANONYMOUS):
            yield path, f"žijící smí být jen „{ANONYMOUS}“ bez ID"


def _living_pages(content: _Content) -> _Found:
    for p in content.data.persons:
        if not p.living:
            continue
        if content.overview:
            yield f"persons[{p.id}]", "žijící nesmí mít kartu"
        elif details := _filled(p, "years", "uncertain", "facts", "notes", "mentions", "times", "research"):
            yield f"persons[{p.id}]", f"u žijícího smí být jen jméno a příbuzenství, ne {', '.join(details)}"


def _living_marriages(content: _Content) -> _Found:
    """The wedding is a detail of both partners."""
    for p in content.data.persons:
        for i, c in enumerate(p.couples):
            if c.marriage and (p.living or (c.partner is not None and c.partner.living)):
                yield f"persons[{p.id}].couples[{i}]", "sňatek žijícího"
    for f in content.data.families:
        if f.marriage and any(x.living for x in f.partners):
            yield f"families[{f.id}]", "sňatek žijícího"


def _living_elsewhere(content: _Content) -> _Found:
    """Places where being named is a detail in itself: the map, a dated event, a conflict of values, a mention."""
    for path, group in content.each(MapGroup):
        if any(p.living for p in group.persons):
            yield path, "žijící na mapě"
    for path, event in content.each(MapEvent):
        if event.person.living or (event.partner is not None and event.partner.person.living):
            yield path, "žijící na mapě"
    for i, n in enumerate(content.data.news):
        if content.overview and n.kind in (NewsKind.PICTURE, NewsKind.HOUSE):
            yield f"news[{i}]", "fotky a domy v novinkách"
        event = n.kind not in (NewsKind.PERSON, NewsKind.ARTICLE)
        if n.person is not None and n.person.living and (event or content.overview):
            yield f"news[{i}]", "žijící v novinkách"
    for i, article in enumerate(content.data.articles):
        if content.overview and article.copies:
            yield f"articles[{i}]", "důvěrné kopie u příběhu"
    for path, conflict in content.each(ConflictView):
        if conflict.person.living:
            yield path, "neshodné údaje žijícího"
    for path, mention in content.each(MentionView):
        if mention.person is not None and mention.person.living:
            yield path, "zmínka o žijícím"
        if any(x.person.living for x in mention.considered):
            yield path, "zmínka, která by mohla být o žijícím"


def _living_records(content: _Content) -> _Found:
    """Of a record a living person is in, only the picture stays. Its date may be their birthday, so it is not in the
    mentions of the others in the record either."""
    records = content.data.research.records if content.data.research is not None else ()
    private = {r.id for r in records if any(p.living for p in r.persons)}
    for r in records:
        if r.id in private and (texts := _filled(r, "date", "summary", "original", "czech")):
            yield f"research.records[{r.id}]", f"zápis se žijícím nesmí mít {', '.join(texts)}"
    for cls in (Mention, MentionView):
        for path, mention in content.each(cls):
            if mention.record in private and mention.date:
                yield path, f"datum zápisu {mention.record}, ve kterém je žijící"
    for path, mention in content.each(MentionView):
        if mention.record in private and (said := _filled(mention, "about", "note", "reason", "considered")):
            yield path, f"{', '.join(said)} ze zápisu {mention.record}, ve kterém je žijící"


def _living_in_tree(content: _Content) -> _Found:
    pages = {str(p.id): p for p in content.data.persons}
    for p in content.data.tree.persons:
        path = f"tree.persons[{p.id}]"
        page = pages.get(p.id)
        if page is None and not (content.overview and p.living):
            yield path, "osoba ve stromu nemá kartu"
        if page is not None and page.living != p.living:
            yield path, "strom a karta se neshodnou, jestli osoba žije"
        if not p.living:
            continue
        if details := _filled(p, "years", "birth_place", "death_place"):
            yield path, f"žijící má {', '.join(details)}"
        if content.overview and not (_ANONYMOUS_ID.fullmatch(p.id) and p.name == ANONYMOUS and p.sex is Sex.U):
            yield path, f"žijící smí být jen „{ANONYMOUS}“ s ID z1, z2… a bez pohlaví"


def _overview_ties(content: _Content) -> _Found:
    """The shape of a living family says who they are: ties between the living stay only on the line of the root, the
    living children of one couple are one box, and a family of only living partners has no page."""
    if not content.overview:
        return
    living = {p.id: p.relation for p in content.data.tree.persons if p.living}
    off_line = {id for id, relation in living.items() if relation not in _ROOT_LINE}
    ties = [(f"tree.parents[{i}]", (t.parent, t.child)) for i, t in enumerate(content.data.tree.parents)]
    ties += [(f"tree.couples[{i}]", c.partners) for i, c in enumerate(content.data.tree.couples)]
    for path, ends in ties:
        if len(ends) > 1 and all(e in living for e in ends) and any(e in off_line for e in ends):
            yield path, "vazba mezi žijícími mimo linii hlavní osoby"
    parents: dict[str, set[str]] = {}
    for tie in content.data.tree.parents:
        if tie.child in off_line:
            parents.setdefault(tie.child, set()).add(tie.parent)
    for couple, count in Counter(frozenset(p) for p in parents.values()).items():
        if count > 1:
            yield "tree", f"víc žijících dětí jednoho páru ({', '.join(sorted(couple))})"

    lists = [(f"persons[{p.id}].siblings", p.siblings) for p in content.data.persons]
    lists += [
        (f"persons[{p.id}].couples[{i}]", c.children) for p in content.data.persons for i, c in enumerate(p.couples)
    ]
    lists += [(f"families[{f.id}]", f.children) for f in content.data.families]
    for path, persons in lists:
        if sum(p.living for p in persons) > 1:
            yield path, "víc žijících dětí jednoho páru"
    for f in content.data.families:
        if all(p.living for p in f.partners):
            yield f"families[{f.id}]", "rodina bez zemřelého partnera nesmí mít stránku"


def _overview_content(content: _Content) -> _Found:
    """Nothing of the pictures, the records and the research, not even an ID in a text."""
    if not content.overview:
        return
    for name in _filled(content.data, "media", "questions", "research"):
        yield name, "patří jen do vydání vse"
    for path, value in content.nodes:
        match value:
            case PersonPage() if value.research is not None:
                yield f"{path}.research", "patří jen do vydání vse"
            case SourceLabel() if extra := _filled(value, "detail", "record", "url"):
                yield path, f"pramen smí být jen slovo, ne {', '.join(extra)}"
            case CitedSource() if extra := _filled(value, "detail", "record"):
                yield path, f"zdroj příběhu smí mít jen název a adresu, ne {', '.join(extra)}"
            case EntityId() if not isinstance(value, _OVERVIEW_IDS):
                yield path, f"{value} patří jen do vydání vse"
            case str() if "/media/" in value or any(m["prefix"] in _FULL_ONLY for m in _ID_IN_TEXT.finditer(value)):
                yield path, "text odkazuje na něco, co je jen ve vydání vse"
            case _:
                pass


def _pages(data: SiteData) -> dict[type[EntityId], list[EntityId]]:
    """The IDs that have a page, a place on a page or a file in this edition."""
    r = data.research
    return {
        PersonId: [p.id for p in data.persons],
        RelationshipId: [f.id for f in data.families],
        SurnameId: [x.id for x in data.lines],
        ArticleId: [a.id for a in data.articles],
        MediaId: [m.id for m in data.media],
        QuestionId: [q.id for q in data.questions],
        RecordId: [x.id for x in r.records] if r else [],
        SourceId: [x.id for x in r.sources] if r else [],
        LeadId: [x.id for x in r.leads] if r else [],
        SearchId: [x.id for x in r.searches] if r else [],
        ReasoningId: [x.id for x in r.reasonings] if r else [],
    }


def _links_lead_somewhere(content: _Content) -> _Found:
    pages = {cls: frozenset(ids) for cls, ids in _pages(content.data).items()}
    grouping = {f"{path}.surname" for path, _ in content.each(MentionView)}
    for path, value in content.nodes:
        if isinstance(value, EntityId):
            if path not in grouping and value not in pages[type(value)]:
                yield path, f"{value} v tomhle vydání nemá stránku"
        elif isinstance(value, str) and not value.startswith("http"):
            for m in _ID_IN_TEXT.finditer(value):
                if m["prefix"] == PersonId.prefix and m[0] not in pages[PersonId]:
                    yield path, f"text jmenuje {m[0]}, který v tomhle vydání nemá stránku"


def _ids_are_unique(content: _Content) -> _Found:
    lists: list[Sequence[str]] = [*_pages(content.data).values(), [p.id for p in content.data.tree.persons]]
    for ids in lists:
        for id, count in Counter(ids).items():
            if count > 1:
                yield id, "je ve vydání víckrát"
    known = {p.id for p in content.data.tree.persons}
    ends = [content.data.tree.root, *(e for t in content.data.tree.parents for e in (t.parent, t.child))]
    ends += [e for c in content.data.tree.couples for e in c.partners]
    for id in sorted(set(ends) - known):
        yield "tree", f"vazba na {id}, který ve stromu není"


_RULES: tuple[Callable[[_Content], _Found], ...] = (
    _living_links,
    _living_pages,
    _living_marriages,
    _living_elsewhere,
    _living_records,
    _living_in_tree,
    _overview_ties,
    _overview_content,
    _links_lead_somewhere,
    _ids_are_unique,
)
