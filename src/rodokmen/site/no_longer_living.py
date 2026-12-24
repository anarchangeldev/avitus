"""Who was living in the last release and is not now: their facts, notes, weddings and records were on no website only
because they lived, and would now come out by themselves. The release stops until somebody decides on each: a
restriction keeps it back, `rodokmen web allow` lets it go.

The book of releases remembers who was living. Whoever was surely born long ago stops nothing: there nobody died, it
was only found out when they lived."""

from collections.abc import Collection, Iterable, Iterator
from typing import Final, NamedTuple

from rodokmen.labels import czech
from rodokmen.model.conclusions import Couple, NameFact
from rodokmen.model.enums import Certainty
from rodokmen.model.ids import PersonId, RecordId
from rodokmen.model.lists import Ledger
from rodokmen.queries.facts import AnyFact, name_text
from rodokmen.site.context import SiteContext, date_text
from rodokmen.site.fact_rows import fact_rows
from rodokmen.site.families import is_living_couple
from rodokmen.site.model import SiteProblem
from rodokmen.storage.layout import id_key

_SHOWN: Final = 80  # letters of a note


class Item(NamedTuple):
    id: str
    person: PersonId
    text: str
    can_be_restricted: bool


class NoLongerLiving(NamedTuple):
    waiting: tuple[Item, ...]  # each to be decided
    old: tuple[PersonId, ...]


def no_longer_living(ctx: SiteContext, ledger: Ledger) -> NoLongerLiving:
    now = {new for id in ledger.living or () for new in ctx.now(id) if isinstance(new, PersonId)}
    late = sorted((id for id in now if id in ctx.persons and not ctx.is_living(id)), key=id_key)
    old = tuple(id for id in late if ctx.is_old(id))
    recent = [id for id in late if id not in old]
    items = {item.id: item for id in recent for item in _items(ctx, id, recent)}
    return NoLongerLiving(tuple(i for i in items.values() if i.id not in ledger.allowed), old)


def after_release(ledger: Ledger, living: Iterable[PersonId]) -> Ledger:
    """What was allowed is out by now."""
    return Ledger(baseline=ledger.baseline, seen=ledger.seen, living=tuple(sorted(living, key=id_key)))


def problems_of(ctx: SiteContext, found: NoLongerLiving) -> tuple[SiteProblem, ...]:
    return tuple(
        SiteProblem(
            rule="no_longer_living", entity=item.id, field=item.person,
            message=f"{ctx.name(item.person)} už není mezi žijícími, takže by se na webu objevilo: {item.text}.",
            hint=f"nech rozhodnout uživatele. Uvolnit: rodokmen web allow {item.id}. Neuvolnit: "
            + ("restriction confidential nebo privacy" if item.can_be_restricted else f"privacy hide u {item.person}"),
        )
        for item in found.waiting
    )  # fmt: skip


def review_of(ctx: SiteContext, found: NoLongerLiving) -> tuple[SiteProblem, ...]:
    return tuple(
        SiteProblem(
            rule="no_longer_living_old", entity=id, field="",
            message=f"{ctx.name(id)} už není mezi žijícími (doklad je starší 100 let), na webu bude celá karta.",
            hint="nic, jen pro kontrolu",
        )
        for id in found.old
    )  # fmt: skip


def _items(ctx: SiteContext, person: PersonId, late: Collection[PersonId]) -> Iterator[Item]:
    for fact in ctx.facts(person):
        yield Item(fact.id, person, _fact_text(ctx, person, fact), can_be_restricted=True)
    for note in ctx.notes:
        people = [i for i in note.about if isinstance(i, PersonId)]
        # one that is also about somebody dead has been on their card
        if person in people and all(ctx.is_living(p) or p in late for p in people):
            text = note.text if len(note.text) <= _SHOWN else f"{note.text[:_SHOWN]}…"
            yield Item(note.id, person, f"poznámka „{text}“", can_be_restricted=True)
    for couple in ctx.couples:
        if person in couple.partners and couple.events and not is_living_couple(ctx, couple):
            yield Item(couple.id, person, _couple_text(ctx, couple), can_be_restricted=False)
    for id in _records(ctx, person):
        yield Item(id, person, f"zápis {ctx.records[id].title or id}", can_be_restricted=False)


def _fact_text(ctx: SiteContext, person: PersonId, fact: AnyFact) -> str:
    if isinstance(fact, NameFact):
        return f"jméno {name_text(fact.value.name)}"
    row = next(iter(fact_rows(ctx, person, [fact])), None)
    said = "" if row is None else ", ".join(x for x in (row.date, row.place, row.text) if x)
    return " ".join(x for x in (czech(fact.kind), said) if x)


def _couple_text(ctx: SiteContext, couple: Couple) -> str:
    events = [e for e in couple.events if e.certainty is not Certainty.DISPROVED]
    return "; ".join(
        " ".join(x for x in (czech(e.kind), date_text(e.date), ctx.place_text(e.place)) if x) for e in events
    )


def _records(ctx: SiteContext, person: PersonId) -> Iterator[RecordId]:
    """With a page now, and what is written in their margins."""
    found = dict.fromkeys(p.record for p in ctx.personas_of.get(person, ()))
    for id in found.copy():
        found |= dict.fromkeys(r.id for r in ctx.records.values() if r.annotates == id)
    return (id for id in found if ctx.has_record_page(id) and not ctx.is_private_record(id))
