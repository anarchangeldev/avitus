"""The database as the export needs it: read once, with the privacy of people, records, sources and pictures decided.

People who are not public (`privacy.classify`) leave only a label. What else could tell about them is decided here for
the whole database, also for people outside `root`:

- a record is HIDDEN when one of its personas is (or is proposed to be) such a person, when a fact or a parent link of
  theirs stands on it, or when it is what a living (or unknown) relative told: only where to find it is exported;
- a couple whose unknown partner may be living (`withheld_partner`) counts as one with such a partner;
- a record is TITLE_ONLY when it can tell the cause of death of a person of the last hundred years: their death or
  burial stands on it, they are its deceased, or it is their obituary, gravestone or entry in a casualty list;
- a picture is hidden when it belongs to such a person or record or was cut out of such a picture, or when a hidden
  picture was cut out of it (its other cuttings stay);
- a source that a living (or unknown) relative told or a private person holds, and one with a hidden record that is not
  a collection about many people, is among `named_sources`: its title, author, link and note may name them, so they are
  replaced; in the same way the name of a private holder.

A fact with a private or confidential restriction is not in `facts` at all, and what would tell it is hidden too
(`restricted`). It still counts for the privacy of the person.

With `living` only the people with `privacy = hide` are private.
"""

from collections.abc import Container, Iterator, Mapping, Set
from dataclasses import dataclass
from enum import Enum, auto
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.options import ExportOptions
from rodokmen.exchange.export.privacy import (
    ExportPrivacy,
    classify,
    estimate_births,
    is_open_born,
)
from rodokmen.exchange.export.restricted import Restricted, is_of_death, restricted_facts
from rodokmen.exchange.export.withheld import NameFinder, full_names, spellings
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile, Place
from rodokmen.model.conclusions import (
    AttributeFact,
    Couple,
    EventFact,
    Identification,
    NameFact,
    ParentChild,
    Person,
)
from rodokmen.model.enums import (
    SINGLE_FACTS,
    Certainty,
    DetailKind,
    FactKind,
    IdentificationState,
    NameKind,
    ParentKind,
    PrivacyOverride,
    RepositoryKind,
    SourceKind,
)
from rodokmen.model.family import Note
from rodokmen.model.ids import (
    EntityId,
    FactId,
    MediaId,
    PersonaId,
    PersonId,
    PlaceId,
    RecordId,
    RelationshipId,
    RepositoryId,
    SourceId,
)
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, Record, Repository, Source
from rodokmen.queries.facts import AnyFact, best_fact
from rodokmen.rules.privacy import LivingLimits, is_late, is_recent, known_birth, unknown_partner_may_live
from rodokmen.storage.store import Store

LABELS: Final[Mapping[ExportPrivacy, str]] = {
    ExportPrivacy.LIVING: "Žijící osoba",
    ExportPrivacy.PROTECTED: "Chráněná osoba",
}
_TOLD_BY_FAMILY: Final = (SourceKind.FAMILY_STORY, SourceKind.FAMILY_TREE)
_COLLECTIONS: Final = (  # about many people: the title names none of them
    SourceKind.PARISH_REGISTER,
    SourceKind.PARISH_REGISTER_DUPLICATE,
    SourceKind.INDEX,
    SourceKind.CENSUS,
    SourceKind.LAND_RECORD,
    SourceKind.BOOK,
    SourceKind.NEWSPAPER,
    SourceKind.CASUALTY_LIST,
    SourceKind.ARCHIVAL_FOND,
    SourceKind.ORPHAN_BOOK,
    SourceKind.DOMICILE_RECORD,
    SourceKind.CONSCRIPTION,
)  # a military record and a police registration are sheets of one person: they stay out
_RELATIONSHIP: Final = "vztah"
_RESTRICTED: Final = "neuvedený údaj"
_NAMED_SOURCE: Final = "soukromý pramen"
_NAMED_REPOSITORY: Final = "soukromá sbírka"
_DEATHS: Final = (FactKind.DEATH, FactKind.BURIAL)


class RecordAccess(Enum):
    OPEN = auto()
    TITLE_ONLY = auto()  # no picture, transcript, summary and note
    HIDDEN = auto()  # nor title, date and link


