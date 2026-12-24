"""What is still to be found on the ancestral lines, the easiest first: `rodokmen gaps` for the family.

The years and the village to look in are counted from the children and the weddings, so they are left out where they
would tell something of a living person; an event somebody restricted is not said to be missing.
"""

from itertools import groupby

from rodokmen.model.conclusions import Couple
from rodokmen.model.enums import RecordKind
from rodokmen.model.ids import PersonId
from rodokmen.queries.gaps import Gap, Missing, gaps
from rodokmen.queries.next_step import STEP_TEXT
from rodokmen.site.context import SiteContext
from rodokmen.site.model import GapGroup, GapView, ToFind, WeakLinkView

_KIND = {Missing.BIRTH: RecordKind.BIRTH, Missing.MARRIAGE: RecordKind.MARRIAGE, Missing.DEATH: RecordKind.DEATH}


def to_find(ctx: SiteContext) -> ToFind:
    found = gaps(ctx.store, ctx.project, ctx.root, None)
    withheld = ctx.restricted.of_person.keys()
    open_gaps = [g for g in found.gaps.items if withheld.isdisjoint(_whose(g))]
    return ToFind(
        groups=tuple(
            GapGroup(title=STEP_TEXT[step].removesuffix(":"), gaps=tuple(_gap(ctx, g) for g in group))
            for step, group in groupby(open_gaps, key=lambda g: g.step)
        ),
        links=tuple(
            WeakLinkView(
                child=ctx.link(x.child.id), parent=ctx.link(x.parent.id), certainty=x.certainty, ancestors=x.ancestors
            )
            for x in found.links.items
            if withheld.isdisjoint((x.child.id, x.parent.id))
        ),
        unread=tuple(
            u.record for u in found.unread.items if u.record in ctx.records and not ctx.is_private_record(u.record)
        ),
    )


def _whose(gap: Gap) -> tuple[PersonId, ...]:
    return (gap.person.id, gap.partner.id) if gap.partner is not None else (gap.person.id,)


def _gap(ctx: SiteContext, gap: Gap) -> GapView:
    quiet = any(ctx.is_living(id) for id in _counted_from(ctx, _whose(gap)))
    return GapView(
        person=ctx.link(gap.person.id),
        partner=ctx.link(gap.partner.id) if gap.partner is not None else None,
        event=_KIND[gap.event],
        years="" if quiet else _years(gap.first, gap.last),
        place="" if quiet else gap.place or "",
        certainty=gap.certainty,
        books=() if quiet else gap.books,
    )


def _counted_from(ctx: SiteContext, whose: tuple[PersonId, ...]) -> set[PersonId]:
    """Everybody whose dates and villages the search may be counted from."""
    children = {x.child for links in ctx.parent_links.values() for x in links if x.parent in whose}
    beside = {x.parent for child in children for x in ctx.parent_links[child]}
    return {*whose, *children, *beside, *(p for c in _couples(ctx, whose) for p in c.partners)}


def _couples(ctx: SiteContext, whose: tuple[PersonId, ...]) -> list[Couple]:
    return [c for c in ctx.couples if not {*whose}.isdisjoint(c.partners)]


def _years(first: int | None, last: int | None) -> str:
    if first is not None and last is not None:
        return str(first) if first == last else f"{first}–{last}"
    return f"od {first}" if first is not None else f"do {last}" if last is not None else ""
