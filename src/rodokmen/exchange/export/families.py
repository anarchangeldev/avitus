"""Families of the GEDCOM export: couples and parents of our model as `FAM`, `PEDI` and the orders of `FAMS`/`CHIL`.

Our model links each parent to the child separately; GEDCOM has one family per `FAMC` with one pedigree. The parents
of a child are therefore split into lines, each with its own family: birth (biological, putative, unknown), adoptive
and foster. A biological parent counts only when `preferred`; the other kinds are not candidates (typy.md ch. 6), so
their `preferred` is ignored. A disproved relationship never counts and a step parent makes no `FAMC`.
"""

from collections.abc import Iterable, Iterator, Mapping, Set
from dataclasses import dataclass, field
from itertools import combinations
from typing import Final, Literal

from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Couple, CoupleEvent, EventFact
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import Certainty, FactKind, ParentKind, Sex
from rodokmen.model.ids import FactId, PersonId, RelationshipId, id_sort_key
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import PersonName
from rodokmen.storage.store import Store

type Pedigree = Literal["birth", "adopted", "foster"]
type _FamilyKey = RelationshipId | frozenset[PersonId]  # the couple, else all parents (also those not exported)

# lines in the order of `FAMC`; the kinds of a line from the strongest
_BIRTH_LINE: Final = (ParentKind.BIOLOGICAL, ParentKind.PUTATIVE, ParentKind.UNKNOWN)
_LINES: Final = (_BIRTH_LINE, (ParentKind.ADOPTIVE,), (ParentKind.FOSTER,))
_PEDI: Final[Mapping[ParentKind, Pedigree]] = {
    ParentKind.BIOLOGICAL: "birth",
    ParentKind.PUTATIVE: "birth",
    ParentKind.ADOPTIVE: "adopted",
    ParentKind.FOSTER: "foster",
}
_KIND_CS: Final[Mapping[ParentKind, str]] = {
    ParentKind.BIOLOGICAL: "vlastní",
    ParentKind.PUTATIVE: "domnělý",
    ParentKind.UNKNOWN: "neurčený",
    ParentKind.ADOPTIVE: "adoptivní",
    ParentKind.FOSTER: "pěstounský",
}
_SEX_ORDER: Final[Mapping[Sex, int]] = {Sex.M: 0, Sex.U: 1, Sex.F: 2}


class ExportFamily(Frozen):
    xref: str
    husband: PersonId | None = None  # only exported people; the slots are decided here, the writer keeps them
    wife: PersonId | None = None
    children: tuple[tuple[PersonId, ParentKind], ...] = ()  # in the order of `CHIL`; the weakest kind of the parents
    events: tuple[CoupleEvent, ...] = ()  # of the couple, without the disproved ones
    couple: RelationshipId | None = None
    partner_name: PersonName | None = None  # the unknown partner of the couple, as the source names them
    evidence: tuple[EvidenceRef, ...] = ()  # of the couple itself, not of its events
    certainty: Certainty | None = None  # of the couple
    outside: tuple[PersonId, ...] = ()  # partners who are not exported; also they may be private

    @property
    def partners(self) -> tuple[PersonId, ...]:
        return tuple(p for p in (self.husband, self.wife) if p is not None)

    @property
    def members(self) -> tuple[PersonId, ...]:
        """The partners and the children, all exported."""
        return (*self.partners, *(child for child, _ in self.children))


class FamilyLink(Frozen):
    """One `FAMC` of a child."""

    family: str  # xref
    pedi: Pedigree | None  # None = the kind of the parent is unknown
    putative: tuple[PersonId, ...]  # exported parents who are only putative: the writer adds a note
    kinds: Mapping[PersonId, ParentKind]  # of the exported parents `pedi` comes from; a mere partner of one is missing


class FamilyWarning(Frozen):
    text: str  # Czech, IDs only
    persons: tuple[PersonId, ...]  # everyone it is about, also those it does not name


