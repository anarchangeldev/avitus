"""Integrity rules (typy.md ch. 6 and 9.11) as SQL over the SQLite index.

Every write runs `check_integrity` over the whole index before and after its changes (plan 2 decision 5), and
`rodokmen check --integrity` runs it after a merge. Identity of a violation is `(rule, ids)`, for a stem in two
surnames also the stem; the result is sorted, so two runs over the same data give the same tuple.

Identities are monotone under partial repair (the write gate of task 10 compares sets of identities): a rule
against "too many" (two preferred facts, two preferred parents, one stem in two surnames, an external reference
twice, a persona accepted for two persons, two identifications of one pair) reports one violation per conflicting
pair, so removing one member removes pairs and adds none. "No preferred parent" stays one violation per group of
candidates.

One rule = one function `_rule_<code>` with one query. A rule other than `missing_ref` skips rows whose target
entity does not exist: a dangling reference is reported once, as `missing_ref`, not again by every rule that
follows it.
"""

import sqlite3
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator

from pydantic import Field, field_validator

from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.enums import (
    Certainty,
    FactKind,
    IdentificationState,
    NameKind,
    ParentKind,
    RecordKind,
    SearchResult,
    Sex,
)
from rodokmen.model.kinds import EntityKind
from rodokmen.stem import stems_without_ending
from rodokmen.storage.layout import ID_REDIRECTS, id_key
from rodokmen.storage.rows import MARK

HINT = "oprav jeden ze souborů"
_SEP = "\x1f"  # group_concat separator: never part of an ID, path or field
_TREE_KINDS = (RecordKind.FAMILY_TREE_PERSON.value, RecordKind.FAMILY_TREE_FAMILY.value)


class Violation(Frozen):
    rule: str
    ids: tuple[str, ...]  # sorted by `id_key` (the validator sorts them)
    message: str  # Czech, names the IDs
    hint: str | None = None
    stem: str | None = Field(default=None, exclude=True)  # of `stem_in_two_surnames`: a pair may share more stems

    @field_validator("ids")
    @classmethod
    def _sorted(cls, ids: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(ids, key=id_key))

    @property
    def identity(self) -> tuple[str, tuple[str, ...]]:
        return (self.rule, self.ids if self.stem is None else (*self.ids, self.stem))


type Rule = Callable[[sqlite3.Connection], Iterator[Violation]]


def check_integrity(conn: sqlite3.Connection) -> tuple[Violation, ...]:
    """All integrity rules over the whole index, sorted by rule and IDs; empty = the database is sound."""
    found: dict[tuple[str, tuple[str, ...]], Violation] = {}
    for rule in RULES:
        for v in rule(conn):
            found.setdefault(v.identity, v)
    return tuple(sorted(found.values(), key=lambda v: (v.rule, [id_key(i) for i in v.identity[1]])))


def _rule_invalid_file(conn: sqlite3.Connection) -> Iterator[Violation]:
    for path, message in conn.execute("select path, message from invalid_file"):
        yield _v("invalid_file", (path,), f"soubor {path} nejde načíst: {message}")


def _rule_duplicate_id(conn: sqlite3.Connection) -> Iterator[Violation]:
    rows = conn.execute(
        "select id, group_concat(path, ?) from entity group by id having count(distinct path) > 1", (_SEP,)
    )
    for id, paths in rows:
        yield _v("duplicate_id", (id,), f"ID {id} je ve více souborech: {_join(_split(paths))}")


def _rule_missing_ref(conn: sqlite3.Connection) -> Iterator[Violation]:
    """A mark (`{os-…}` in text) to a redirected ID is only a warning for `check` (plan 2 decision 7). A redirect
    may lead to an ID that was redirected later: a second merge keeps the first line."""
    rows = conn.execute(
        """select r.src, r.dst, group_concat(r.field, :sep) from ref r
           where not exists (select 1 from entity e where e.id = r.dst)
             and not ((r.field = :mark or (r.src = :redirects and r.field glob '*.new.*'))
                      and exists (select 1 from redirect d where d.old = r.dst))
           group by r.src, r.dst""",
        {"sep": _SEP, "mark": MARK, "redirects": str(ID_REDIRECTS)},
    )
    for src, dst, fields in rows:
        yield _v("missing_ref", (src, dst), f"{src} odkazuje na neexistující {dst} (pole {_join(_split(fields))})")


