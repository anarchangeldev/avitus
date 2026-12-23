"""What the cards and the research say of a record alike: its title, its date, and who is in it."""

from typing import Final

from rodokmen.labels import czech, label
from rodokmen.model.enums import PersonaRole
from rodokmen.model.ids import PersonId
from rodokmen.model.sources import Persona, Record
from rodokmen.site.context import SiteContext, date_text
from rodokmen.site.model import Mention
from rodokmen.site.texts import check, plain

# whom a record without a title is named by, the first found
_MAIN: Final = (
    PersonaRole.CHILD,
    PersonaRole.DECEASED,
    PersonaRole.GROOM,
    PersonaRole.BRIDE,
    PersonaRole.SOLDIER,
    PersonaRole.PRINCIPAL,
    PersonaRole.HUSBAND,
    PersonaRole.HEAD_OF_HOUSEHOLD,
    PersonaRole.SELLER,
    PersonaRole.BUYER,
    PersonaRole.HEIR,
)


def record_date(ctx: SiteContext, record: Record) -> str:
    """Empty when somebody living is in the record: it may be their birthday."""
    return "" if ctx.is_private_record(record.id) else date_text(record.date)


def record_title(ctx: SiteContext, record: Record) -> str:
    kind = czech(record.kind).capitalize()
    if not record.title:
        return _named_by_person(ctx, record, kind)
    if ctx.is_private_record(record.id) and ctx.watch.tells(record.title):
        return kind
    if record.date is not None and not ctx.is_private_record(record.id):
        # the date stands next to the title on the page, so they are read together
        check(ctx, f"{record.title}, {date_text(record.date)}", entity=record.id, field="title")
    return plain(ctx, record.title, entity=record.id, field="title")


def _named_by_person(ctx: SiteContext, record: Record, kind: str) -> str:
    """„Narození – František Novák“, as the scribe wrote it; nothing of who may live."""
    found = [p for role in _MAIN for p in ctx.personas if p.record == record.id and p.role is role]
    if not found or ctx.is_private_record(record.id) or ctx.may_be_living(found[0].id):
        return kind
    name = as_written(ctx, found[0], record)
    if ctx.identified(found[0].id) is None:  # the date stands next to the name, so they are read together
        check(ctx, f"{name}, {date_text(record.date)}", entity=found[0].id, field="names", recorded=record.date)
    return f"{kind} – {name}"


def as_written(ctx: SiteContext, persona: Persona, record: Record) -> str:
    return plain(ctx, persona.names[0].original, entity=persona.id, field="names", recorded=record.date)


def mentions_of(ctx: SiteContext, person: PersonId) -> tuple[Mention, ...]:
    """Where the sources name the person; the records of a foreign tree have no page to lead to."""
    found: list[tuple[Record, Mention]] = []
    for persona in ctx.personas_of.get(person, ()):
        identification = ctx.identified(persona.id)
        record = ctx.records.get(persona.record)
        if record is None or identification is None:
            continue
        mention = Mention(
            record=record.id,
            date=record_date(ctx, record),
            title=record_title(ctx, record),
            role=label(persona.role),
            as_written=as_written(ctx, persona, record),
            certainty=identification.certainty,
        )
        found.append((record, mention))
    return tuple(mention for _, mention in sorted(found, key=lambda t: ctx.record_order(t[0])))
