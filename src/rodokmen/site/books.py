"""The map of the books: which years of a village they hold and which of them somebody has read."""

from rodokmen.queries.book_map import BookMap, MappedBook, book_map
from rodokmen.site.context import SiteContext
from rodokmen.site.model import BookMapView, BookView
from rodokmen.site.texts import plain


def book_maps(ctx: SiteContext) -> tuple[BookMapView, ...]:
    """By the name of the village, each event apart."""
    return tuple(_map(ctx, m) for m in book_map(ctx.store, None, None).maps.items)


def _map(ctx: SiteContext, m: BookMap) -> BookMapView:
    return BookMapView(
        place=plain(ctx, m.name, entity=m.place, field="names"),
        kind=m.kind,
        books=tuple(_book(ctx, b) for b in m.books),
        no_book=m.no_book,
        duplicate_only=m.duplicate_only,
        read=m.read,
        glanced=m.glanced,
        unread=m.unread,
    )


def _book(ctx: SiteContext, b: MappedBook) -> BookView:
    signature = plain(ctx, b.shelfmark, entity=b.source, field="shelfmark")
    return BookView(
        source=b.source,
        label=f"sign. {signature}" if signature else plain(ctx, b.title, entity=b.source, field="title"),
        years=b.years,
        index=b.index,
        duplicate=b.duplicate,
        url=b.url,
        also=b.also,
    )