def _rule_surname_stem(conn: sqlite3.Connection) -> Iterator[Violation]:
    """K1 in the index (plan 2 decision 6); the presence of `surname_id` is checked by `PersonaName` itself.

    A form that differs only by a common ending (Nowakowa of Nowak) passes, unless it is a form of another surname."""
    rows = conn.execute(
        """select distinct n.persona, n.surname_id, n.surname, n.stem from persona_name n
           where n.surname_id is not null
             and exists (select 1 from entity e where e.id = n.surname_id)
             and not exists (select 1 from surname_stem s where s.surname = n.surname_id and s.stem = n.stem)"""
    )
    owners: dict[str, set[str]] = defaultdict(set)
    for owner, stem in conn.execute("select surname, stem from surname_stem"):
        owners[stem].add(owner)
    for persona, surname_id, surname, stem in rows:
        known = {owner for s in (stem, *stems_without_ending(surname)) for owner in owners.get(s, ())}
        if known == {surname_id}:
            continue
        others = _join(sorted(known - {surname_id}, key=id_key))
        yield _v(
            "surname_stem",
            (persona, surname_id),
            f"{persona}: příjmení „{surname}“ (kmen {stem}) nepatří k {surname_id}, jeho kmeny ho nemají (K1)",
            hint=f"tak se píše {others}: oprav surname_id persony, nebo příjmení spoj (surname merge)"
            if others
            else f'je-li to jiný pravopis téhož rodu, přidej do "updates": '
            f'{{"id": "{surname_id}", "append": {{"stems": ["{stem}"]}}}} '
            "(u příjmení zakládaného stejným vstupem kmen dopiš rovnou do jeho stems); jinak je to jiné příjmení",
        )


def _rule_stem_in_two_surnames(conn: sqlite3.Connection) -> Iterator[Violation]:
    """One violation per pair of surnames and shared stem."""
    rows = conn.execute(
        """select distinct a.surname, b.surname, a.stem from surname_stem a
           join surname_stem b on b.stem = a.stem and b.surname > a.surname"""
    )
    for a, b, stem in rows:
        yield _v("stem_in_two_surnames", (a, b), f"kmen {stem} je u dvou příjmení: {a}, {b}", stem=stem)


def _rule_fact_unidentified(conn: sqlite3.Connection) -> Iterator[Violation]:
    """K12: the persona a fact stands on is accepted as the person of the fact."""
    rows = conn.execute(
        """select distinct fe.fact, fe.persona, f.person from fact_evidence fe join fact f on f.id = fe.fact
           where fe.persona is not null
             and exists (select 1 from persona p where p.id = fe.persona)
             and exists (select 1 from person o where o.id = f.person)
             and not exists (select 1 from identification i
                             where i.persona = fe.persona and i.person = f.person and i.state = :accepted)""",
        {"accepted": IdentificationState.ACCEPTED.value},
    )
    for fact, persona, person in rows:
        yield _v(
            "fact_unidentified",
            (fact, persona),
            f"fakt {fact} o {person} stojí na personě {persona}, která s {person} není přijatě ztotožněná (K12)",
        )


def _rule_persona_two_persons(conn: sqlite3.Connection) -> Iterator[Violation]:
    """K13, one violation per pair of persons accepted for one persona."""
    rows = conn.execute(
        """select distinct a.persona, a.person, b.person from identification a
           join identification b on b.persona = a.persona and b.person > a.person
           where a.state = :accepted and b.state = :accepted""",
        {"accepted": IdentificationState.ACCEPTED.value},
    )
    for persona, a, b in rows:
        yield _v(
            "persona_two_persons",
            (persona, a, b),
            f"persona {persona} je přijatě ztotožněná s více osobami: {a} i {b} (K13)",
        )


def _rule_identification_pair(conn: sqlite3.Connection) -> Iterator[Violation]:
    """What was decided about one persona and person is one record; one violation per pair of records."""
    rows = conn.execute(
        """select distinct a.persona, a.person, a.id, b.id from identification a
           join identification b on b.persona = a.persona and b.person = a.person and b.id > a.id"""
    )
    for persona, person, a, b in rows:
        yield _v("identification_pair", (a, b), f"{persona} a {person} mají dvě ztotožnění: {a} i {b}; smí být jedno")


