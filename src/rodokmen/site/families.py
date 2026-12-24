"""Pedigrees, couples with their children, the pages of families and of family lines."""

from collections.abc import Iterable, Mapping
from typing import Final

from rodokmen.model.conclusions import Couple
from rodokmen.model.enums import Certainty, RecordKind
from rodokmen.model.ids import PersonId, RecordId, RelationshipId, SurnameId
from rodokmen.model.refs import EvidenceRef
from rodokmen.queries.facts import name_text
from rodokmen.queries.lineage import kekule
from rodokmen.queries.person import marriage_of
from rodokmen.rules.privacy import limits_of, named_partner_may_live
from rodokmen.site.context import FIRST_LINE, SiteContext, date_key, date_text
from rodokmen.site.model import ANONYMOUS, CoupleView, FamilyPage, LinePage, PersonLink, Slot
from rodokmen.site.texts import place, plain, to_html
from rodokmen.storage.layout import id_key

LINE_COLORS: Final = ("#EFB45F", "#F09A78", "#E58AA6", "#B99AE0", "#86B8E8", "#6FCBB9", "#9CD17A", "#D3D46A")
_NOT_OF_THE_COUPLE: Final = (RecordKind.BIRTH, RecordKind.DEATH)


def ancestor_slots(ctx: SiteContext, root: PersonId) -> tuple[Slot, ...]:
    """The pedigree of `root`, with them as number 1; who is in it twice, has two places. Everybody above an
    uncertain parent is uncertain too."""
    who = {n: person for person, numbers in kekule(ctx.store, root).items() for n in numbers}
    disputed: set[int] = set()
    slots: list[Slot] = []
    for number, person in sorted(who.items()):
        links = ctx.own_parents(who[number // 2]) if number > 1 else ()
        if number // 2 in disputed or any(x.parent == person and x.certainty is Certainty.DISPUTED for x in links):
            disputed.add(number)
        slots.append(
            Slot(
                number=number,
                person=ctx.link(person),
                certainty=Certainty.DISPUTED if number in disputed else shown_certainty(ctx, person),
                line=ctx.line_at(number) if root == ctx.root else ctx.line_of(person),
            )
        )
    return tuple(slots)


def shown_certainty(ctx: SiteContext, person: PersonId) -> Certainty:
    """Of somebody who is only „žijící osoba“ it would say whether their birth is documented."""
    return ctx.certainty(person) if ctx.has_card(person) else Certainty.DOCUMENTED


def couple_views(ctx: SiteContext, person: PersonId) -> tuple[CoupleView, ...]:
    """The marriages in their order, then the children whose other parent is in no couple with the person."""
    own = couples_of(ctx, person)
    views: list[CoupleView] = []
    placed: set[PersonId] = set()
    for couple in own:
        children = children_of(ctx, couple)
        placed |= set(children)
        views.append(
            CoupleView(
                family=couple.id if couple.id in ctx.family_ids else None,
                partner=partner_of(ctx, couple, person),
                marriage=marriage_text(ctx, couple),
                children=ctx.links(children),
            )
        )
    rest: dict[PersonId | None, list[PersonId]] = {}
    for child in ctx.children.get(person, ()):
        if child not in placed:
            other = next((p for p in ctx.parents(child) if p is not None and p != person), None)
            rest.setdefault(other, []).append(child)
    for other, children in rest.items():
        partner = ctx.link(other) if other is not None else None
        views.append(CoupleView(family=None, partner=partner, marriage="", children=ctx.links(children)))
    return tuple(views)


def couples_of(ctx: SiteContext, person: PersonId) -> list[Couple]:
    order = {id: n for n, id in enumerate(ctx.persons[person].couple_order)}

    def key(couple: Couple) -> tuple[object, ...]:
        wedding = marriage_of(couple)
        when = date_key(wedding.date if wedding is not None else None)
        return order.get(couple.id, len(order)), when, id_key(couple.id)

    return sorted((c for c in ctx.couples if person in c.partners), key=key)


def children_of(ctx: SiteContext, couple: Couple) -> tuple[PersonId, ...]:
    """Those with just these known parents, as the couple orders them, else by age, the living last. A child with one
    known parent belongs to the couple in which the other partner is not known either, unless there are more such
    couples."""
    first = couple.partners[0]
    parents = set(couple.partners)
    found = [c for c in ctx.children.get(first, ()) if set(ctx.parents(c)) - {None} == parents]
    if len(parents) == 1 and sum(c.partners == couple.partners for c in ctx.couples) > 1:
        found = [c for c in found if c in couple.child_order]
    order = {id: n for n, id in enumerate(couple.child_order)}
    return tuple(sorted(found, key=lambda c: _place_of_child(ctx, c, order)))


def _place_of_child(ctx: SiteContext, child: PersonId, order: Mapping[PersonId, int]) -> tuple[object, ...]:
    place = 0 if ctx.is_living(child) else order.get(child, len(order))  # the order of a couple is the age too
    return ctx.is_living(child), place, ctx.age_key(child)


def parents_family(ctx: SiteContext, child: PersonId) -> RelationshipId | None:
    parent = next((p for p in ctx.parents(child) if p is not None), None)
    if parent is None:
        return None
    family = next((c.id for c in ctx.couples if parent in c.partners and child in children_of(ctx, c)), None)
    return family if family in ctx.family_ids else None


def partner_of(ctx: SiteContext, couple: Couple, person: PersonId) -> PersonLink | None:
    other = next((p for p in couple.partners if p != person), None)
    return ctx.link(other) if other is not None else _partner_by_name(ctx, couple)


def _partner_by_name(ctx: SiteContext, couple: Couple) -> PersonLink | None:
    name = name_text(couple.partner_name) if couple.partner_name is not None else ""
    if not name:
        return None
    if _unknown_partner_may_live(ctx, couple):
        return PersonLink(id=None, name=name if ctx.full else ANONYMOUS, living=True)
    return PersonLink(id=None, name=plain(ctx, name, entity=couple.id, field="partner_name"))


def is_living_couple(ctx: SiteContext, couple: Couple) -> bool:
    """One of them lives, so the wedding is a detail of a living person."""
    return any(ctx.is_living(p) for p in couple.partners) or _unknown_partner_may_live(ctx, couple)


def _unknown_partner_may_live(ctx: SiteContext, couple: Couple) -> bool:
    return named_partner_may_live(ctx.store, couple, limits_of(ctx.config, ctx.today))


def marriage_text(ctx: SiteContext, couple: Couple) -> str:
    """„11. 2. 1919, Testov“."""
    wedding = marriage_of(couple)
    if wedding is None or is_living_couple(ctx, couple):
        return ""
    where = place(ctx, wedding.place, entity=couple.id, field="events.place")
    return ", ".join(x for x in (date_text(wedding.date), where) if x)


def family_pages(ctx: SiteContext) -> tuple[FamilyPage, ...]:
    pages: list[FamilyPage] = []
    for couple in ctx.couples:
        if couple.id not in ctx.family_ids:
            continue
        unknown = _partner_by_name(ctx, couple) if len(couple.partners) == 1 else None
        pages.append(
            FamilyPage(
                id=couple.id,
                partners=(*map(ctx.link, couple.partners), *([unknown] if unknown is not None else [])),
                marriage=marriage_text(ctx, couple),
                children=ctx.links(children_of(ctx, couple)),
                records=_records(ctx, couple),
            )
        )
    return tuple(pages)


def _records(ctx: SiteContext, couple: Couple) -> tuple[RecordId, ...]:
    """Of the wedding; the record of a birth proves the couple too, but it is on the card of the child."""
    if is_living_couple(ctx, couple):
        return ()
    evidence: Iterable[EvidenceRef] = (*(e for event in couple.events for e in event.evidence), *couple.evidence)
    ids = dict.fromkeys(e.record for e in evidence if ctx.has_record_page(e.record))
    return tuple(id for id in ids if ctx.records[id].kind not in _NOT_OF_THE_COUPLE)


# ---------------------------------------------------------------- lines


def line_pages(ctx: SiteContext) -> tuple[LinePage, ...]:
    slots = ancestor_slots(ctx, ctx.root)
    return tuple(
        LinePage(
            id=id,
            label=_label(ctx, id),
            color=_color(ctx, head, n),
            founder=ctx.link(head),
            text="".join(to_html(ctx, x.text, entity=x.id, field="text") for x in ctx.notes if id in x.about),
            spellings=tuple(x for x in (ctx.surnames[id].name, ctx.surnames[id].feminine) if x),
            members=tuple(s for s in slots if s.line == id),
        )
        for n, (head, id) in enumerate(sorted(ctx.line_heads.items(), key=lambda t: id_key(t[1])))
    )


def _label(ctx: SiteContext, id: SurnameId) -> str:
    surname = ctx.surnames[id]
    return plain(ctx, surname.family_label, entity=id, field="family_label") or surname.name


def _color(ctx: SiteContext, head: PersonId, n: int) -> str:
    """By the place in the third generation, so that neighbours in the fan chart differ; a line named by somebody
    else takes the next one."""
    number = next((x for x in ctx.numbers.get(head, ()) if FIRST_LINE <= x < 2 * FIRST_LINE), FIRST_LINE + n)
    return LINE_COLORS[(number - FIRST_LINE) % len(LINE_COLORS)]
