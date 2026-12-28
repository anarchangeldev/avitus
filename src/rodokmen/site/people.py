"""The cards of people and the pedigrees on them."""

from rodokmen.model.conclusions import ParentChild
from rodokmen.model.enums import Certainty, ParentKind, Sex
from rodokmen.model.ids import ArticleId, PersonId
from rodokmen.site.context import SiteContext
from rodokmen.site.fact_rows import fact_rows
from rodokmen.site.families import ancestor_slots, couple_views, parents_family
from rodokmen.site.model import Html, PersonPage, PersonResearch
from rodokmen.site.records import company_of, mentions_of
from rodokmen.site.texts import to_html, to_inline
from rodokmen.site.times import times_of


def person_pages(ctx: SiteContext) -> tuple[PersonPage, ...]:
    return tuple(_page(ctx, id) for id in ctx.shown)


def _page(ctx: SiteContext, id: PersonId) -> PersonPage:
    living = ctx.is_living(id)
    father, mother = ctx.parents(id)
    return PersonPage(
        id=id,
        name=ctx.name(id),
        surname_unknown=ctx.surname_unknown(id),
        sex=ctx.persons[id].sex,
        years=ctx.years(id),
        living=living,
        line=ctx.line_of(id),
        certainty=ctx.certainty(id),
        also=ctx.numbers.get(id, ())[1:],
        uncertain=None if living else _uncertain(ctx, id),
        facts=() if living else fact_rows(ctx, id),
        notes=() if living else _notes(ctx, id),
        father=ctx.link(father) if father is not None else None,
        mother=ctx.link(mother) if mother is not None else None,
        parents_family=parents_family(ctx, id),
        couples=couple_views(ctx, id),
        siblings=ctx.links(siblings(ctx, id)),
        ancestors=ancestor_slots(ctx, id),
        articles=_articles(ctx, id),
        media=ctx.media(ctx.persons[id].media),
        mentions=mentions_of(ctx, id) if ctx.full and not living else (),
        company=company_of(ctx, id) if ctx.full and not living else (),
        times=times_of(ctx, id),
        research=_research(ctx, id) if ctx.full and not living else None,
    )


def siblings(ctx: SiteContext, person: PersonId) -> list[PersonId]:
    """Those with a common parent, half siblings too, by age."""
    found = {c for p in ctx.parents(person) if p is not None for c in ctx.children[p]}
    return ctx.by_age(found - {person})


def _uncertain(ctx: SiteContext, id: PersonId) -> Html | None:
    """„Otec není jistý, v úvahu připadá i …“: for a disputed parent, or when there is another candidate."""
    sentences: list[Html] = []
    for sex, words in ((Sex.M, "Otec není jistý"), (Sex.F, "Matka není jistá")):
        links = [x for x in candidate_parents(ctx, id) if ctx.persons[x.parent].sex is sex]
        others = [x.parent for x in links if not x.preferred]
        if not others and not any(x.certainty is Certainty.DISPUTED for x in links):
            continue
        named = " a ".join(f"{{{p}}}" for p in others)
        text = f"{words}, v úvahu připadá i {named}." if named else f"{words}."
        sentences.append(to_inline(ctx, text, entity=id, field="parents"))
    return " ".join(sentences) or None


def candidate_parents(ctx: SiteContext, child: PersonId) -> list[ParentChild]:
    """The biological ones that nobody has disproved, the preferred among them."""
    return [x for x in ctx.parent_links.get(child, ()) if x.kind is ParentKind.BIOLOGICAL]


def _notes(ctx: SiteContext, id: PersonId) -> tuple[Html, ...]:
    notes = (n for n in ctx.notes if id in n.about)
    return tuple(to_html(ctx, n.text, entity=n.id, field="text") for n in notes)


def _articles(ctx: SiteContext, id: PersonId) -> tuple[ArticleId, ...]:
    return tuple(a.id for a in ctx.articles.values() if id in ctx.named_in(a.text))


def _research(ctx: SiteContext, id: PersonId) -> PersonResearch | None:
    leads = tuple(x.id for x in ctx.leads.values() if id in x.about)
    searches = tuple(x.id for x in ctx.searches if id in x.persons)
    reasonings = tuple(x.id for x in ctx.reasonings if id in x.about)
    if not (leads or searches or reasonings):
        return None
    return PersonResearch(leads=leads, searches=searches, reasonings=reasonings)