class FamilyExport(Frozen):
    families: tuple[ExportFamily, ...]
    warnings: tuple[FamilyWarning, ...]
    fams_of: Mapping[PersonId, tuple[str, ...]]  # xrefs in the order of marriages; only people who have some
    famc_of: Mapping[PersonId, tuple[FamilyLink, ...]]  # birth line first; only people who have some


def families(store: Store, persons: Set[PersonId], *, private: Set[PersonId] = frozenset()) -> FamilyExport:
    """The families of the exported `persons`.

    A family is every couple that is not disproved, and every set of parents of a child without such a couple. Per
    line of a child (see the module): two parents share one family, whether a couple joins them or not (two
    preferred biological parents of the same sex too, with a warning; putative and unknown ones of the same sex are
    alternatives and stay apart); a lone parent of the birth line has a family of their own. An adoptive or foster
    parent who is alone in the line but forms a couple with another parent of the child (mother's husband who
    adopted the child) uses the family of that couple: the child then has the mother alone as `birth` and the couple
    as `adopted`. Without the couple the two parents stay in separate families; different kinds alone do not say
    that they lived together. A lone parent's couple with an unknown partner is used only when its `child_order`
    names the child; otherwise the child is in a second family of that parent, with a warning.

    People outside `persons` are left out, but still tell families apart (half siblings do not merge). A couple is
    written when it has an exported partner, also childless and with an unknown partner (`partner_name`); a partner
    outside `persons` is not named, only reported. A family without a couple needs an exported partner and at least
    two exported members.

    Partners: M is the husband, F the wife, U takes the other slot; two of the same sex go by ID.
    `fams_of`: `Person.couple_order`, then by the first dated event of the couple, then in the order of xrefs.
    Children: `Couple.child_order`, then by birth, then by ID; children without a date go last.

    `private` people (exported or not) are only links in the file, and the links must not tell about them. Their place
    in an order comes only from an explicit `child_order` or `couple_order`; otherwise private children, and families
    with a private partner, go last by ID. A private child has one family: the adoptive or foster one if there is any,
    since two would tell of the adoption.

    Xrefs `@F1@`, `@F2@`… number the written families: couples by their ID, then families without a couple by the
    IDs of their parents. They depend only on the data and `persons`, not on any set or file order. They are not
    stable across changes: a new family shifts those after it (a family without a couple never shifts a couple).
    """
    data = _load(store)
    warnings: list[FamilyWarning] = []
    drafts: dict[_FamilyKey, _Draft] = {}
    couples_of: dict[frozenset[PersonId], list[Couple]] = {}
    for c in data.couples:
        if c.certainty is Certainty.DISPROVED:
            if any(p in persons for p in c.partners):
                text = f"{c.id}: vyvrácený pár ({', '.join(c.partners)}) se nevyváží"
                warnings.append(FamilyWarning(text=text, persons=c.partners))
            continue
        couples_of.setdefault(frozenset(c.partners), []).append(c)
        drafts[c.id] = _Draft(frozenset(c.partners), c)

    links: dict[PersonId, dict[_FamilyKey, _Membership]] = {}
    for child, rels in _by_child(data.links, persons):
        warnings.extend(_dropped(rels, persons))
        warnings.extend(_only_step(rels, persons))
        warnings.extend(_same_sex_parents(rels, persons, couples_of, data.sex))
        mine: dict[_FamilyKey, _Membership] = {}
        for parents, owners in _parent_sets([r for r in rels if _counts(r)], couples_of, data.sex):
            kinds = {owner: kind for owner, kind in owners.items() if owner in persons}
            if not kinds:  # nothing left that would make it the child's family
                continue
            key = _family_key(parents, child, couples_of)
            kind = max(kinds.values(), key=_strength)
            if key in mine:
                text = f"{child}: v rodině {_label(key)} je dítě už jednou, druh „{_KIND_CS[kind]}“ se nevyváží"
                warnings.append(FamilyWarning(text=text, persons=(child, *_sorted(parents))))
                continue
            if isinstance(key, frozenset):
                warnings.extend(_beside_unknown_partner(child, key, couples_of))
            putative = _sorted(p for p, k in kinds.items() if k is ParentKind.PUTATIVE)
            mine[key] = _Membership(parents, kind, putative, kinds)
        if child in private and len(mine) > 1:
            only = next((key for key, m in mine.items() if m.kind not in _BIRTH_LINE), next(iter(mine)))
            mine = {only: mine[only]}
            text = f"{child}: soukromé dítě má víc rodin, vyváží se jen {_label(only)}"
            warnings.append(FamilyWarning(text=text, persons=(child,)))
        for key, m in mine.items():
            drafts.setdefault(key, _Draft(m.parents)).children[child] = m.kind
        if mine:
            links[child] = mine

    written, xref_of, missing = _write(drafts, persons, data, _Births(store, data.births, private))
    warnings.extend(missing)
    famc = {
        child: tuple(
            FamilyLink(family=xref_of[key], pedi=_PEDI.get(m.kind), putative=m.putative, kinds=m.kinds)
            for key, m in mine.items()
        )
        for child, mine in links.items()  # an exported parent and the child: the family is always written
    }
    return FamilyExport(
        families=tuple(written),
        warnings=tuple(warnings),
        fams_of=_fams_of(written, data.couple_order, private),
        famc_of=famc,
    )