@dataclass(frozen=True)
class ExportData:
    persons: tuple[Person, ...]  # to export, by ID
    privacy: Mapping[PersonId, ExportPrivacy]  # everyone in the database, like the rest below
    living: Set[PersonId]  # who may be living, also when the export has their data (`living` of the options)
    recent: Set[PersonId]
    facts: Mapping[PersonId, tuple[AnyFact, ...]]  # without the disproved and the withheld ones, by ID
    restricted: Restricted
    preferred: Set[FactId]  # the one to show of every kind with a single value, also where nobody marked it
    identified: Mapping[PersonId, tuple[Identification, ...]]  # accepted, by ID
    notes: Mapping[PersonId, tuple[Note, ...]]  # that may be public, by ID
    notes_skipped: Mapping[PersonId, int]
    everyone: Mapping[PersonId, Person]
    personas: Mapping[PersonaId, Persona]
    records: Mapping[RecordId, Record]
    sources: Mapping[SourceId, Source]
    repositories: Mapping[RepositoryId, Repository]
    places: Mapping[PlaceId, Place]
    media: Mapping[MediaId, MediaFile]
    labels: Mapping[EntityId, str]  # what a mark to something hidden says instead
    named_sources: Set[SourceId]
    named_repositories: Set[RepositoryId]
    title_only: Set[RecordId]
    hidden_media: Set[MediaId]
    redirects: Mapping[EntityId, tuple[EntityId, ...]]
    withheld_partner: Set[RelationshipId]  # couples with one partner whose other one may be living
    withheld_names: NameFinder  # of private people and of the withheld partners

    def label(self, id: EntityId) -> str | None:
        """What a mark to `id` says instead of any name; None when it may be named. A masked source is not among
        `labels`: a note about it may still be exported."""
        if id in self.named_sources:
            return _NAMED_SOURCE
        return _NAMED_REPOSITORY if id in self.named_repositories else self.labels.get(id)

    def is_public(self, person: PersonId) -> bool:
        return self.privacy[person] is ExportPrivacy.PUBLIC

    def access(self, record: RecordId) -> RecordAccess:
        if record in self.labels:
            return RecordAccess.HIDDEN
        return RecordAccess.TITLE_ONLY if record in self.title_only else RecordAccess.OPEN

    def current(self, id: EntityId) -> tuple[EntityId, ...]:
        return _current(id, self.redirects)

    def birth_name(self, person: PersonId) -> NameFact | None:
        """The one to show; a person has one birth name."""
        return next((f for f in self.names(person) if f.value.name.kind is NameKind.BIRTH), None)

    def names(self, person: PersonId) -> tuple[NameFact, ...]:
        """Names that hold and say something, the birth name to show first."""
        names = [f for f in self.of_kind(person, FactKind.NAME) if isinstance(f, NameFact)]
        return tuple(f for f in names if f.value.name.given or f.value.name.surname)

    def held(self, person: PersonId, kind: FactKind) -> tuple[AnyFact, ...]:
        """Facts of `kind` that hold, by ID."""
        return tuple(f for f in self.facts.get(person, ()) if f.kind is kind and not f.negated)

    def of_kind(self, person: PersonId, kind: FactKind) -> tuple[AnyFact, ...]:
        """Facts of `kind` that hold, the one to show first."""
        return tuple(sorted(self.held(person, kind), key=lambda f: (f.id not in self.preferred, not f.preferred)))


