"""What a signed-in person gets besides the website: how everybody is related to them, their ancestors and the nearest
questions. The service only hands the files over, so whatever the edition must not say must not be in them.
"""

from collections.abc import Iterable
from typing import Final, Literal

from rodokmen.model.base import Frozen
from rodokmen.model.ids import PersonId, QuestionId
from rodokmen.site.context import SiteContext
from rodokmen.site.families import ancestor_slots
from rodokmen.site.model import Slot
from rodokmen.site.research import open_questions
from rodokmen.storage.layout import id_key

DEFAULT: Final = "vychozi"  # for an account without a person: about the root
ROOT_RELATION: Final = "hlavní osoba"


class PersonalFile(Frozen):
    format: Literal[1]
    release: str
    relations: dict[PersonId, str]  # who is not related, is missing
    ancestors: tuple[Slot, ...]
    questions: tuple[QuestionId, ...]


class AccountPerson(Frozen):
    """One who can have an account; read by the administrator and by a signed-in person of the full edition."""

    id: PersonId
    name: str
    relation: str  # to the root


def personal_files(ctx: SiteContext, release: str) -> dict[str, PersonalFile]:
    """By the ID of every living person, and `vychozi`."""
    files = {
        str(id): PersonalFile(
            format=1,
            release=release,
            relations=_relations(ctx, id, address=True),
            ancestors=ancestor_slots(ctx, id),
            questions=_nearest_questions(ctx, id),
        )
        for id in _living(ctx)
    }
    relations = _relations(ctx, ctx.root, address=False, over_living=ctx.full)
    relations.pop(ctx.root, None)  # nobody is told that the root is „ty“
    files[DEFAULT] = PersonalFile(
        format=1, release=release, relations=relations, ancestors=ancestor_slots(ctx, ctx.root), questions=()
    )
    return files


def account_persons(ctx: SiteContext) -> tuple[AccountPerson, ...]:
    """All the living with their names, whatever the edition: this file is in neither."""
    kin = ctx.kin.relations(ctx.root, address=False, name_of=ctx.name)
    return tuple(
        AccountPerson(
            id=id,
            name=ctx.name(id),
            relation=ROOT_RELATION if id == ctx.root else kin[id].text if id in kin else "",
        )
        for id in _living(ctx)
    )


def _living(ctx: SiteContext) -> Iterable[PersonId]:
    return (id for id in ctx.persons if ctx.is_living(id))


def _relations(ctx: SiteContext, viewer: PersonId, *, address: bool, over_living: bool = True) -> dict[PersonId, str]:
    """Without `over_living` „otec manželky“ is left out: it would say there is a wife. The line of the root is
    known."""

    def name_of(id: PersonId) -> str | None:
        return ctx.name(id) if ctx.has_card(id) else None

    graph = ctx.kin
    if not over_living:
        graph = graph.without({id for id in ctx.persons if ctx.is_living(id) and id not in ctx.numbers})
    kin = graph.relations(viewer, address=address, name_of=name_of)
    return {id: k.text for id, k in kin.items() if ctx.has_card(id)}


def _nearest_questions(ctx: SiteContext, viewer: PersonId) -> tuple[QuestionId, ...]:
    """By the nearest person of the question; those about nobody the viewer is tied to are last."""
    if not ctx.full:
        return ()
    steps = ctx.kin.steps(viewer)
    far = len(ctx.persons)

    def key(question: tuple[QuestionId, tuple[PersonId, ...]]) -> tuple[object, ...]:
        id, persons = question
        return min((steps.get(p, far) for p in persons), default=far), id_key(id)

    return tuple(id for id, _ in sorted(((q.id, q.persons) for q in open_questions(ctx)), key=key))