# --- data ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Link:
    id: RelationshipId
    parent: PersonId
    child: PersonId
    kind: ParentKind
    preferred: bool
    certainty: Certainty


@dataclass(frozen=True)
class _Data:
    sex: Mapping[PersonId, Sex]
    links: tuple[_Link, ...]  # by ID
    couples: tuple[Couple, ...]  # by ID
    couple_order: Mapping[PersonId, Mapping[RelationshipId, int]]
    births: Mapping[PersonId, tuple[FactId, ...]]  # not negated, preferred first, then by ID


@dataclass(frozen=True)
class _Membership:
    """A child in one family."""

    parents: frozenset[PersonId]
    kind: ParentKind
    putative: tuple[PersonId, ...]
    kinds: Mapping[PersonId, ParentKind]


@dataclass
class _Draft:
    parents: frozenset[PersonId]
    couple: Couple | None = None
    children: dict[PersonId, ParentKind] = field(default_factory=dict[PersonId, ParentKind])

    def events(self) -> tuple[CoupleEvent, ...]:
        events = self.couple.events if self.couple is not None else ()
        return tuple(e for e in events if e.certainty is not Certainty.DISPROVED)


def _load(store: Store) -> _Data:
    """One query of the index per kind; only the couples are read from their files."""
    conn = store.conn
    links = [
        _Link(RelationshipId(id), PersonId(parent), PersonId(child), ParentKind(kind), bool(preferred), Certainty(c))
        for id, parent, child, kind, preferred, c in conn.execute(
            "select id, parent, child, kind, preferred, certainty from parent_child"
        )
    ]
    order: dict[PersonId, dict[RelationshipId, int]] = {}
    for who, couple, path in conn.execute(
        """select r.src, r.dst, r.field from ref r join person p on p.id = r.src
           where r.field glob 'couple_order.*'"""
    ):
        order.setdefault(PersonId(who), {})[RelationshipId(couple)] = int(str(path).rpartition(".")[2])
    births: dict[PersonId, list[tuple[bool, FactId]]] = {}
    for who, id, preferred in conn.execute(
        "select person, id, preferred from fact where kind = ? and negated = 0", (FactKind.BIRTH.value,)
    ):
        births.setdefault(PersonId(who), []).append((not preferred, FactId(id)))
    return _Data(
        sex={PersonId(id): Sex(sex) for id, sex in conn.execute("select id, sex from person")},
        links=tuple(sorted(links, key=lambda r: id_sort_key(r.id))),
        couples=tuple(c for c in store.iter(EntityKind.COUPLE) if isinstance(c, Couple)),
        couple_order=order,
        births={
            p: tuple(id for _, id in sorted(b, key=lambda t: (t[0], id_sort_key(t[1])))) for p, b in births.items()
        },
    )