def _rule_preferred_fact(conn: sqlite3.Connection) -> Iterator[Violation]:
    """At most one `preferred` per (person, kind, name kind) for `single` kinds (`multiple` may have more); one
    violation per pair of preferred facts."""
    rows = conn.execute(
        """select distinct a.person, a.kind, a.name_kind, a.id, b.id from fact a
           join fact b on b.person = a.person and b.kind = a.kind and b.name_kind is a.name_kind and b.id > a.id
           where a.single = 1 and a.preferred = 1 and b.preferred = 1"""
    )
    for person, kind, name_kind, a, b in rows:
        what = label(FactKind(kind))
        if name_kind is not None:
            what += f"/{label(NameKind(name_kind))}"
        yield _v("preferred_fact", (a, b), f"{person} má víc preferovaných faktů {what}: {a} i {b}; smí být jen jeden")


_PARENT = {Sex.M.value: "otce", Sex.F.value: "matky"}


def _rule_parent_candidates(conn: sqlite3.Connection) -> Iterator[Violation]:
    """Per child × parent sex (M, F) × biological: at most one preferred (one violation per pair of preferred),
    and exactly one while a candidate is not disproved (one violation for the whole group). A parent with sex U
    is not in any group (a warning for `check`)."""
    rows = conn.execute(
        """with cand as (
             select distinct pc.id, pc.child, p.sex, pc.preferred, pc.certainty from parent_child pc
             join person p on p.id = pc.parent
             where pc.kind = :biological and p.sex in (:m, :f)
           )
           select a.child, a.sex, a.id || :sep || b.id, 2 from cand a
           join cand b on b.child = a.child and b.sex = a.sex and b.id > a.id
           where a.preferred = 1 and b.preferred = 1
           union all
           select child, sex, group_concat(id, :sep), 0 from cand
           group by child, sex
           having sum(preferred) = 0 and sum(certainty != :disproved) > 0""",
        {
            "sep": _SEP,
            "biological": ParentKind.BIOLOGICAL.value,
            "m": Sex.M.value,
            "f": Sex.F.value,
            "disproved": Certainty.DISPROVED.value,
        },
    )
    for child, sex, rels, preferred in rows:
        ids = _split(rels)
        parent = _PARENT[sex]
        if preferred:
            message = f"{child} má víc preferovaných biologických {parent}: {_join(ids)}; smí být jen jeden"
        else:
            message = f"{child} nemá preferovaného biologického {parent} mezi kandidáty {_join(ids)}; nastav jednoho"
        yield _v("parent_candidates", ids, message)


def _rule_parent_cycle(conn: sqlite3.Connection) -> Iterator[Violation]:
    for persons in _cycles(conn.execute("select distinct parent, child from parent_child")):
        yield _v("parent_cycle", persons, f"cyklus v rodičích: {_join(persons)} jsou sami sobě předky")


def _rule_redirect_cycle(conn: sqlite3.Connection) -> Iterator[Violation]:
    """Redirects that never reach an end. An ID that exists ends a chain, whatever is redirected from it."""
    rows = conn.execute(
        """select distinct old, new from redirect d
           where new is not null and not exists (select 1 from entity e where e.id = d.old)"""
    )
    for ids in _cycles(rows):
        yield _v("redirect_cycle", ids, f"cyklus v přesměrováních: {_join(ids)} vedou v kruhu")


def _cycles(links: Iterable[tuple[str, str]]) -> Iterator[list[str]]:
    """A cycle = one strongly connected component of the graph with more than one node, or a node that links to
    itself; its members in ID order, like `Violation.ids`. Tarjan's algorithm in Python, linear in the links (a
    recursive CTE over the reachability closure took seconds on a wide pedigree)."""
    edges: dict[str, list[str]] = {}
    loops: set[str] = set()
    for source, target in links:
        edges.setdefault(source, []).append(target)
        if source == target:
            loops.add(source)
    for component in _components(edges):
        members = sorted(component, key=id_key)
        if len(members) > 1 or members[0] in loops:
            yield members