def load(store: Store, opts: ExportOptions, *, born_from: int) -> ExportData:
    everyone = {p.id: p for p in _all(store, EntityKind.PERSON, Person)}
    facts: dict[PersonId, list[AnyFact]] = {}
    for e in store.iter(EntityKind.FACT):
        if isinstance(e, NameFact | EventFact | AttributeFact):
            facts.setdefault(e.person, []).append(e)
    all_links = list(_all(store, EntityKind.PARENT_CHILD, ParentChild))
    links = [x for x in all_links if x.certainty is not Certainty.DISPROVED]
    all_identifications = list(_all(store, EntityKind.IDENTIFICATION, Identification))
    identifications = [x for x in all_identifications if x.state is not IdentificationState.REJECTED]
    redirects: dict[EntityId, tuple[EntityId, ...]] = {r.old: r.new for r in store.redirects()}
    selected = everyone if opts.root is None else _ancestors(opts.root, everyone, links, redirects)
    privacy, recent, births = _privacy(everyone, facts, links, opts, born_from)
    usual = _privacy(everyone, facts, links, evolve(opts, living=False), born_from)[0] if opts.living else privacy

    personas = {p.id: p for p in _all(store, EntityKind.PERSONA, Persona)}
    records = {r.id: r for r in _all(store, EntityKind.RECORD, Record)}
    found_in: dict[PersonId, list[tuple[Persona, Record]]] = {}
    for x in identifications:
        found_in.setdefault(x.person, []).append((personas[x.persona], records[personas[x.persona].record]))
    restricted = Restricted() if opts.restricted else restricted_facts(everyone, facts, found_in)
    shown = {**everyone, **restricted.renamed}
    open_facts = {p: [f for f in theirs if f.id not in restricted.facts] for p, theirs in facts.items()}

    sources = {s.id: s for s in _all(store, EntityKind.SOURCE, Source)}
    repositories = {r.id: r for r in _all(store, EntityKind.REPOSITORY, Repository)}
    media = {m.id: m for m in _all(store, EntityKind.MEDIA, MediaFile)}

    private = {p for p, c in privacy.items() if c is not ExportPrivacy.PUBLIC}
    held = {r.id for r in repositories.values() if r.person in private}
    told = {s.id for s in sources.values() if s.informant in private}
    named_repositories = set(held)
    if not opts.living:  # nobody says whose they are, so perhaps a living person's
        named_repositories |= {r.id for r in repositories.values() if _is_unclaimed(r)}
        told |= {s.id for s in sources.values() if s.kind in _TOLD_BY_FAMILY and s.informant is None}
    named_sources = told | {s.id for s in sources.values() if s.repository in held}
    labels: dict[EntityId, str] = dict.fromkeys(restricted.facts, _RESTRICTED)
    labels.update(dict.fromkeys(restricted.records, "zápis"))
    labels.update((p, LABELS[privacy[p]]) for p in private)
    labels.update((x.id, "přiřazení osoby") for x in all_identifications if x.person in private)
    for persona_of in identifications:
        if persona_of.person in private:
            labels[persona_of.persona] = labels[persona_of.person]
            labels[personas[persona_of.persona].record] = "zápis"
    for person in private:
        for fact in facts.get(person, ()):
            labels[fact.id] = labels[person]
            labels.update((e.record, "zápis") for e in fact.evidence if isinstance(e, EvidenceRef))
    for link in all_links:
        if link.parent in private or link.child in private:
            labels[link.id] = _RELATIONSHIP
            labels.update((e.record, "zápis") for e in link.evidence)
    couples = {c.id: c for c in _all(store, EntityKind.COUPLE, Couple)}
    young = {p for p, year in births.items() if is_late(year, LivingLimits(born_from, opts.today))}
    withheld_partner = {
        i
        for i, c in couples.items()
        if not opts.living and unknown_partner_may_live(c, late=c.partners[0] in recent | young, today=opts.today)
    }
    for couple in couples.values():
        if couple.id in withheld_partner or any(p in private for p in couple.partners):
            labels[couple.id] = _RELATIONSHIP
            labels.update((r, "zápis") for r in _records_of(couple))
    labels.update((r.id, "zápis") for r in records.values() if r.source in told)
    labels.update((r, "zápis") for r in _notes_on(records, labels))
    named_sources |= {r.source for r in records.values() if r.id in labels and _names_people(sources[r.source])}
    title_only = _deaths(identifications, personas, records, facts, recent)
    title_only |= _notes_on(records, title_only)
    hidden_media = _hidden_media(media, [everyone[p] for p in private], records, {*labels, *title_only})
    labels.update((m, "obrázek") for m in hidden_media)

    notes, skipped = _notes(store, labels, recent)
    return ExportData(
        persons=tuple(p for p in shown.values() if p.id in selected),
        privacy=privacy,
        living={p for p, c in usual.items() if c is ExportPrivacy.LIVING},
        recent=recent,
        facts={p: tuple(f for f in fs if f.certainty is not Certainty.DISPROVED) for p, fs in open_facts.items()},
        restricted=restricted,
        preferred=_preferred(store, open_facts),
        identified=_accepted(identifications),
        notes=notes,
        notes_skipped=skipped,
        everyone=shown,
        personas=personas,
        records=records,
        sources=sources,
        repositories=repositories,
        places={p.id: p for p in _all(store, EntityKind.PLACE, Place)},
        media=media,
        labels=labels,
        named_sources=named_sources,
        named_repositories=named_repositories,
        title_only=title_only,
        hidden_media=hidden_media,
        redirects=redirects,
        withheld_partner=withheld_partner,
        withheld_names=NameFinder(
            [
                *full_names([everyone[p] for p in private], facts),
                *restricted.names,
                *(n for i in withheld_partner if (name := couples[i].partner_name) for n in spellings(name)),
            ]
        ),
    )