# --- parents of a child --------------------------------------------------------------------------------------


def _by_child(links: Iterable[_Link], persons: Set[PersonId]) -> list[tuple[PersonId, list[_Link]]]:
    found: dict[PersonId, list[_Link]] = {}
    for r in links:
        if r.child in persons:
            found.setdefault(r.child, []).append(r)
    return sorted(found.items(), key=lambda t: id_sort_key(t[0]))


def _counts(r: _Link) -> bool:
    if r.certainty is Certainty.DISPROVED or r.kind is ParentKind.STEP:
        return False
    return r.preferred or r.kind is not ParentKind.BIOLOGICAL


def _dropped(rels: Iterable[_Link], persons: Set[PersonId]) -> Iterator[FamilyWarning]:
    for r in rels:
        if _counts(r) or r.kind is ParentKind.STEP or r.parent not in persons:
            continue
        why = "je vyvrácený" if r.certainty is Certainty.DISPROVED else "není preferovaný"
        text = f"{r.id}: kandidát na rodiče {r.parent} dítěte {r.child} {why}, nevyváží se"
        yield FamilyWarning(text=text, persons=(r.parent, r.child))


def _only_step(rels: Iterable[_Link], persons: Set[PersonId]) -> Iterator[FamilyWarning]:
    """Step parents of a child who has no other exported parent, not even a candidate `_dropped` reports as such."""
    live = [r for r in rels if r.certainty is not Certainty.DISPROVED and r.parent in persons]
    if all(r.kind is ParentKind.STEP for r in live):
        for r in live:
            text = f"{r.id}: dítě {r.child} má ve výběru jen nevlastního rodiče {r.parent}, vztah se nevyváží"
            yield FamilyWarning(text=text, persons=(r.parent, r.child))


def _same_sex_parents(
    rels: Iterable[_Link],
    persons: Set[PersonId],
    couples_of: Mapping[frozenset[PersonId], object],
    sex: Mapping[PersonId, Sex],
) -> Iterator[FamilyWarning]:
    """Every two preferred biological parents of the same known sex who are no couple: one of them is a mistake."""
    mine = _sorted({r.parent for r in rels if r.kind is ParentKind.BIOLOGICAL and _counts(r) and r.parent in persons})
    child = next((r.child for r in rels), None)
    for a, b in combinations(mine, 2):
        if child is not None and _same_sex(a, b, sex) and frozenset((a, b)) not in couples_of:
            text = f"{child}: má dva preferované vlastní rodiče stejného pohlaví ({a}, {b})"
            yield FamilyWarning(text=text, persons=(child, a, b))


def _beside_unknown_partner(
    child: PersonId, parents: frozenset[PersonId], couples_of: Mapping[frozenset[PersonId], list[Couple]]
) -> Iterator[FamilyWarning]:
    """The lone parent of the child also has a couple with an unknown partner, and it does not name the child."""
    for c in couples_of.get(parents, []) if len(parents) == 1 else []:
        text = f"{c.id}: pár s neznámým partnerem nejmenuje dítě {child}, dítě je v jiné rodině téhož rodiče"
        yield FamilyWarning(text=text, persons=(child, *c.partners))


def _sorted(persons: Iterable[PersonId]) -> tuple[PersonId, ...]:
    return tuple(sorted(persons, key=id_sort_key))


def _same_sex(a: PersonId, b: PersonId, sex: Mapping[PersonId, Sex]) -> bool:
    """Both of the same known sex."""
    return sex.get(a, Sex.U) is sex.get(b, Sex.U) is not Sex.U


def _strength(kind: ParentKind) -> int:
    """Position within its line, 0 = the strongest."""
    return next(line.index(kind) for line in _LINES if kind in line)


