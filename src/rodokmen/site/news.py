"""News on the home page, from the ledger of releases (plan 6, decision 10): what is in the database and was not on the
website before has the day of this release."""

from collections.abc import Iterable, Iterator
from datetime import date, timedelta
from typing import Final, NamedTuple

from rodokmen.model.conclusions import Couple, NameFact
from rodokmen.model.enums import SINGLE_FACTS, Certainty, FactKind
from rodokmen.model.ids import ArticleId, PersonId
from rodokmen.model.lists import Ledger
from rodokmen.queries.person import marriage_of
from rodokmen.site.context import SiteContext
from rodokmen.site.fact_rows import shown_exactly
from rodokmen.site.families import is_living_couple
from rodokmen.site.model import NewsItem, NewsKind
from rodokmen.site.texts import place, plain

_FRESH: Final = timedelta(days=365)
_TEXTS: Final = {
    NewsKind.PERSON: "Přibyla nová osoba",
    NewsKind.BIRTH: "Doložené narození",
    NewsKind.MARRIAGE: "Doložená svatba",
    NewsKind.DEATH: "Doložené úmrtí",
    NewsKind.PICTURE: "Nová fotka nebo dokument",
    NewsKind.PARENTS: "Nově nalezení rodiče",
}
_LATER: Final = (NewsKind.PICTURE, NewsKind.HOUSE, NewsKind.PARENTS)  # the ledger may be older than these
_WITH_PERSON: Final = (NewsKind.BIRTH, NewsKind.PARENTS)  # no news of their own when the person is new too
_ORDER: Final = {kind: n for n, kind in enumerate(NewsKind)}


class _Event(NamedTuple):
    key: str  # in the ledger
    kind: NewsKind
    person: PersonId | None = None
    partner: PersonId | None = None  # in a wedding
    article: ArticleId | None = None
    house: str = ""
    private: bool = False  # a detail of a living person


def release_keys(ctx: SiteContext) -> tuple[str, ...]:
    """What `advance` writes down after the release: of both editions and of the living too, so that nothing old
    becomes news when somebody dies."""
    return tuple(event.key for event in _events(ctx))


def news(ctx: SiteContext, ledger: Ledger) -> tuple[NewsItem, ...]:
    """The latest first; none at the first release, nor of a kind that no release has watched yet."""
    if ledger.baseline is None:
        return ()
    found: list[tuple[date, _Event]] = []
    for event in _events(ctx):
        day = ledger.seen.get(event.key, ctx.today)
        since = ledger.since.get(event.kind) if event.kind in _LATER else ledger.baseline
        if since is None or day <= since or ctx.today - day >= _FRESH or not _may_be_said(ctx, event):
            continue
        found.append((day, event))
    arrived = {(day, e.person) for day, e in found if e.kind is NewsKind.PERSON}
    kept = [(day, e) for day, e in found if e.kind not in _WITH_PERSON or (day, e.person) not in arrived]
    kept.sort(key=lambda t: (-t[0].toordinal(), _ORDER[t[1].kind]))  # stable: then by ID
    return tuple(dict.fromkeys(_item(ctx, day, e) for day, e in kept))  # both parents or more pictures are one item


def advance(ledger: Ledger, keys: Iterable[str], day: date) -> Ledger:
    """The ledger after a release of `day` with `keys`. What was in it keeps its day, even when it is gone now."""
    new = {key: day for key in keys if key not in ledger.seen}
    since = {kind.value: day for kind in _LATER} | ledger.since
    return Ledger(baseline=ledger.baseline or day, since=since, seen=dict(sorted((ledger.seen | new).items())))


def _events(ctx: SiteContext) -> Iterator[_Event]:
    for id in ctx.persons:
        yield _Event(str(id), NewsKind.PERSON, person=id)
    for id in ctx.persons:
        for kind, what in ((FactKind.BIRTH, NewsKind.BIRTH), (FactKind.DEATH, NewsKind.DEATH)):
            fact = ctx.fact(id, kind)
            if fact is not None and fact.certainty is Certainty.DOCUMENTED:
                yield _Event(str(fact.id), what, person=id, private=ctx.is_living(id))
    for couple in ctx.couples:
        if _is_documented(couple):
            private = is_living_couple(ctx, couple)
            one, *other = couple.partners
            partner = other[0] if other else None
            yield _Event(f"{couple.id}#marriage", NewsKind.MARRIAGE, person=one, partner=partner, private=private)
    for article in ctx.articles.values():
        yield _Event(str(article.id), NewsKind.ARTICLE, article=article.id)
    for id, person in ctx.persons.items():
        for media in ctx.media(person.media):
            yield _Event(f"{media}#{id}", NewsKind.PICTURE, person=id, private=ctx.is_living(id))
    yield from _houses(ctx)
    for id in ctx.persons:
        for link in ctx.own_parents(id):
            private = ctx.is_living(id) or ctx.is_living(link.parent)
            yield _Event(f"{id}#{link.parent}", NewsKind.PARENTS, person=id, private=private)


def _houses(ctx: SiteContext) -> Iterator[_Event]:
    """Each once, by the first of those whose card leads to it."""
    found: dict[str, _Event] = {}
    for id in ctx.persons:
        for fact in ctx.facts(id) if not ctx.is_living(id) else ():
            if isinstance(fact, NameFact) or (fact.kind in SINGLE_FACTS and fact != ctx.fact(id, fact.kind)):
                continue
            exact = shown_exactly(ctx, fact)
            if exact is not None and not exact.grave and exact.place not in found:
                name = place(ctx, fact.value.place, entity=fact.id, field="value.place")
                found[exact.place] = _Event(exact.place, NewsKind.HOUSE, person=id, house=name)
    yield from found.values()


def _is_documented(couple: Couple) -> bool:
    wedding = marriage_of(couple)
    return wedding is not None and wedding.certainty is Certainty.DOCUMENTED


def _may_be_said(ctx: SiteContext, event: _Event) -> bool:
    return not event.private and (event.person is None or ctx.has_card(event.person))


def _item(ctx: SiteContext, day: date, event: _Event) -> NewsItem:
    if event.article is not None:
        title = plain(ctx, ctx.articles[event.article].title, entity=event.article, field="title")
        return NewsItem(date=day, kind=event.kind, text=f"Nový příběh: {title}", person=None, article=event.article)
    person = ctx.link(event.person) if event.person is not None else None
    if event.house:
        text = f"Dům na mapě: {event.house}"
        return NewsItem(date=day, kind=event.kind, text=text, person=person, article=None)
    partner = ctx.link(event.partner) if event.partner is not None else None
    names = " a ".join(link.name for link in (person, partner) if link is not None)
    return NewsItem(date=day, kind=event.kind, text=f"{_TEXTS[event.kind]}: {names}", person=person, article=None)
