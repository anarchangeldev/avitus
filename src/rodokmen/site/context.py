"""What every part of the website is composed from: the database read once, who is living, and the links to people.

The edition is decided here: a part asks `link`, `facts`, `has_page`… and gets only what its edition may say. A fact
that is disproved, negated or restricted is not in `facts` at all, so nothing (years, names, the map) is made of it.
What would tell a restricted one (`restricted`) is not here either: other facts, the shown name, records, pictures.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from functools import cached_property
from typing import Final

from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.restricted import Restricted, restricted_facts
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile, Place, Surname
from rodokmen.model.conclusions import (
    AttributeFact,
    Couple,
    EventFact,
    Identification,
    NameFact,
    ParentChild,
    Person,
)
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import (
    Certainty,
    FactKind,
    IdentificationState,
    NoteKind,
    ParentKind,
    RecordKind,
    Restriction,
    Sex,
)
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import (
    ArticleId,
    EntityId,
    LeadId,
    MediaId,
    PersonaId,
    PersonId,
    PlaceId,
    RecordId,
    RelationshipId,
    SurnameId,
    parse_id,
)
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.research import Lead, Reasoning, Search
from rodokmen.model.sources import Persona, Record
from rodokmen.model.text import mark_targets
from rodokmen.model.values import PlaceRef
from rodokmen.project import Project
from rodokmen.queries.calendar import HistoricEvent, calendar_of
from rodokmen.queries.facts import AnyFact, best_fact, shown_name, years_text
from rodokmen.queries.house_places import VillageHouse, buildings
from rodokmen.queries.kinship import KinGraph
from rodokmen.queries.lineage import kekule
from rodokmen.rules.living_names import NameWatch
from rodokmen.rules.name_claims import Claims, NameOwners
from rodokmen.rules.name_forms import fold
from rodokmen.rules.name_text import without_marks
from rodokmen.rules.old_people import Age, Entities, Named, everybody
from rodokmen.rules.privacy import is_withheld
from rodokmen.rules.warnings.base import ReadOnce
from rodokmen.rules.withheld_media import with_cuttings
from rodokmen.site.exceptions import load_exceptions
from rodokmen.site.model import ANONYMOUS, Edition, Html, PersonLink, SiteProblem
from rodokmen.storage.layout import id_key
from rodokmen.storage.store import Store

FIRST_LINE: Final = 8  # Ahnentafel numbers 8–15, the third generation, head the family lines
_TREE_RECORDS: Final = (RecordKind.FAMILY_TREE_PERSON, RecordKind.FAMILY_TREE_FAMILY)
_LIFE: Final = (FactKind.BIRTH, FactKind.BAPTISM, FactKind.DEATH)
_OPEN_OR_WRONG: Final = (IdentificationState.PROPOSED, IdentificationState.REJECTED)
_MAY_BE: Final = (IdentificationState.ACCEPTED, IdentificationState.PROPOSED)
_LAST: Final = (1, 0, 0, 0)  # the `sort_key` of a date nobody knows


class SiteContext:
    """The state of the database at the time of the first read; for one edition and one release."""

    def __init__(
        self, store: Store, project: Project, edition: Edition, today: date, *, confidential: bool = False
    ) -> None:
        """`confidential` is for the confidential part alone: of what is restricted it leaves out only `privacy`, and
        the records of the living are as any other."""
        self.store: Final = ReadOnce(project, store.conn)
        self.project: Final = project
        self.config: Final = project.config
        self.edition: Final = edition
        self.full: Final = edition is Edition.VSE
        self.today: Final = today
        self.confidential: Final = confidential
        self.watch: Final = NameWatch.of(self.store, project.config, today=today)
        self.exceptions: Final = load_exceptions(project.root)
        self.problems: Final[list[SiteProblem]] = []  # any of them stops the release
        self.review: Final[list[SiteProblem]] = []  # for a reader to look at; they stop nothing
        self.checked: Final[set[tuple[str, str, str]]] = set()  # texts already searched, see `site.texts`
        self.namesakes: Final[set[tuple[str, str, str]]] = set()  # with an exception for the name of somebody dead
        self.excused: Final[set[tuple[str, str, str]]] = set()  # of them those let through though they show a detail
        self.rendered: Final[dict[tuple[str, str, str, bool], Html]] = {}

    def all[E: Entity](self, kind: EntityKind, cls: type[E]) -> list[E]:
        """In ID order."""
        rows = self.store.conn.execute("select distinct id from entity where kind = ?", (kind.value,)).fetchall()
        found = (self.store.get(parse_id(str(row[0]))) for row in sorted(rows, key=lambda r: id_key(str(r[0]))))
        return [e for e in found if isinstance(e, cls)]

    def problem(self, rule: str, entity: str, field: str, message: str, hint: str) -> None:
        found = SiteProblem(rule=rule, entity=entity, field=field, message=message, hint=hint)
        if found not in self.problems:
            self.problems.append(found)

    def to_review(self, rule: str, entity: str, field: str, message: str, hint: str) -> None:
        found = SiteProblem(rule=rule, entity=entity, field=field, message=message, hint=hint)
        if found not in self.review:
            self.review.append(found)

    @cached_property
    def calendar(self) -> tuple[HistoricEvent, ...]:
        return calendar_of(self.project.root)

    # ---------------------------------------------------------------- people

    @cached_property
    def _owners(self) -> NameOwners:
        return NameOwners(self._named)

    def is_old(self, id: PersonId) -> bool:
        """Surely born long ago (`rules.old_people`)."""
        return id in self._old

    @cached_property
    def _old(self) -> frozenset[str]:
        return frozenset(who.id for who in self._named if who.age is Age.OLD)

    @cached_property
    def _named(self) -> tuple[Named, ...]:
        entities = Entities(
            self.all(EntityKind.PERSON, Person),
            [f for kind in (NameFact, EventFact, AttributeFact) for f in self.all(EntityKind.FACT, kind)],
            self.all(EntityKind.COUPLE, Couple),
            self.all(EntityKind.PARENT_CHILD, ParentChild),
            self.all(EntityKind.IDENTIFICATION, Identification),
            self.all(EntityKind.PERSONA, Persona),
            self.all(EntityKind.RECORD, Record),
        )
        return everybody(entities, self.watch.private, self.today)

    def claims(self, text: str) -> Claims:
        """Which names in `text`, outside its marks, are of somebody born long ago."""
        return self._owners.claims(without_marks(text)[0])

    @cached_property
    def root(self) -> PersonId:
        root = self.config.root_person
        if root is None or root not in self.persons:
            raise RodokmenError(
                "no_root_person", "Web potřebuje hlavní osobu.", "nastav ji: rodokmen setup --root os-0001"
            )
        return root

    @cached_property
    def persons(self) -> dict[PersonId, Person]:
        """Without a shown name that a restricted fact is to keep secret."""
        return {**self._everybody, **self.restricted.renamed}

    @cached_property
    def _everybody(self) -> dict[PersonId, Person]:
        return {p.id: p for p in self.all(EntityKind.PERSON, Person)}

    @cached_property
    def shown(self) -> tuple[PersonId, ...]:
        """Who has a page."""
        return tuple(id for id in self.persons if self.has_card(id))

    def has_card(self, id: PersonId) -> bool:
        return id in self.persons and (self.full or not self.is_living(id))

    def is_living(self, id: PersonId) -> bool:
        """Or may be: the one rule is `rules.privacy.is_private`."""
        return id in self.watch.private

    def name(self, id: PersonId) -> str:
        """The real one, whatever the edition: `link` is what may be shown."""
        names = [f for f in self.facts(id) if isinstance(f, NameFact)]
        return shown_name(self.store, self.persons[id], names)

    def surname_unknown(self, id: PersonId) -> bool:
        """Whether `name` is a given name alone: „Marie“, not „Steiner“."""
        given = {f.value.name.given for f in self.facts(id) if isinstance(f, NameFact) and not f.value.name.surname}
        return self.name(id) in given

    def years(self, id: PersonId) -> str:
        if self.is_living(id):
            return ""
        return years_text(self.fact(id, FactKind.BIRTH), self.fact(id, FactKind.DEATH))

    def link(self, id: PersonId) -> PersonLink:
        living = self.is_living(id)
        if living and not self.full:
            return PersonLink(id=None, name=ANONYMOUS, living=True)
        return PersonLink(id=id, name=self.name(id), years=self.years(id), living=living)

    def links(self, ids: Iterable[PersonId]) -> tuple[PersonLink, ...]:
        """Each once; in the overview all the living are one link."""
        return tuple(dict.fromkeys(self.link(id) for id in ids))

    def now(self, id: EntityId) -> tuple[EntityId, ...]:
        """What the ID means today: itself, or the ones it was merged or split into."""
        found: list[EntityId] = []
        queue = [id]
        for old in queue:  # grows while walked
            if self._exists(old):
                found.append(old)
            else:
                queue += [new for new in self._redirects.get(old, ()) if new not in queue]
        return tuple(found)

    def named_in(self, text: str) -> tuple[PersonId, ...]:
        """The people the marks of the text name, each once."""
        ids = (new for id in mark_targets(text) for new in self.now(id))
        return tuple(dict.fromkeys(id for id in ids if isinstance(id, PersonId)))

    @cached_property
    def _redirects(self) -> dict[EntityId, tuple[EntityId, ...]]:
        return {r.old: r.new for r in self.store.redirects()}

    def _exists(self, id: EntityId) -> bool:
        return self.store.conn.execute("select 1 from entity where id = ?", (id,)).fetchone() is not None

    # ---------------------------------------------------------------- facts

    @cached_property
    def _facts(self) -> dict[PersonId, list[AnyFact]]:
        def may_be_shown(fact: AnyFact) -> bool:
            wrong = fact.negated or fact.certainty is Certainty.DISPROVED
            return not wrong and fact.id not in self.restricted.facts

        return {who: [f for f in facts if may_be_shown(f)] for who, facts in self._all_facts.items()}

    @cached_property
    def _all_facts(self) -> dict[PersonId, list[AnyFact]]:
        found: dict[PersonId, list[AnyFact]] = defaultdict(list)
        for id in self.store.conn.execute("select distinct id from fact").fetchall():
            fact = self.store.get(parse_id(str(id[0])))
            assert isinstance(fact, NameFact | EventFact | AttributeFact)
            if fact.restriction is not None and not self._is_withheld(fact):
                fact = evolve(fact, restriction=None)  # so that `restricted_facts` lets it be
            found[fact.person].append(fact)
        return {who: sorted(facts, key=lambda f: id_key(f.id)) for who, facts in found.items()}

    def _is_withheld(self, entity: AnyFact | MediaFile | Note) -> bool:
        return entity.restriction is Restriction.PRIVACY if self.confidential else is_withheld(entity)

    @cached_property
    def restricted(self) -> Restricted:
        """The restricted facts and what else would tell them, as in an export."""
        records = {r.id: r for r in self.all(EntityKind.RECORD, Record)}
        found_in: dict[PersonId, list[tuple[Persona, Record]]] = defaultdict(list)
        for persona in self._all_personas:
            for state in _MAY_BE:
                for i in self._identified[state].get(persona.id, ()):
                    found_in[i.person].append((persona, records[persona.record]))
        return restricted_facts(self._everybody, self._all_facts, found_in)

    def facts(self, person: PersonId) -> tuple[AnyFact, ...]:
        """Those that may be on a website, in ID order."""
        return tuple(self._facts.get(person, ()))

    def fact(self, person: PersonId, kind: FactKind) -> AnyFact | None:
        return best_fact(self.store, [f for f in self.facts(person) if f.kind is kind])

    def documented(self, person: PersonId) -> bool:
        """By the birth, baptism or death."""
        return any(f.kind in _LIFE and f.certainty is Certainty.DOCUMENTED for f in self.facts(person))

    def certainty(self, person: PersonId) -> Certainty:
        """How sure we are of the person: documented by any fact of `_LIFE`, else as the first of them."""
        if self.documented(person):
            return Certainty.DOCUMENTED
        known = (self.fact(person, kind) for kind in (*_LIFE, FactKind.NAME))
        return next((f.certainty for f in known if f is not None), Certainty.FAMILY)

    def born(self, person: PersonId) -> tuple[int, int, int, int]:
        """To sort by; the unknown last."""
        fact = self.fact(person, FactKind.BIRTH) or self.fact(person, FactKind.BAPTISM)
        return date_key(fact.value.date) if isinstance(fact, EventFact) else _LAST

    # ---------------------------------------------------------------- family

    @cached_property
    def kin(self) -> KinGraph:
        return KinGraph.of(self.store)

    @cached_property
    def parent_links(self) -> dict[PersonId, tuple[ParentChild, ...]]:
        """By the child, the disproved ones left out."""
        found: dict[PersonId, list[ParentChild]] = defaultdict(list)
        for link in self.all(EntityKind.PARENT_CHILD, ParentChild):
            if link.certainty is not Certainty.DISPROVED:
                found[link.child].append(link)
        return {child: tuple(links) for child, links in found.items()}

    def own_parents(self, child: PersonId) -> tuple[ParentChild, ...]:
        return tuple(x for x in self.parent_links.get(child, ()) if is_own_parent(x))

    def parents(self, child: PersonId) -> tuple[PersonId | None, PersonId | None]:
        """The father and the mother; a parent of unknown sex takes the free place."""
        ids = [x.parent for x in self.own_parents(child)]
        father = next((p for p in ids if self.persons[p].sex is Sex.M), None)
        mother = next((p for p in ids if self.persons[p].sex is Sex.F), None)
        for other in (p for p in ids if self.persons[p].sex is Sex.U):
            if father is None:
                father = other
            elif mother is None:
                mother = other
        return father, mother

    @cached_property
    def children(self) -> dict[PersonId, tuple[PersonId, ...]]:
        """By the parent, in the order of `by_age`."""
        found: dict[PersonId, list[PersonId]] = defaultdict(list)
        for child in self.parent_links:
            for link in self.own_parents(child):
                found[link.parent].append(child)
        return {parent: tuple(self.by_age(children)) for parent, children in found.items()}

    def by_age(self, ids: Iterable[PersonId]) -> list[PersonId]:
        """The oldest first; then the living, by name: their place among the others would say how old they are."""
        return sorted(ids, key=self.age_key)

    def age_key(self, id: PersonId) -> tuple[object, ...]:
        if self.is_living(id):
            return True, fold(self.name(id)), id_key(id)
        return False, self.born(id), id_key(id)

    @cached_property
    def couples(self) -> tuple[Couple, ...]:
        return tuple(c for c in self.all(EntityKind.COUPLE, Couple) if c.certainty is not Certainty.DISPROVED)

    @cached_property
    def family_ids(self) -> frozenset[RelationshipId]:
        """The families with a page: in the overview not those of only living partners."""
        return frozenset(c.id for c in self.couples if self.full or any(not self.is_living(p) for p in c.partners))

    @cached_property
    def numbers(self) -> dict[PersonId, tuple[int, ...]]:
        """Where a person stands in the pedigree of the root (Ahnentafel)."""
        return kekule(self.store, self.root)

    @cached_property
    def surnames(self) -> dict[SurnameId, Surname]:
        return {s.id: s for s in self.all(EntityKind.SURNAME, Surname)}

    @cached_property
    def line_heads(self) -> dict[PersonId, SurnameId]:
        """The lines with a page, by the ancestor they are named by."""
        found = {s.family: s.id for s in self.surnames.values() if s.family is not None and s.family in self.persons}
        return {head: id for head, id in found.items() if self.full or not self.is_living(head)}

    @cached_property
    def _pedigree(self) -> dict[int, PersonId]:
        return {n: who for who, numbers in self.numbers.items() for n in numbers}

    def line_at(self, number: int) -> SurnameId | None:
        """The line of a place in the pedigree of the root, from the third generation up."""
        if number < FIRST_LINE:
            return None
        head = self._pedigree.get(number >> (number.bit_length() - FIRST_LINE.bit_length()))
        return self.line_heads.get(head) if head is not None else None

    def line_of(self, person: PersonId) -> SurnameId | None:
        numbers = self.numbers.get(person)
        return self.line_at(numbers[0]) if numbers else None

    # ---------------------------------------------------------------- records, pictures, texts, research

    @cached_property
    def personas(self) -> tuple[Persona, ...]:
        return tuple(p for p in self._all_personas if p.record not in self.restricted.records)

    @cached_property
    def _all_personas(self) -> tuple[Persona, ...]:
        return tuple(self.all(EntityKind.PERSONA, Persona))

    @cached_property
    def _identified(self) -> dict[IdentificationState, dict[PersonaId, tuple[Identification, ...]]]:
        found: dict[IdentificationState, dict[PersonaId, tuple[Identification, ...]]] = defaultdict(dict)
        for i in self.all(EntityKind.IDENTIFICATION, Identification):
            found[i.state][i.persona] = (*found[i.state].get(i.persona, ()), i)
        return found

    def identified(self, persona: PersonaId) -> Identification | None:
        """The accepted one."""
        return next(iter(self._identified[IdentificationState.ACCEPTED].get(persona, ())), None)

    def considered(self, persona: PersonaId) -> tuple[Identification, ...]:
        """The proposed and the rejected ones, without those of the living."""
        found = (i for s in _OPEN_OR_WRONG for i in self._identified[s].get(persona, ()))
        return tuple(i for i in found if not self.is_living(i.person))

    def may_be_living(self, persona: PersonaId) -> bool:
        """Somebody proposed a living person, or it is one."""
        return any(self.is_living(i.person) for s in _MAY_BE for i in self._identified[s].get(persona, ()))

    @cached_property
    def record_persons(self) -> dict[RecordId, tuple[PersonId, ...]]:
        found: dict[RecordId, dict[PersonId, None]] = defaultdict(dict)
        for persona in self.personas:
            if (i := self.identified(persona.id)) is not None:
                found[persona.record][i.person] = None
        return {record: tuple(persons) for record, persons in found.items()}

    @cached_property
    def personas_of(self) -> dict[PersonId, tuple[Persona, ...]]:
        found: dict[PersonId, list[Persona]] = defaultdict(list)
        for persona in self.personas:
            if (i := self.identified(persona.id)) is not None:
                found[i.person].append(persona)
        return {person: tuple(personas) for person, personas in found.items()}

    @cached_property
    def _living_in_records(self) -> dict[RecordId, tuple[PersonId, ...]]:
        """Also those only somebody proposed."""
        found: dict[RecordId, dict[PersonId, None]] = defaultdict(dict)
        for persona in self._all_personas:
            for state in _MAY_BE:
                for i in self._identified[state].get(persona.id, ()):
                    if self.is_living(i.person):
                        found[persona.record][i.person] = None
        # a note in the margin is about the people of its record, also when it names none of them
        notes = [r for r in self.all(EntityKind.RECORD, Record) if r.annotates is not None]
        grew = True
        while grew:  # a note on a note
            grew = False
            for note in notes:
                above = found.get(note.annotates, {}) if note.annotates is not None else {}
                if not above.keys() <= found.get(note.id, {}).keys():
                    found[note.id] |= above
                    grew = True
        return {record: tuple(persons) for record, persons in found.items()}

    def is_private_record(self, id: RecordId) -> bool:
        """A living person is in it, or may be: only its picture may be shown."""
        return not self.confidential and id in self._living_in_records

    @cached_property
    def living_in_pictures(self) -> dict[MediaId, tuple[PersonId, ...]]:
        """On whose cards and in whose records a picture is."""
        found: dict[MediaId, dict[PersonId, None]] = defaultdict(dict)
        for person in self.persons.values():
            for id in person.media if self.is_living(person.id) else ():
                found[id][person.id] = None
        for record in self.records.values():
            for id in record.media:
                found[id] |= dict.fromkeys(self._living_in_records.get(record.id, ()))
        return {id: tuple(persons) for id, persons in found.items()}

    @cached_property
    def records(self) -> dict[RecordId, Record]:
        """Those of the research; the records of a foreign tree have no page, nor those of a restricted fact."""
        found = self.all(EntityKind.RECORD, Record)
        return {r.id: r for r in found if r.kind not in _TREE_RECORDS and r.id not in self.restricted.records}

    def record_order(self, record: Record) -> tuple[object, ...]:
        """By date; the date of a private record must not show even in the order, so it goes with the undated."""
        when = None if self.is_private_record(record.id) else record.date
        return date_key(when), id_key(record.id)

    def has_record_page(self, id: RecordId) -> bool:
        return self.full and id in self.records

    def media(self, ids: Iterable[MediaId]) -> tuple[MediaId, ...]:
        """Those that go on the website."""
        if not self.full:
            return ()
        files = (self.store.get_as(MediaFile, i) for i in ids if i not in self._withheld_media)
        return tuple(f.id for f in files if f.publish and not self.is_elsewhere(f))

    @cached_property
    def published(self) -> tuple[MediaId, ...]:
        """All that may go on the website, wherever they are."""
        files = self.all(EntityKind.MEDIA, MediaFile) if self.full else []
        return tuple(m.id for m in files if m.publish and m.id not in self._withheld_media)

    def is_elsewhere(self, file: MediaFile) -> bool:
        """A scan that is not in git and not on this computer: the website does without it."""
        return file.disk_only and not (self.project.root / file.path).exists()

    @cached_property
    def _withheld_media(self) -> frozenset[MediaId]:
        """With a restriction of their own or of a record, and what was cut out of them."""
        files = {m.id: m for m in self.all(EntityKind.MEDIA, MediaFile)}
        own = [m.id for m in files.values() if self._is_withheld(m)]
        of_records = [m for id in self.restricted.records for m in self.store.get_as(Record, id).media]
        return frozenset(with_cuttings(files, [*own, *of_records]))

    @cached_property
    def articles(self) -> dict[ArticleId, Article]:
        """The public ones, in their order."""
        found = [a for a in self.all(EntityKind.ARTICLE, Article) if a.public]
        return {a.id: a for a in sorted(found, key=lambda a: a.order)}

    @cached_property
    def notes(self) -> tuple[Note, ...]:
        found = self.all(EntityKind.NOTE, Note)
        return tuple(n for n in found if n.public and n.kind is not NoteKind.WORKING and not self._is_withheld(n))

    @cached_property
    def leads(self) -> dict[LeadId, Lead]:
        return {x.id: x for x in self.all(EntityKind.LEAD, Lead) if x.public}

    @cached_property
    def searches(self) -> tuple[Search, ...]:
        return tuple(self.all(EntityKind.SEARCH, Search))

    @cached_property
    def reasonings(self) -> tuple[Reasoning, ...]:
        return tuple(self.all(EntityKind.REASONING, Reasoning))

    # ---------------------------------------------------------------- places

    def place_name(self, ref: PlaceRef | None) -> str:
        """As it is called today, else in the words of the source."""
        if ref is None:
            return ""
        return self.place(ref.place).current_name if ref.place is not None else ref.original or ""

    def place_text(self, ref: PlaceRef | None) -> str:
        """„Testov č. 3“."""
        if ref is None:
            return ""
        parts = (self.place_name(ref), ref.house_text(), "(?)" if ref.uncertain else "")
        return ", ".join(p for p in (" ".join(p for p in parts if p), ref.sub_location) if p)

    def place(self, id: PlaceId) -> Place:
        return self.store.get_as(Place, id)

    @cached_property
    def buildings(self) -> dict[VillageHouse, Place]:
        return buildings(self.store)


def is_own_parent(link: ParentChild) -> bool:
    return link.kind is ParentKind.BIOLOGICAL and link.preferred


def date_key(value: GenDate | None) -> tuple[int, int, int, int]:
    return value.sort_key() if value is not None else _LAST


def date_text(value: GenDate | None) -> str:
    return format_cs(value) if value is not None else ""


def period_text(period: Period | None) -> str:
    if period is None:
        return ""
    start, end = date_text(period.start), date_text(period.end)
    if start and end:
        return start if start == end else f"{start}–{end}"
    return f"od {start}" if start else f"do {end}" if end else ""