def _parent_sets(
    rels: Iterable[_Link], couples_of: Mapping[frozenset[PersonId], object], sex: Mapping[PersonId, Sex]
) -> Iterator[tuple[frozenset[PersonId], Mapping[PersonId, ParentKind]]]:
    """The families of one child: all partners, and the parents of the line that make it the child's family.

    A line usually has one or two parents. With more (a putative father beside the biological one) the strongest pair
    goes first and the others follow, each with the parent they form a couple with, or alone."""
    lines: list[dict[PersonId, ParentKind]] = [{} for _ in _LINES]
    for r in rels:
        i = next(i for i, line in enumerate(_LINES) if r.kind in line)
        known = lines[i].get(r.parent)
        if known is None or _strength(r.kind) < _strength(known):
            lines[i][r.parent] = r.kind

    for line in lines:
        yield from _pair_line(line, [line] if line is lines[0] else lines, couples_of, sex)


def _pair_line(
    line: Mapping[PersonId, ParentKind],
    pool: Iterable[Mapping[PersonId, ParentKind]],
    couples_of: Mapping[frozenset[PersonId], object],
    sex: Mapping[PersonId, Sex],
) -> Iterator[tuple[frozenset[PersonId], Mapping[PersonId, ParentKind]]]:
    """Pair the parents of one line; who stays alone looks for a couple with somebody in the lines of `pool`."""

    def is_couple(a: PersonId, b: PersonId) -> bool:
        return frozenset((a, b)) in couples_of

    def may_pair(a: PersonId, b: PersonId) -> bool:
        if is_couple(a, b) or not _same_sex(a, b, sex):
            return True
        if line[a] in _BIRTH_LINE:  # putative and unknown ones are alternatives, not a pair
            return line[a] is line[b] is ParentKind.BIOLOGICAL
        return len(line) == 2

    def rank(p: PersonId) -> tuple[int, bool, tuple[str, int]]:
        return (_strength(line[p]), sex.get(p, Sex.U) is Sex.U, id_sort_key(p))

    def mate_rank(a: PersonId, b: PersonId) -> tuple[bool, int, bool, tuple[int, bool, tuple[str, int]]]:
        couple = is_couple(a, b)
        return (_same_sex(a, b, sex) and not couple, _strength(line[b]), not couple, rank(b))

    rest = sorted(line, key=rank)
    while rest:
        a = rest.pop(0)
        mates = [b for b in rest if may_pair(a, b)]
        if mates:
            b = min(mates, key=lambda b: mate_rank(a, b))
            rest.remove(b)
            yield frozenset((a, b)), {a: line[a], b: line[b]}
            continue
        others = [p for ps in pool for p in sorted(ps, key=lambda p: (_strength(ps[p]), id_sort_key(p)))]
        mate = next((p for p in others if p != a and is_couple(a, p)), None)
        yield frozenset((a,) if mate is None else (a, mate)), {a: line[a]}


def _family_key(
    parents: frozenset[PersonId], child: PersonId, couples_of: Mapping[frozenset[PersonId], list[Couple]]
) -> _FamilyKey:
    """The couple of these parents, the one that names the child first (a pair may have more couples)."""
    couples = couples_of.get(parents, [])
    naming = [c for c in couples if child in c.child_order]
    if naming:
        return naming[0].id
    return couples[0].id if couples and len(parents) == 2 else parents


def _label(key: _FamilyKey) -> str:
    return key if isinstance(key, RelationshipId) else " + ".join(_sorted(key))


# --- orders --------------------------------------------------------------------------------------------------


def _draft_order(d: _Draft) -> tuple[int, list[tuple[str, int]]]:
    if d.couple is not None:
        return (0, [id_sort_key(d.couple.id)])
    return (1, sorted(id_sort_key(p) for p in d.parents))


def _day(date: GenDate | None) -> tuple[int, int] | None:
    """Earliest and latest day as numbers; an open side takes the other one. None = nothing to order by."""
    bounds = date.bounds() if date is not None else None
    if bounds is None:
        return None
    first, last = bounds.earliest or bounds.latest, bounds.latest or bounds.earliest
    return (first.toordinal(), last.toordinal()) if first is not None and last is not None else None


