"""The interactive tree: everybody, with the ties between them.

In the overview a living person is a box without a name, and what ties the boxes together would still say who they
are. So the living are tied only to the dead, or to each other on the line of the root; the living children who are left
with the same parents are one box, and a living person nothing would hold in the tree is not in it (decision 3).
"""

from collections import defaultdict
from typing import NamedTuple

from rodokmen.model.conclusions import EventFact
from rodokmen.model.enums import Certainty, FactKind, Sex
from rodokmen.model.ids import PersonId
from rodokmen.site.context import SiteContext, is_own_parent
from rodokmen.site.families import shown_certainty
from rodokmen.site.model import ANONYMOUS, Tree, TreeCouple, TreeParent, TreePerson, TreeRelation
from rodokmen.site.texts import plain
from rodokmen.storage.layout import id_key


class _Tie(NamedTuple):
    parent: PersonId
    child: PersonId
    certainty: Certainty
    preferred: bool


def tree(ctx: SiteContext) -> Tree:
    ties = [
        _Tie(x.parent, x.child, x.certainty, is_own_parent(x)) for links in ctx.parent_links.values() for x in links
    ]
    couples = [(c.partners[0], c.partners[1]) for c in ctx.couples if len(c.partners) == 2]
    ties = [t for t in ties if _may_be_tied(ctx, t.parent, t.child)]
    couples = [pair for pair in couples if _may_be_tied(ctx, *pair)]
    ids = _ids(ctx, ties, couples)
    relations = _relations(ctx)
    persons = {
        id: _person(ctx, who, id, relations[who]) for who, id in reversed(ids.items())
    }  # the first in a box stands for it
    parents = {
        (ids[t.parent], ids[t.child]): TreeParent(
            parent=ids[t.parent], child=ids[t.child], certainty=t.certainty, preferred=t.preferred
        )
        for t in sorted(ties, key=lambda t: t.preferred)  # of more links of the same two the preferred one stays
    }
    pairs = [(ids[a], ids[b]) for a, b in couples]
    if not ctx.full:  # by the new IDs, not by those of the living
        pairs = sorted((min(pair), max(pair)) for pair in pairs)
    return Tree(
        root=ids[ctx.root],
        persons=tuple(persons[id] for id in dict.fromkeys(ids.values())),
        parents=tuple(parents[key] for key in sorted(parents, key=lambda k: (k[1], k[0]))),
        couples=tuple(TreeCouple(partners=pair) for pair in dict.fromkeys(pairs)),
    )


def _on_root_line(ctx: SiteContext, id: PersonId) -> bool:
    return id in ctx.numbers


def _may_be_tied(ctx: SiteContext, a: PersonId, b: PersonId) -> bool:
    if ctx.full or not (ctx.is_living(a) and ctx.is_living(b)):
        return True
    return _on_root_line(ctx, a) and _on_root_line(ctx, b)


def _ids(ctx: SiteContext, ties: list[_Tie], couples: list[tuple[PersonId, PersonId]]) -> dict[PersonId, str]:
    """Who is in the tree and under what ID."""
    if ctx.full:
        return {id: str(id) for id in ctx.persons}
    parents: dict[PersonId, set[PersonId]] = defaultdict(set)
    tied: dict[PersonId, set[PersonId]] = defaultdict(set)
    for t in ties:
        parents[t.child].add(t.parent)
    for a, b in (*((t.parent, t.child) for t in ties), *couples):
        tied[a].add(b)
        tied[b].add(a)

    def place(id: PersonId) -> tuple[object, ...]:
        """In the pedigree, then by the dead around them: the order of the boxes must not be that of the IDs."""
        if id in ctx.numbers:
            return 0, ctx.numbers[id][0]
        return 1, sorted(id_key(x) for x in tied[id])

    ids = {id: str(id) for id in ctx.persons if not ctx.is_living(id)}
    living = [id for id in ctx.persons if ctx.is_living(id) and (_on_root_line(ctx, id) or id in tied)]
    boxes: dict[frozenset[PersonId], str] = {}
    count = 0
    for id in sorted(living, key=place):
        on_line = _on_root_line(ctx, id)
        family = frozenset(parents[id]) if not on_line else frozenset[PersonId]()
        if family in boxes:
            ids[id] = boxes[family]
            continue
        count += 1
        ids[id] = f"z{count}"
        if family:
            boxes[family] = ids[id]
    return ids


def _person(ctx: SiteContext, who: PersonId, id: str, relation: TreeRelation) -> TreePerson:
    living = ctx.is_living(who)
    hidden = living and not ctx.full
    return TreePerson(
        id=id,
        name=ANONYMOUS if hidden else ctx.name(who),
        sex=Sex.U if hidden else ctx.persons[who].sex,
        years=ctx.years(who),
        birth_place="" if living else _place(ctx, who, FactKind.BIRTH),
        death_place="" if living else _place(ctx, who, FactKind.DEATH),
        living=living,
        relation=relation,
        certainty=shown_certainty(ctx, who),
    )


def _place(ctx: SiteContext, who: PersonId, kind: FactKind) -> str:
    fact = ctx.fact(who, kind)
    if not isinstance(fact, EventFact):
        return ""
    return plain(ctx, ctx.place_name(fact.value.place), entity=fact.id, field="value.place")


def _relations(ctx: SiteContext) -> dict[PersonId, TreeRelation]:
    """The nearest that holds: an ancestor, a blood relative, their partner; then who is known only as a candidate for
    a parent, and the families the partners come from."""
    blood = ctx.kin.blood(ctx.root)
    partners = {p for id in blood for p in ctx.kin.partners(id)}
    candidates = {x.parent for links in ctx.parent_links.values() for x in links if not is_own_parent(x)}

    def relation(id: PersonId) -> TreeRelation:
        if id == ctx.root:
            return TreeRelation.ROOT
        for relation, among in (
            (TreeRelation.ANCESTOR, ctx.numbers),
            (TreeRelation.BLOOD, blood),
            (TreeRelation.PARTNER, partners),
            (TreeRelation.CANDIDATE, candidates),
        ):
            if id in among:
                return relation
        return TreeRelation.PARTNER_FAMILY

    return {id: relation(id) for id in ctx.persons}
