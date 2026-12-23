"""Our people against an imported family tree: who is new there, whom the new ones join, what changed, what to
watch out for (plan 7, decision 10; port of `diff_classify` of the old `ged_export.py`).

In the tree = the person has an accepted identification with a principal persona of a `family_tree_person` record
of the source that the last import still found (`state=current`).
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Set
from datetime import date, datetime
from itertools import pairwise
from typing import Final

from rodokmen import clock
from rodokmen.exchange.export.families import FamilyExport, families
from rodokmen.exchange.export.restricted import Restricted
from rodokmen.matching import (
    NEAR_BIRTH,
    PROPOSE_MIN,
    SAME_BIRTH,
    SAME_GIVEN,
    CandidateScore,
    ScoringCache,
    score_candidates,
)
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, Couple, EventFact, Identification, NameFact, ParentChild, Person
from rodokmen.model.dates import DateBounds, GenDate
from rodokmen.model.enums import (
    Certainty,
    DateQuality,
    DetailKind,
    FactKind,
    IdentificationState,
    ParentKind,
    PersonaRelKind,
    PersonaRole,
    RecordKind,
    RecordState,
    Sex,
)
from rodokmen.model.ids import FactId, PersonaId, PersonId, RecordId, SourceId, parse_id
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import ImportRun, Persona, Record, Source
from rodokmen.model.values import DateDetail, SexDetail
from rodokmen.queries.facts import candidate_facts
from rodokmen.rules.integrity import id_key
from rodokmen.storage.store import Store

type SimilarOf = Callable[[PersonId], tuple[PersonaId, ...]]
type _Parents = dict[str, dict[str, set[ParentKind]]]  # child -> parent -> kinds (one pair may have more links)

_CONFLICT_DATES: Final = ((FactKind.BIRTH, DetailKind.BIRTH_DATE), (FactKind.DEATH, DetailKind.DEATH_DATE))
_BY_BIRTH: Final = (ParentKind.BIOLOGICAL, ParentKind.PUTATIVE, ParentKind.UNKNOWN)
_NOT_BY_BIRTH: Final = (ParentKind.ADOPTIVE, ParentKind.FOSTER, ParentKind.STEP)
INEXACT_GAP_YEARS: Final = 5  # an about/calculated/estimated date conflicts only when further off than this
_NAMESAKE_GAP_YEARS: Final = 2  # the same for a namesake, when both dates are exact


class DiffConflict(Frozen):
    """A documented date of ours and the date of the tree that cannot both be true."""

    person: PersonId
    persona: PersonaId
    kind: FactKind  # birth or death
    ours: str  # both as written (`GenDate.original`)
    tree: str


class CandidateParent(Frozen):
    """A link to a parent that is not proved: putative, or not the preferred one."""

    child: PersonId
    parent: PersonId
    putative: bool  # else another candidate, which the file does not have when it is a biological one
    in_file: bool


class DiffClasses(Frozen):
    """The result of `classify_diff`; every sequence and mapping is in ID order.

    `in_tree` holds everybody who is in the tree with their tree personas (normally one; more = the tree has the
    person twice). `anchors` and `changed` are parts of it and may overlap: an anchor with news is in both.
    """

    in_tree: Mapping[PersonId, tuple[PersonaId, ...]]
    new: tuple[PersonId, ...]
    anchors: tuple[PersonId, ...]
    changed: tuple[PersonId, ...]
    counted_since: datetime | None  # the import `changed` is newer than; None = all counts, or a day was asked for
    occupied: Mapping[PersonId, PersonaId]
    maybe_occupied: Mapping[PersonId, PersonaId]
    similar: Mapping[PersonId, tuple[PersonaId, ...]]
    lost: Mapping[PersonId, tuple[PersonaId, ...]]
    conflicts: tuple[DiffConflict, ...]


def _nobody(_: PersonId) -> tuple[PersonaId, ...]:
    return ()


def classify_diff(
    store: Store,
    source: SourceId,
    persons: Set[PersonId],
    *,
    similar_of: SimilarOf = _nobody,
    export: FamilyExport | None = None,
    changed_since: date | None = None,
    restricted: Restricted | None = None,
) -> DiffClasses:
    """Sort `persons` (the exported people; nobody else appears in the result) against the tree `source`.

    - `in_tree`: see the module; the personas are what an anchor is exported from.
    - `new`: not in the tree, also when their record has been removed from it.
    - `anchors`: in the tree and in one family (parents and children) with a new person, by `export`: the families of
      `persons` as they will be written (when not given, `families` without private people).
    - `changed`: in the tree, with evidence from a record outside `source`, or with media, added or changed after
      the import that brought today's file of the tree. What has no time counts as old. Until two different files
      were imported, nothing of ours can have been merged into the tree between them, so all outside evidence and
      media count, like in the old tool; the same file again changes nothing.
      `changed_since` overrides both: what is from that day on counts. An anchor can be changed too.
    - `occupied`: a new parent (biological, putative or of unknown kind) of somebody in the tree, whose place the
      tree has surely taken, and by whom. When the tree has both parents and the sex of neither, the first
      unmatched one is named.
    - `maybe_occupied`: the same when it is not sure: the sex of the tree parent or of the new one is unknown and
      the tree has not both places taken, or the tree says that the kind of the parent is unknown.
    - `similar`: tree personas a new person resembles, from `similar_of` (it answers for `source`), without those
      that are somebody else already and the one in `occupied`.
    - `lost`: new people somebody had identified with a person of the tree, and with whom: the last import no longer
      found that person's record, or the persona does not exist.
    - `conflicts`: dates of birth and death that cannot overlap the documented ones; when either is not `stated`
      (about, calculated, estimated), only if more than INEXACT_GAP_YEARS apart.
    """
    restricted = restricted or Restricted()
    runs = store.get_as(Source, source).imports
    counted_since = _last_other_file(runs) if changed_since is None else None
    principals = _principals(store, source)
    in_tree = {p: principals[p] for p in _by_id(persons & principals.keys())}
    new = _by_id(persons - in_tree.keys())
    parents = _parents(store)
    occupied, maybe_occupied = _occupied(store, source, new, in_tree, principals, parents)
    taken = {persona.id for personas in principals.values() for persona in personas}
    similar = {p: _by_id({*similar_of(p)} - taken - {occupied.get(p)}) for p in new}
    return DiffClasses(
        in_tree={p: tuple(persona.id for persona in personas) for p, personas in in_tree.items()},
        new=new,
        anchors=_anchors(new, in_tree.keys(), export or families(store, persons)),
        changed=_changed(store, source, in_tree.keys(), changed_since or counted_since, restricted),
        counted_since=counted_since,
        occupied=occupied,
        maybe_occupied=maybe_occupied,
        similar={p: found for p, found in similar.items() if found},
        lost=_lost(store, source, new),
        conflicts=tuple(c for p, personas in in_tree.items() for c in _conflicts(store, p, personas, restricted.facts)),
    )


def similar_personas(store: Store, source: SourceId) -> SimilarOf:
    """The answer for `similar_of`: people of the tree nobody is identified with yet who are proposed for the person,
    whom the scoring of personas would propose, or who have the same name and nothing speaks against them (one of the
    years of birth is unknown). A rejected identification is not offered again."""
    rows = store.conn.execute(  # `+`: see `_principals`
        """select p.id from record r join persona p on p.record = r.id
           where +r.source = ? and r.kind = ?
             and not exists (select 1 from identification i where i.persona = p.id and i.state = ?)""",
        (source, RecordKind.FAMILY_TREE_PERSON.value, IdentificationState.ACCEPTED.value),
    )
    cache = ScoringCache()
    found: dict[PersonId, set[PersonaId]] = {}
    proposed: dict[str, set[PersonId]] = {}
    for persona, person in store.conn.execute(
        "select persona, person from identification where state = ?", (IdentificationState.PROPOSED.value,)
    ):
        proposed.setdefault(str(persona), set()).add(PersonId(person))
    for persona in _by_id(PersonaId(str(row[0])) for row in rows):
        there = _tree_persona(store, source, persona)
        if there is None:
            continue
        likely = {
            c.person
            for c in score_candidates(store, persona, cache)
            if c.score >= PROPOSE_MIN or (_only_name(c) and _may_be_namesake(store, c.person, there))
        }
        for person in likely | proposed.get(persona, set()):
            found.setdefault(person, set()).add(persona)
    return lambda person: _by_id(found.get(person, ()))


def _only_name(c: CandidateScore) -> bool:
    """The same surname and given name; the years of birth cannot be compared."""
    return SAME_GIVEN in c.reasons and not {SAME_BIRTH, NEAR_BIRTH} & {*c.reasons}


def _may_be_namesake(store: Store, person: PersonId, there: Persona) -> bool:
    """Neither the sex nor the death says that they are two people."""
    sexes = {store.get_as(Person, person).sex, *(d.value for d in there.details if isinstance(d, SexDetail))}
    if {Sex.M, Sex.F} <= sexes:
        return False
    born, died = _dates(store, person, FactKind.BIRTH), _dates(store, person, FactKind.DEATH)
    tree_born, tree_died = (_tree_dates(there, kind) for _, kind in _CONFLICT_DATES)
    return not (
        any(_disjoint(a, b, _NAMESAKE_GAP_YEARS) for a in died for b in tree_died)
        or any(_ends_before(a, b) for a in died for b in tree_born)
        or any(_ends_before(a, b) for a in tree_died for b in born)
    )


def _by_id[I: str](ids: Iterable[I | None]) -> tuple[I, ...]:
    return tuple(sorted((i for i in ids if i is not None), key=id_key))


# --- the tree --------------------------------------------------------------------------------------------------


def _principals(store: Store, source: SourceId) -> dict[PersonId, tuple[Persona, ...]]:
    """Tree personas of every person who is in the tree, in ID order."""
    # `cross join` fixes the order: starting from records would scan all personas. `+r.source` keeps SQLite from the
    # index of the sources: it would go through all records of the source for every identification.
    rows = store.conn.execute(
        """select distinct i.person, i.persona from identification i
           cross join persona p on p.id = i.persona cross join record r on r.id = p.record
           where i.state = ? and +r.source = ? and r.kind = ?""",
        (IdentificationState.ACCEPTED.value, source, RecordKind.FAMILY_TREE_PERSON.value),
    )
    out: dict[PersonId, tuple[Persona, ...]] = {}
    for person, persona_id in sorted(rows, key=lambda r: id_key(r[1])):
        persona = _tree_persona(store, source, PersonaId(persona_id))
        if persona is not None:
            key = PersonId(person)
            out[key] = (*out.get(key, ()), persona)
    return out


def _lost(store: Store, source: SourceId, new: tuple[PersonId, ...]) -> dict[PersonId, tuple[PersonaId, ...]]:
    rows = store.conn.execute(
        """select distinct i.person, i.persona, r.id from identification i
           left join persona p on p.id = i.persona left join record r on r.id = p.record
           where i.state = ? and (r.id is null or (r.source = ? and r.kind = ?))""",
        (IdentificationState.ACCEPTED.value, source, RecordKind.FAMILY_TREE_PERSON.value),
    )
    fresh = set(new)
    found: dict[PersonId, set[PersonaId]] = {}
    for person, persona, record in rows:
        gone = record is None or store.get_as(Record, RecordId(record)).state is not RecordState.CURRENT
        if gone and PersonId(person) in fresh:
            found.setdefault(PersonId(person), set()).add(PersonaId(persona))
    return {p: _by_id(found[p]) for p in _by_id(found)}


def _tree_persona(store: Store, source: SourceId, id: PersonaId) -> Persona | None:
    """The persona if it stands for a person of the tree as last imported."""
    persona = store.get_as(Persona, id)
    record = store.get_as(Record, persona.record)
    current = record.source == source and record.state is RecordState.CURRENT
    is_person = record.kind is RecordKind.FAMILY_TREE_PERSON and persona.role is PersonaRole.PRINCIPAL
    return persona if current and is_person else None


# --- families --------------------------------------------------------------------------------------------------


def _parents(store: Store) -> _Parents:
    """Parents the export gives a child: not disproved, a biological one only when preferred."""
    rows = store.conn.execute(
        "select child, parent, kind from parent_child where certainty != ? and (kind != ? or preferred = 1)",
        (Certainty.DISPROVED.value, ParentKind.BIOLOGICAL.value),
    )
    out: _Parents = {}
    for child, parent, kind in rows:
        out.setdefault(str(child), {}).setdefault(str(parent), set()).add(ParentKind(kind))
    return out


def _anchors(new: tuple[PersonId, ...], in_tree: Set[PersonId], export: FamilyExport) -> tuple[PersonId, ...]:
    fresh = set(new)
    joined = (f.members for f in export.families if not fresh.isdisjoint(f.members))
    return _by_id({p for members in joined for p in members if p in in_tree})


def unlinked(new: Iterable[PersonId], in_tree: Set[PersonId], export: FamilyExport) -> tuple[PersonId, ...]:
    """New people whom no families of `export`, one after another, join to anybody of the tree."""
    waiting = [set(f.members) for f in export.families]
    linked: set[PersonId] = {*in_tree}
    while joined := [members for members in waiting if not linked.isdisjoint(members)]:
        waiting = [members for members in waiting if linked.isdisjoint(members)]
        linked.update(*joined)
    return _by_id(p for p in new if p not in linked)


def candidate_parents(store: Store, new: Set[PersonId], persons: Set[PersonId]) -> tuple[CandidateParent, ...]:
    """Candidates among `persons` where the parent or the child is new; an adoptive or similar parent is none."""
    rows = store.conn.execute(
        "select id, child, parent, kind, preferred from parent_child where certainty != ? and kind in (?, ?, ?)",
        (Certainty.DISPROVED.value, *(k.value for k in _BY_BIRTH)),
    )
    found: list[CandidateParent] = []
    for _, child, parent, kind, preferred in sorted(rows, key=lambda r: id_key(r[0])):
        c, p, putative = PersonId(child), PersonId(parent), kind == ParentKind.PUTATIVE.value
        if {c, p} <= persons and not new.isdisjoint((c, p)) and (putative or not preferred):
            in_file = kind != ParentKind.BIOLOGICAL.value
            found.append(CandidateParent(child=c, parent=p, putative=putative, in_file=in_file))
    return tuple(found)


def _occupied(
    store: Store,
    source: SourceId,
    new: tuple[PersonId, ...],
    in_tree: Mapping[PersonId, tuple[Persona, ...]],
    principals: Mapping[PersonId, tuple[Persona, ...]],
    parents: _Parents,
) -> tuple[dict[PersonId, PersonaId], dict[PersonId, PersonaId]]:
    """The places of the new parents of the birth family surely and possibly taken in the tree. With more
    children in the tree the one with the lowest ID decides, but a sure place goes before a possible one."""
    sex_of = {str(p): Sex(sex) for p, sex in store.conn.execute("select id, sex from person")}
    person_of = {persona.id: person for person, personas in principals.items() for persona in personas}
    fresh = set(map(str, new))
    surely: dict[PersonId, PersonaId] = {}
    maybe: dict[PersonId, PersonaId] = {}

    def tree_parent(id: PersonaId, by_birth: bool) -> _TreeParent | None:
        persona = _tree_persona(store, source, id)
        if persona is None:
            return None
        person = person_of.get(id)
        stated = next((d.value for d in persona.details if isinstance(d, SexDetail)), Sex.U)
        sex = stated if stated is not Sex.U or person is None else sex_of.get(person, Sex.U)
        return _TreeParent(id=id, sex=sex, matched=person is not None, by_birth=by_birth)

    for child, personas in in_tree.items():
        ours = [p for p, kinds in parents.get(child, {}).items() if p in fresh and not kinds.isdisjoint(_BY_BIRTH)]
        for persona in personas if ours else ():
            links: dict[PersonaId, bool] = {}  # a link stated twice is by birth when either says so
            for r in persona.relations:
                if r.kind is PersonaRelKind.CHILD_OF and r.pedigree not in _NOT_BY_BIRTH:
                    links[r.to] = links.get(r.to, False) or r.pedigree is not ParentKind.UNKNOWN
            theirs = [t for t in (tree_parent(*link) for link in links.items()) if t is not None]
            for parent in ours:
                there = _same_place(sex_of.get(parent, Sex.U), theirs)
                if there is not None:
                    (surely if there.sure else maybe).setdefault(PersonId(parent), there.id)
    return {p: surely[p] for p in _by_id(surely)}, {p: maybe[p] for p in _by_id(maybe.keys() - surely.keys())}


class _TreeParent(Frozen):
    id: PersonaId
    sex: Sex  # as the tree says, else of our person it is identified with; U = unknown
    matched: bool  # identified with a person of ours
    by_birth: bool  # False = the tree says that the kind of the parent is unknown


class _Place(Frozen):
    id: PersonaId
    sure: bool


def _same_place(sex: Sex, parents: list[_TreeParent]) -> _Place | None:
    """Who stands in the tree where our new parent of `sex` would, the first unmatched one if there are more.

    Sure is a parent by birth of the same sex, and when the parents by birth can fill both places (two, not of one
    known sex) also one whose sex, or ours, is unknown: beside a known mother it is the father. Anything else that
    fits is only possible; a parent of unknown kind is never sure and says nothing about the place of the other."""
    by_birth = [p for p in parents if p.by_birth]
    both_taken = len(by_birth) > 1 and {p.sex for p in by_birth} not in ({Sex.M}, {Sex.F})
    sure = _of_sex(sex, by_birth) or (_of_unknown_sex(sex, by_birth) if both_taken else [])
    fitting = sure or _of_sex(sex, parents) or _of_unknown_sex(sex, parents)
    if not fitting:
        return None
    named = next((p for p in fitting if not p.matched), fitting[0])
    return _Place(id=named.id, sure=bool(sure))


def _of_sex(sex: Sex, parents: list[_TreeParent]) -> list[_TreeParent]:
    return [p for p in parents if p.sex is sex and sex is not Sex.U]


def _of_unknown_sex(sex: Sex, parents: list[_TreeParent]) -> list[_TreeParent]:
    """Those that cannot be told from a parent of `sex`: their sex or `sex` itself is unknown."""
    return [p for p in parents if Sex.U in (sex, p.sex)]


# --- news since the last import --------------------------------------------------------------------------------


def _changed(
    store: Store, source: SourceId, in_tree: Set[PersonId], since: datetime | date | None, restricted: Restricted
) -> tuple[PersonId, ...]:
    """What the export withholds is no news: nothing of it is in the file."""
    news = _News(store, since)
    media = _media(store)
    evidence = _outside_evidence(store, source)

    def has_news(person: PersonId) -> bool:
        if any(news.is_new(m) for m in media.get(person, ())):
            return True
        for links, record in evidence.get(person, ()):
            only_found = bool(links[1:])  # an identification: links to the persona too, no conclusion stands on it
            if not restricted.facts.isdisjoint(links) or (only_found and record in restricted.records):
                continue
            touched = any(news.is_new(i) for i in (*links, record, *media.get(record, ())))
            if touched and not _is_disproved(store, links[0]):
                return True
        return False

    return _by_id(p for p in in_tree if has_news(p))


def _last_other_file(runs: Iterable[ImportRun]) -> datetime | None:
    """The first of the last imports of one file; None when there was no other file before it."""
    since: datetime | None = None
    ordered = sorted(runs, key=lambda r: r.at)
    for before, run in pairwise(ordered):
        if run.sha256 != before.sha256:
            since = run.at
    return since


class _News:
    """Which entities were added or changed after a moment, or from a day on; None = all of them. It remembers the
    answers (records are shared)."""

    def __init__(self, store: Store, since: datetime | date | None) -> None:
        self._store = store
        self._since = since
        self._known: dict[str, bool] = {}

    def is_new(self, id: str) -> bool:
        if self._since is None:
            return True
        if id not in self._known:
            e = self._store.get(parse_id(id))
            times = (e.attribution.at, e.attribution.changed)
            self._known[id] = any(t is not None and _is_since(t, self._since) for t in times)
        return self._known[id]


def _is_since(t: datetime | date, since: datetime | date) -> bool:
    if not isinstance(since, datetime):
        return (clock.local(t).date() if isinstance(t, datetime) else t) >= since
    if isinstance(t, datetime):
        return t > since
    return t > clock.local(since).date()  # a bare date of the import's day: not known to be later


def _outside_evidence(store: Store, source: SourceId) -> dict[str, list[tuple[tuple[str, ...], str]]]:
    """Per person the ways to records outside `source`: the entities that link them (first the conclusion) and the
    record. Accepted identifications, and the evidence of facts, parents, children and couples."""
    out: dict[str, list[tuple[tuple[str, ...], str]]] = {}
    identified = store.conn.execute(
        """select i.person, i.id, i.persona, p.record from identification i
           join persona p on p.id = i.persona join record r on r.id = p.record
           where i.state = ? and r.source != ?""",
        (IdentificationState.ACCEPTED.value, source),
    )
    for person, identification, persona, record in identified:
        out.setdefault(str(person), []).append(((str(identification), str(persona)), str(record)))
    concluded = store.conn.execute(
        """select who.dst, who.src, ev.dst from ref who
           join entity e on e.id = who.src
           join ref ev on ev.src = who.src
           join record r on r.id = ev.dst
           where e.kind in (?, ?, ?) and r.source != ?
             and (who.field in ('person', 'parent', 'child') or who.field glob 'partners.*')
             and (ev.field glob 'evidence.*.record' or ev.field glob 'events.*.evidence.*.record')""",
        (EntityKind.FACT.value, EntityKind.PARENT_CHILD.value, EntityKind.COUPLE.value, source),
    )
    for person, conclusion, record in concluded:
        out.setdefault(str(person), []).append(((str(conclusion),), str(record)))
    return out


def _media(store: Store) -> dict[str, list[str]]:
    """Media of each person and record."""
    out: dict[str, list[str]] = {}
    for owner, media in store.conn.execute("select src, dst from ref where field glob 'media.*'"):
        out.setdefault(str(owner), []).append(str(media))
    return out


def _is_disproved(store: Store, conclusion: str) -> bool:
    e = store.get(parse_id(conclusion))
    concluded = isinstance(e, NameFact | EventFact | AttributeFact | Identification | ParentChild | Couple)
    return concluded and e.certainty is Certainty.DISPROVED


# --- conflicts -------------------------------------------------------------------------------------------------


def _conflicts(
    store: Store, person: PersonId, personas: tuple[Persona, ...], withheld: Set[FactId]
) -> Iterator[DiffConflict]:
    """A date of the tree conflicts when it overlaps none of our documented ones; the preferred one is shown."""
    for persona in personas:
        for kind, detail in _CONFLICT_DATES:
            theirs = _tree_dates(persona, detail)
            if not theirs:
                continue
            ours = _documented_dates(store, person, kind, withheld)
            if ours and all(_disjoint(a, b) for a in ours for b in theirs):
                yield DiffConflict(
                    person=person, persona=persona.id, kind=kind, ours=ours[0].original, tree=theirs[0].original
                )


def _tree_dates(persona: Persona, kind: DetailKind) -> list[GenDate]:
    return [d.value for d in persona.details if isinstance(d, DateDetail) and d.kind is kind]


def _dates(store: Store, person: PersonId, kind: FactKind) -> list[GenDate]:
    facts = candidate_facts(store, person, kind)
    return [f.value.date for f in facts if isinstance(f, EventFact) and f.value.date is not None]


def _documented_dates(store: Store, person: PersonId, kind: FactKind, withheld: Set[FactId]) -> list[GenDate]:
    facts = [f for f in candidate_facts(store, person, kind) if isinstance(f, EventFact) and f.id not in withheld]
    documented = sorted((f for f in facts if f.certainty is Certainty.DOCUMENTED), key=lambda f: not f.preferred)
    return [f.value.date for f in documented if f.value.date is not None]


def _ends_before(a: GenDate, b: GenDate) -> bool:
    x, y = a.bounds(), b.bounds()
    return x is not None and y is not None and _before(x, y, 0)


def _disjoint(a: GenDate, b: GenDate, exact_gap: int = 0) -> bool:
    x, y = a.bounds(), b.bounds()
    if x is None or y is None:
        return False
    exact = a.quality is DateQuality.STATED and b.quality is DateQuality.STATED
    gap = exact_gap if exact else INEXACT_GAP_YEARS
    return _before(x, y, gap) or _before(y, x, gap)


def _before(a: DateBounds, b: DateBounds, gap: int) -> bool:
    """`a` ends more than `gap` years before `b` starts."""
    if a.latest is None or b.earliest is None:
        return False
    end, start = a.latest, b.earliest
    return (end.year + gap, end.month, end.day) < (start.year, start.month, start.day)
