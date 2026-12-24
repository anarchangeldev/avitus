"""The home page and the stories."""

from collections.abc import Iterable, Iterator
from typing import Final

from rodokmen.model.enums import Certainty, RecordKind, SiteTextKey
from rodokmen.model.family import Article, SiteText
from rodokmen.model.ids import MediaId
from rodokmen.site.citations import cited_sources
from rodokmen.site.confidential import copies_of
from rodokmen.site.context import SiteContext
from rodokmen.site.coords import coords_of
from rodokmen.site.model import ArticlePage, Html, SiteInfo, Stats, StoryPlace
from rodokmen.site.texts import plain, to_html

# what the home page calls the records of registers
_REGISTER: Final = (RecordKind.BIRTH, RecordKind.MARRIAGE, RecordKind.BANNS, RecordKind.DEATH)


def articles(ctx: SiteContext) -> tuple[ArticlePage, ...]:
    """The public ones."""
    pages: list[ArticlePage] = []
    for a in ctx.articles.values():
        pages.append(
            ArticlePage(
                id=a.id,
                title=plain(ctx, a.title, entity=a.id, field="title"),
                html=to_html(ctx, a.text, entity=a.id, field="text"),
                teaser=to_html(ctx, a.teaser, entity=a.id, field="teaser") or None,
                on_home=a.on_home,
                persons=ctx.links(ctx.named_in(a.text)),
                sources=cited_sources(ctx, a.sources),
                places=tuple(_story_places(ctx, a)),
                copies=ctx.full and bool(copies_of(ctx, a)),
            )
        )
    return tuple(pages)


def _story_places(ctx: SiteContext, article: Article) -> Iterator[StoryPlace]:
    for id in article.places:
        name = plain(ctx, ctx.place(id).current_name, entity=id, field="names")
        coords = coords_of(ctx, id)
        if coords is None:
            ctx.to_review(
                "story_place_nowhere", article.id, "places",
                f"Místo příběhu {name} ({id}) nemá polohu, takže na mapě nebude.",
                f"doplň polohu: rodokmen place geocode --place {id}",
            )  # fmt: skip
        else:
            yield StoryPlace(name=name, lat=coords.lat, lon=coords.lon)


def site_info(ctx: SiteContext, media: Iterable[MediaId]) -> SiteInfo:
    """`media` are the pictures of this edition (none in the overview)."""
    site = ctx.config.site
    intro, footer = ctx.store.site_text(SiteTextKey.INTRO), ctx.store.site_text(SiteTextKey.FOOTER)
    picture = intro.media if ctx.full and intro is not None and intro.media in set(media) else None
    title = site.title if site is not None else ctx.config.name
    return SiteInfo(
        title=plain(ctx, title, entity="rodokmen.toml", field="site.title"),
        description=plain(ctx, site.description if site else None, entity="rodokmen.toml", field="site.description"),
        contact=_contact(ctx),
        intro_title=plain(ctx, intro.title if intro is not None else None, entity="intro", field="title"),
        intro=_paragraphs(ctx, intro),
        intro_image=picture,
        footer=_paragraphs(ctx, footer),
    )


def _contact(ctx: SiteContext) -> str | None:
    """The one who keeps the website is usually living, so the overview leaves such a name out."""
    contact = ctx.config.site.contact if ctx.config.site is not None else None
    if contact is None or (not ctx.full and (ctx.watch.find(contact.name) or ctx.watch.alone(contact.name))):
        return None
    return contact.name


def _paragraphs(ctx: SiteContext, text: SiteText | None) -> Html:
    if text is None:
        return ""
    return "".join(to_html(ctx, p, entity=text.key.value, field="paragraphs") for p in text.paragraphs)


def stats(ctx: SiteContext) -> Stats:
    known = [id for id in ctx.numbers if id != ctx.root and ctx.has_card(id)]
    return Stats(
        ancestors=len(known),
        documented=sum(ctx.certainty(id) is Certainty.DOCUMENTED for id in known),
        generations=max(numbers[-1] for numbers in ctx.numbers.values()).bit_length(),
        records=sum(r.kind in _REGISTER for r in ctx.records.values()),
    )