def _all[E: Entity](store: Store, kind: EntityKind, cls: type[E]) -> Iterator[E]:
    return (e for e in store.iter(kind) if isinstance(e, cls))


def _current(id: EntityId, redirects: Mapping[EntityId, tuple[EntityId, ...]]) -> tuple[EntityId, ...]:
    """The IDs `id` stands for now: itself, or what it was merged into or split to (a cycle ends)."""
    found: dict[EntityId, None] = {}
    seen: set[EntityId] = set()
    pending = [id]
    while pending:
        this = pending.pop(0)
        if this in seen:
            continue
        seen.add(this)
        if this in redirects:
            pending.extend(redirects[this])
        else:
            found[this] = None
    return tuple(found)


def _ancestors(
    root: PersonId,
    everyone: Mapping[PersonId, Person],
    links: list[ParentChild],
    redirects: Mapping[EntityId, tuple[EntityId, ...]],
) -> Set[PersonId]:
    """`root` and the ancestors along preferred biological parents (the line of the Kekulé numbers)."""
    now = [i for i in _current(root, redirects) if isinstance(i, PersonId) and i in everyone]
    if len(now) != 1:
        raise RodokmenError("not_found", f"Osoba {root} v databázi není.", hint="zkontroluj --root")
    parents_of: dict[PersonId, list[PersonId]] = {}
    for link in links:
        if link.kind is ParentKind.BIOLOGICAL and link.preferred:
            parents_of.setdefault(link.child, []).append(link.parent)
    found = set(now)
    while now:
        above = [parent for parent in parents_of.get(now.pop(), ()) if parent not in found]
        found.update(above)
        now.extend(above)
    return found


def _privacy(
    everyone: Mapping[PersonId, Person],
    facts: Mapping[PersonId, list[AnyFact]],
    links: list[ParentChild],
    opts: ExportOptions,
    born_from: int,
) -> tuple[Mapping[PersonId, ExportPrivacy], Set[PersonId], Mapping[PersonId, int]]:
    """The class of everyone, who is recent, and the known or estimated years of birth (the last two empty with
    `living`)."""
    if opts.living:
        chosen = {p for p, person in everyone.items() if person.privacy is PrivacyOverride.HIDE}
        return {p: ExportPrivacy.LIVING if p in chosen else ExportPrivacy.PUBLIC for p in everyone}, set(), {}
    born = {p: year for p in everyone if (year := known_birth(facts.get(p, ()))) is not None}
    open_born = {p for p, person in everyone.items() if is_open_born(person, facts.get(p, ()))}
    biological = [x for x in links if x.kind is ParentKind.BIOLOGICAL]
    # a doubtful child can only make an estimate later; who has none by the preferred links alone stays undated
    sure = estimate_births(born, [(x.parent, x.child) for x in biological if x.preferred], open_born=open_born)
    latest = estimate_births(born, [(x.parent, x.child) for x in biological], open_born=open_born)
    estimates = {p: year for p, year in latest.items() if p in sure}
    privacy = {
        p: classify(person, facts.get(p, ()), today=opts.today, born_from=born_from, estimated_birth=estimates.get(p))
        for p, person in everyone.items()
    }
    recent = {p for p in everyone if is_recent(facts.get(p, ()), today=opts.today, estimated_birth=estimates.get(p))}
    return privacy, recent, {**estimates, **born}


def _records_of(couple: Couple) -> Iterator[RecordId]:
    for evidence in (couple.evidence, *(event.evidence for event in couple.events)):
        yield from (e.record for e in evidence)


def _is_unclaimed(repository: Repository) -> bool:
    return repository.kind is RepositoryKind.PRIVATE and repository.person is None


def _names_people(source: Source) -> bool:
    return source.kind not in _COLLECTIONS