def _components(edges: dict[str, list[str]]) -> Iterator[list[str]]:
    """Strongly connected components (iterative Tarjan: a deep pedigree must not hit the recursion limit)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    for root in edges:
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            node, i = work.pop()
            if i == 0:
                index[node] = low[node] = len(index)
                stack.append(node)
                on_stack.add(node)
            successors = edges.get(node, [])
            if i < len(successors):
                work.append((node, i + 1))
                nxt = successors[i]
                if nxt not in index:
                    work.append((nxt, 0))
                elif nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
                continue
            if work:  # back in the caller: propagate the low link
                caller = work[-1][0]
                low[caller] = min(low[caller], low[node])
            if low[node] == index[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                yield component


def _rule_negative_evidence(conn: sqlite3.Connection) -> Iterator[Violation]:
    """A search as evidence (only a negated fact may have one, checked by the type) must be a thorough
    negative result."""
    rows = conn.execute(
        """select distinct fe.fact, fe.search from fact_evidence fe join search s on s.id = fe.search
           where not (s.result is :not_found and s.with_evidence = 1)""",
        {"not_found": SearchResult.NOT_FOUND.value},
    )
    for fact, search in rows:
        yield _v(
            "negative_evidence",
            (fact, search),
            f"negativní fakt {fact} stojí na hledání {search}, které nemá výsledek „nenalezeno“ s pokrytím „s doklady“",
        )


def _rule_persona_relation_scope(conn: sqlite3.Connection) -> Iterator[Violation]:
    """Relations only between personas of one record; between two family tree records of one source."""
    tree = ", ".join("?" * len(_TREE_KINDS))
    rows = conn.execute(
        f"""select distinct pr.persona, pr.target, s.record, t.record from persona_relation pr
            join persona s on s.id = pr.persona
            join persona t on t.id = pr.target
            left join record rs on rs.id = s.record
            left join record rt on rt.id = t.record
            where s.record != t.record
              and not coalesce(rs.kind in ({tree}) and rt.kind in ({tree}) and rs.source = rt.source, 0)""",
        _TREE_KINDS * 2,
    )
    for persona, target, record, target_record in rows:
        yield _v(
            "persona_relation_scope",
            (persona, target),
            f"persona {persona} ({record}) má vztah k personě {target} z jiného zápisu ({target_record}); "
            "vztah smí být jen v rámci zápisu, u stromu v rámci zdroje",
        )


def _rule_external_ref(conn: sqlite3.Connection) -> Iterator[Violation]:
    """`(source, external_ref)` unique; one violation per pair of records."""
    rows = conn.execute(
        """select distinct a.source, a.external_ref, a.id, b.id from record a
           join record b on b.source = a.source and b.external_ref = a.external_ref and b.id > a.id"""
    )
    for source, external_ref, a, b in rows:
        yield _v("external_ref", (a, b), f"zdroj {source} má odkaz {external_ref} u dvou zápisů: {a}, {b}")


def _rule_couple_order(conn: sqlite3.Connection) -> Iterator[Violation]:
    """`Person.couple_order` names couples in which the person is a partner, each once (`distinct`: the rows of
    a duplicated person file must not count twice)."""
    rows = conn.execute(
        """select r.src, r.dst, exists (
               select 1 from entity c join ref q on q.src = c.id
               where c.id = r.dst and c.kind = :couple and q.dst = r.src and q.field glob 'partners.*') as partner
           from ref r join person p on p.id = r.src
           where r.field glob 'couple_order.*' and exists (select 1 from entity e where e.id = r.dst)
           group by r.src, r.dst
           having count(distinct r.field) > 1 or not partner""",
        {"couple": EntityKind.COUPLE.value},
    )
    for person, couple, partner in rows:
        if partner:
            message = f"{person} má v pořadí manželství (couple_order) {couple} víckrát; smí tam být jen jednou"
        else:
            message = (
                f"{person} má v pořadí manželství (couple_order) {couple}, "
                f"ale to není pár, ve kterém je {person} partnerem"
            )
        yield _v("couple_order", (person, couple), message)


RULES: tuple[Rule, ...] = (
    _rule_invalid_file,
    _rule_duplicate_id,
    _rule_missing_ref,
    _rule_surname_stem,
    _rule_stem_in_two_surnames,
    _rule_fact_unidentified,
    _rule_persona_two_persons,
    _rule_identification_pair,
    _rule_preferred_fact,
    _rule_parent_candidates,
    _rule_parent_cycle,
    _rule_redirect_cycle,
    _rule_negative_evidence,
    _rule_persona_relation_scope,
    _rule_external_ref,
    _rule_couple_order,
)


def _v(rule: str, ids: Iterable[str], message: str, stem: str | None = None, hint: str = HINT) -> Violation:
    return Violation(rule=rule, ids=tuple(ids), message=message, hint=hint, stem=stem)


def _split(concat: str) -> list[str]:
    return sorted(set(concat.split(_SEP)), key=id_key)


def _join(items: Iterable[str]) -> str:
    return ", ".join(items)