class _Births:
    """Day of birth from the preferred fact, else from the only one that is not disproved (as `preferred_fact`)."""

    def __init__(self, store: Store, facts: Mapping[PersonId, tuple[FactId, ...]], private: Set[PersonId]) -> None:
        self._store = store
        self._facts = facts
        self.private = private  # their days are not to be asked for

    def day(self, person: PersonId) -> tuple[int, int] | None:
        facts = [self._store.get_as(EventFact, id) for id in self._facts.get(person, ())]
        live = [f for f in facts if f.certainty is not Certainty.DISPROVED]
        if not live or (len(live) > 1 and not live[0].preferred):
            return None
        return _day(live[0].value.date)


def _ordered_children(d: _Draft, births: _Births) -> list[PersonId]:
    if len(d.children) < 2:
        return list(d.children)
    given = {c: i for i, c in enumerate(d.couple.child_order)} if d.couple is not None else {}

    def key(c: PersonId) -> tuple[int, tuple[int, int], tuple[str, int]]:
        if c in given:
            return (0, (given[c], 0), id_sort_key(c))
        if c in births.private:
            return (3, (0, 0), id_sort_key(c))
        day = births.day(c)
        return (1, day, id_sort_key(c)) if day is not None else (2, (0, 0), id_sort_key(c))

    return sorted(d.children, key=key)


def _fams_of(
    written: Iterable[ExportFamily],
    couple_order: Mapping[PersonId, Mapping[RelationshipId, int]],
    private: Set[PersonId],
) -> dict[PersonId, tuple[str, ...]]:
    found: dict[PersonId, list[tuple[tuple[int, tuple[int, int], int], str]]] = {}
    for n, f in enumerate(written):
        days = [day for e in f.events if (day := _day(e.date)) is not None]
        by_event = (1, min(days), n) if days else (2, (0, 0), n)
        if not private.isdisjoint((*f.partners, *f.outside)):
            by_event = (3, (0, 0), n)
        for p in f.partners:
            given = couple_order.get(p, {}).get(f.couple) if f.couple is not None else None
            key = (0, (given, 0), n) if given is not None else by_event
            found.setdefault(p, []).append((key, f.xref))
    return {p: tuple(xref for _, xref in sorted(found[p])) for p in sorted(found, key=id_sort_key)}


# --- writing -------------------------------------------------------------------------------------------------


def _write(
    drafts: Mapping[_FamilyKey, _Draft], persons: Set[PersonId], data: _Data, births: _Births
) -> tuple[list[ExportFamily], dict[_FamilyKey, str], list[FamilyWarning]]:
    """The families worth writing, numbered; their xrefs by key; warnings about partners who are not exported."""
    written: list[ExportFamily] = []
    xref_of: dict[_FamilyKey, str] = {}
    warnings: list[FamilyWarning] = []
    for key, d in sorted(drafts.items(), key=lambda t: _draft_order(t[1])):
        partners = sorted(d.parents & persons, key=lambda p: (_SEX_ORDER[data.sex.get(p, Sex.U)], id_sort_key(p)))
        if not partners or (d.couple is None and len(partners) + len(d.children) < 2):
            continue
        outside = _sorted(d.parents - persons)
        if d.couple is not None:
            for p in outside:
                text = f"{d.couple.id}: partner {p} není ve výběru, v rodině chybí"
                warnings.append(FamilyWarning(text=text, persons=d.couple.partners))
        xref = xref_of[key] = f"@F{len(written) + 1}@"
        as_wife = len(partners) == 1 and data.sex.get(partners[0]) is Sex.F
        written.append(
            ExportFamily(
                xref=xref,
                husband=None if as_wife else partners[0],
                wife=partners[-1] if as_wife or len(partners) == 2 else None,
                children=tuple((c, d.children[c]) for c in _ordered_children(d, births)),
                events=d.events(),
                couple=d.couple.id if d.couple is not None else None,
                partner_name=d.couple.partner_name if d.couple is not None else None,
                evidence=d.couple.evidence if d.couple is not None else (),
                certainty=d.couple.certainty if d.couple is not None else None,
                outside=outside,
            )
        )
    return written, xref_of, warnings