def _deaths(
    identifications: list[Identification],
    personas: Mapping[PersonaId, Persona],
    records: Mapping[RecordId, Record],
    facts: Mapping[PersonId, list[AnyFact]],
    recent: Set[PersonId],
) -> Set[RecordId]:
    """Records that can tell the cause of death of a recent person."""
    deaths = [
        f for p in recent for f in facts.get(p, ()) if f.kind in _DEATHS and f.certainty is not Certainty.DISPROVED
    ]
    found = {e.record for f in deaths for e in f.evidence if isinstance(e, EvidenceRef)}
    for x in identifications:
        if x.person not in recent:
            continue
        persona = personas[x.persona]
        tells = any(d.kind is DetailKind.CAUSE_OF_DEATH for d in persona.details)
        if tells or is_of_death(persona, records[persona.record]):
            found.add(persona.record)
    return found


def _notes_on(records: Mapping[RecordId, Record], closed: Container[object]) -> Set[RecordId]:
    """Notes in the margin of a closed record, also of another such note: closed like it."""
    found: set[RecordId] = set()
    grew = True
    while grew:
        more = {
            r.id
            for r in records.values()
            if r.annotates is not None and (r.annotates in closed or r.annotates in found)
        }
        grew = not more <= found
        found |= more
    return found


def _hidden_media(
    media: Mapping[MediaId, MediaFile],
    private: list[Person],
    records: Mapping[RecordId, Record],
    closed: Set[EntityId],
) -> Set[MediaId]:
    pending = [m for p in private for m in p.media] + [
        m for r in closed if isinstance(r, RecordId) for m in records[r].media
    ]
    cuttings: dict[MediaId, list[MediaId]] = {}
    for file in media.values():
        if file.derived_from is not None:
            cuttings.setdefault(file.derived_from, []).append(file.id)
    hidden: set[MediaId] = set()
    while pending:
        this = pending.pop()
        if this not in hidden:
            hidden.add(this)
            pending.extend(cuttings.get(this, ()))
    for this in tuple(hidden):  # what they were cut out of, without its other cuttings
        origin = media[this].derived_from
        while origin is not None and origin not in hidden:
            hidden.add(origin)
            origin = media[origin].derived_from
    return hidden


def _preferred(store: Store, facts: Mapping[PersonId, list[AnyFact]]) -> Set[FactId]:
    """`best_fact` for every single-valued kind; the database is asked only where nothing is marked."""
    groups: dict[tuple[PersonId, FactKind, NameKind | None], list[AnyFact]] = {}
    for person, theirs in facts.items():
        for f in theirs:
            name_kind = f.value.name.kind if isinstance(f, NameFact) else None
            if f.negated or f.certainty is Certainty.DISPROVED:
                continue
            if f.kind in SINGLE_FACTS or name_kind is NameKind.BIRTH:
                groups.setdefault((person, f.kind, name_kind), []).append(f)
    found: set[FactId] = set()
    for group in groups.values():
        marked = [f for f in group if f.preferred]
        clear = marked[0] if len(marked) == 1 else group[0] if len(group) == 1 else None
        best = clear or best_fact(store, group)
        if best is not None:
            found.add(best.id)
    return found


def _accepted(identifications: list[Identification]) -> Mapping[PersonId, tuple[Identification, ...]]:
    found: dict[PersonId, tuple[Identification, ...]] = {}
    for x in identifications:
        if x.state is IdentificationState.ACCEPTED:
            found[x.person] = (*found.get(x.person, ()), x)
    return found


def _notes(
    store: Store, labels: Mapping[EntityId, str], recent: Set[PersonId]
) -> tuple[Mapping[PersonId, tuple[Note, ...]], Mapping[PersonId, int]]:
    """Public notes about people; one that is also about somebody private or recent is only counted."""
    notes: dict[PersonId, tuple[Note, ...]] = {}
    skipped: dict[PersonId, int] = {}
    for note in _all(store, EntityKind.NOTE, Note):
        if not note.public:
            continue
        people = [i for i in note.about if isinstance(i, PersonId)]
        closed = any(i in labels for i in note.about) or any(p in recent for p in people)
        for person in people:
            if closed:
                skipped[person] = skipped.get(person, 0) + 1
            else:
                notes[person] = (*notes.get(person, ()), note)
    return notes, skipped
