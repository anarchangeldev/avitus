"""Kinship of everybody to one person, in Czech („tvůj pradědeček“), plan 6, task 5.

Blood goes along preferred biological parents that are not disproved: `up` steps from the viewer to a common ancestor
and `down` steps from there, the fewest in all, then the fewest up. Beyond blood only the viewer's partner, the partner
of a blood relative and a blood relative of a partner have a name.
"""

import heapq
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Final, NamedTuple

from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Couple
from rodokmen.model.enums import Certainty, CoupleEventKind, ParentKind, Sex
from rodokmen.model.ids import PersonId, RelationshipId
from rodokmen.model.kinds import EntityKind
from rodokmen.rules.integrity import id_key
from rodokmen.storage.store import Store

UNCERTAIN: Final = " (nejisté)"
_MOST_PRA: Final = 4  # from five on the generation is said instead

type NameOf = Callable[[PersonId], str | None]


class Kin(Frozen):
    text: str
    uncertain: bool


class Noun(NamedTuple):
    first: str
    second: str  # the second case: „manželka tvého …“


# (a man, a woman)
_FATHER: Final = Noun("otec", "otce"), Noun("matka", "matky")
_GRANDFATHER: Final = Noun("dědeček", "dědečka"), Noun("babička", "babičky")
_SON: Final = Noun("syn", "syna"), Noun("dcera", "dcery")
_GRANDSON: Final = Noun("vnuk", "vnuka"), Noun("vnučka", "vnučky")
_BROTHER: Final = Noun("bratr", "bratra"), Noun("sestra", "sestry")
_HALF_BROTHER: Final = Noun("poloviční bratr", "polovičního bratra"), Noun("poloviční sestra", "poloviční sestry")
_UNCLE: Final = Noun("strýc", "strýce"), Noun("teta", "tety")
_NEPHEW: Final = Noun("synovec", "synovce"), Noun("neteř", "neteře")
_COUSIN: Final = Noun("bratranec", "bratrance"), Noun("sestřenice", "sestřenice")
_ANCESTOR: Final = Noun("předek", "předka"), Noun("předkyně", "předkyně")
_DESCENDANT: Final = Noun("potomek", "potomka"), Noun("potomek", "potomka")
_DISTANT: Final = (
    Noun("vzdálený příbuzný", "vzdáleného příbuzného"),
    Noun("vzdálená příbuzná", "vzdálené příbuzné"),
)
_HUSBAND: Final = Noun("manžel", "manžela"), Noun("manželka", "manželky")
_PARTNER: Final = Noun("partner", "partnera"), Noun("partnerka", "partnerky")
_SOMEBODY: Final = Noun("příbuzná osoba", "příbuzné osoby")  # the sex is not known
_YOU: Final = "ty"


class Term(NamedTuple):
    noun: Noun
    masculine: bool
    rest: str = ""  # „ v 8. generaci“, „ (společný předek …)“: after the whole phrase

    def first(self, address: bool) -> str:
        return f"{'tvůj ' if self.masculine else 'tvoje '}{self.noun.first}" if address else self.noun.first

    def second(self, address: bool) -> str:
        return f"{'tvého ' if self.masculine else 'tvé '}{self.noun.second}" if address else self.noun.second


def blood_term(up: int, down: int, sex: Sex, *, half: bool = False, common: str | None = None) -> Term:
    """The table of plan 6; `common` is the name of the common ancestor of distant relatives."""
    if sex is Sex.U:
        return Term(_SOMEBODY, masculine=False)
    nouns, pra, rest = _blood_nouns(up, down, half)
    if nouns is _DISTANT and common is not None:
        rest = f" (společný předek {common})"
    noun = nouns[0] if sex is Sex.M else nouns[1]
    prefix = "pra" * pra
    masculine = sex is Sex.M or nouns is _DESCENDANT
    return Term(Noun(prefix + noun.first, prefix + noun.second), masculine, rest)


def _blood_nouns(up: int, down: int, half: bool) -> tuple[tuple[Noun, Noun], int, str]:
    """For a man and a woman, how many times „pra“, and what follows."""
    pra = max(up, down) - 2
    match up, down:
        case 1, 0:
            return _FATHER, 0, ""
        case 0, 1:
            return _SON, 0, ""
        case 1, 1:
            return (_HALF_BROTHER if half else _BROTHER), 0, ""
        case 2, 2:
            return _COUSIN, 0, ""
        case _, 0:
            return (_ANCESTOR, 0, f" v {up}. generaci") if pra > _MOST_PRA else (_GRANDFATHER, pra, "")
        case 0, _:
            return (_DESCENDANT, 0, f" v {down}. generaci") if pra > _MOST_PRA else (_GRANDSON, pra, "")
        case _, 1 if pra <= _MOST_PRA:
            return _UNCLE, pra, ""
        case 1, _ if pra <= _MOST_PRA:
            return _NEPHEW, pra, ""
        case _:
            return _DISTANT, 0, ""


def partner_term(married: bool, sex: Sex) -> Term:
    if sex is Sex.U:
        return Term(_SOMEBODY, masculine=False)
    man, woman = _HUSBAND if married else _PARTNER
    return Term(man if sex is Sex.M else woman, masculine=sex is Sex.M)


class _Blood(NamedTuple):
    up: int
    down: int
    uncertain: bool

    @property
    def steps(self) -> int:
        return self.up + self.down


class _Bond(NamedTuple):
    partner: PersonId
    married: bool
    uncertain: bool


class _Choice(NamedTuple):
    """Ways to say one relation: fewer steps win, then blood, then the partner of a relative; then the lower ID."""

    steps: int
    rank: int
    uncertain: bool
    through: tuple[str, int, str]
    kin: Kin


class KinGraph:
    def __init__(
        self,
        sexes: Mapping[PersonId, Sex],
        parents: Iterable[tuple[PersonId, PersonId, bool]],
        couples: Iterable[tuple[PersonId, PersonId, bool, bool]],
    ) -> None:
        """`parents` are (child, parent, uncertain), `couples` (partner, partner, married, uncertain)."""
        self._sexes = sexes
        self._parents: dict[PersonId, dict[PersonId, bool]] = defaultdict(dict)
        self._children: dict[PersonId, dict[PersonId, bool]] = defaultdict(dict)
        for child, parent, uncertain in parents:
            self._parents[child][parent] = uncertain
            self._children[parent][child] = uncertain
        self._bonds: dict[PersonId, list[_Bond]] = defaultdict(list)
        for a, b, married, uncertain in couples:
            self._bonds[a].append(_Bond(b, married, uncertain))
            self._bonds[b].append(_Bond(a, married, uncertain))
        self._ancestors_of: dict[PersonId, dict[PersonId, tuple[int, bool]]] = {}
        self._blood_of: dict[PersonId, dict[PersonId, _Blood]] = {}

    @classmethod
    def of(cls, store: Store) -> "KinGraph":
        """The state of the database now; later changes are not seen."""
        sexes = {PersonId(str(id)): Sex(str(sex)) for id, sex in store.conn.execute("select id, sex from person")}
        links = store.conn.execute(
            "select child, parent, certainty from parent_child where kind = ? and preferred = 1 and certainty != ?",
            (ParentKind.BIOLOGICAL.value, Certainty.DISPROVED.value),
        )
        parents = [
            (PersonId(str(c)), PersonId(str(p)), certainty == Certainty.DISPUTED.value) for c, p, certainty in links
        ]
        ids = [
            str(id) for (id,) in store.conn.execute("select id from entity where kind = ?", (EntityKind.COUPLE.value,))
        ]
        couples: list[tuple[PersonId, PersonId, bool, bool]] = []
        for id in sorted(ids, key=id_key):
            couple = store.get_as(Couple, RelationshipId(id))
            if len(couple.partners) == 2 and couple.certainty is not Certainty.DISPROVED:
                married = any(
                    e.kind is CoupleEventKind.MARRIAGE and e.certainty is not Certainty.DISPROVED for e in couple.events
                )
                couples.append((*couple.partners, married, couple.certainty is Certainty.DISPUTED))
        return cls(sexes, parents, couples)

    def relations(self, viewer: PersonId, *, address: bool, name_of: NameOf) -> dict[PersonId, Kin]:
        """How everybody is related to `viewer`, in ID order; who is not, is missing. `address` speaks to the viewer.
        `name_of` gives the name of a common ancestor, None when it must not be said."""
        if viewer not in self._sexes:
            return {}
        found: dict[PersonId, list[_Choice]] = defaultdict(list)

        def add(who: PersonId, rank: int, steps: int, uncertain: bool, through: PersonId, text: str) -> None:
            kin = Kin(text=text + UNCERTAIN if uncertain else text, uncertain=uncertain)
            found[who].append(_Choice(steps, rank, uncertain, id_key(through), kin))

        for relative, blood in self._blood(viewer).items():
            if relative == viewer:
                add(viewer, 0, 0, False, viewer, _YOU)
                continue
            term = self._term(viewer, relative, blood, name_of)
            add(relative, 0, blood.steps, blood.uncertain, relative, term.first(address) + term.rest)
            for bond in self._bonds.get(relative, ()):
                own = partner_term(bond.married, self._sex(bond.partner))
                text = f"{own.noun.first} {term.second(address)}{term.rest}"
                if own.noun is _SOMEBODY:
                    text = own.first(address)
                add(bond.partner, 1, blood.steps + 1, blood.uncertain or bond.uncertain, relative, text)
        for bond in self._bonds.get(viewer, ()):
            partner = partner_term(bond.married, self._sex(bond.partner))
            add(bond.partner, 1, 1, bond.uncertain, viewer, partner.first(address))
            for relative, blood in self._blood(bond.partner).items():
                if relative == bond.partner:
                    continue
                term = self._term(bond.partner, relative, blood, name_of)
                text = f"{term.noun.first} {partner.second(address)}{term.rest}"
                if term.noun is _SOMEBODY:
                    text = term.first(address)
                add(relative, 2, blood.steps + 1, blood.uncertain or bond.uncertain, bond.partner, text)
        return {who: min(found[who], key=lambda c: c[:4]).kin for who in sorted(found, key=id_key)}

    def without(self, left_out: Collection[PersonId]) -> "KinGraph":
        """As if nobody knew of `left_out`, so no relation leads over them."""
        parents = [
            (child, parent, uncertain)
            for child, known in self._parents.items()
            for parent, uncertain in known.items()
            if child not in left_out and parent not in left_out
        ]
        couples = [
            (person, bond.partner, bond.married, bond.uncertain)
            for person, bonds in self._bonds.items()
            for bond in bonds
            if id_key(person) < id_key(bond.partner) and person not in left_out and bond.partner not in left_out
        ]
        return KinGraph({id: sex for id, sex in self._sexes.items() if id not in left_out}, parents, couples)

    def blood(self, viewer: PersonId) -> frozenset[PersonId]:
        """Everybody of one blood with the viewer, who is among them."""
        return frozenset(self._blood(viewer)) if viewer in self._sexes else frozenset()

    def partners(self, person: PersonId) -> tuple[PersonId, ...]:
        return tuple(bond.partner for bond in self._bonds.get(person, ()))

    def steps(self, viewer: PersonId) -> dict[PersonId, int]:
        """The fewest links (parent, child, partner) from the viewer to everybody they lead to."""
        found = {viewer: 0}
        queue = [viewer]
        for who in queue:  # grows while walked
            for near in (*self._parents.get(who, ()), *self._children.get(who, ()), *self.partners(who)):
                if near not in found:
                    found[near] = found[who] + 1
                    queue.append(near)
        return found

    def _sex(self, person: PersonId) -> Sex:
        return self._sexes.get(person, Sex.U)

    def _term(self, viewer: PersonId, relative: PersonId, blood: _Blood, name_of: NameOf) -> Term:
        half = (blood.up, blood.down) == (1, 1) and self._other_parents_differ(viewer, relative)
        common = None
        if _blood_nouns(blood.up, blood.down, half)[0] is _DISTANT:
            names = (name_of(ancestor) for ancestor in self._common(viewer, relative, blood))
            common = next((name for name in names if name), None)
        return blood_term(blood.up, blood.down, self._sex(relative), half=half, common=common)

    def _other_parents_differ(self, a: PersonId, b: PersonId) -> bool:
        """Of siblings: only when all their parents are known; else nobody can say they are half siblings."""
        one, two = self._parents.get(a, {}).keys(), self._parents.get(b, {}).keys()
        return len(one) == len(two) == 2 and len(one & two) == 1

    def _common(self, a: PersonId, b: PersonId, blood: _Blood) -> list[PersonId]:
        """The common ancestors at the distance of `blood`, those over certain links first."""
        ups, downs = self._ancestors(a), self._ancestors(b)
        both = [p for p, (steps, _) in ups.items() if steps == blood.up and downs.get(p, (-1,))[0] == blood.down]
        return sorted(both, key=lambda p: (ups[p][1] or downs[p][1], id_key(p)))

    def _ancestors(self, person: PersonId) -> dict[PersonId, tuple[int, bool]]:
        """The person and their ancestors: the fewest steps up, and whether every such way is uncertain."""
        known = self._ancestors_of.get(person)
        if known is not None:
            return known
        found = {person: (0, False)}
        level = {person: False}
        steps = 0
        while level:
            steps += 1
            above: dict[PersonId, bool] = {}
            for child, uncertain in level.items():
                for parent, link in self._parents.get(child, {}).items():
                    if parent not in found:
                        above[parent] = above.get(parent, True) and (uncertain or link)
            found |= {parent: (steps, uncertain) for parent, uncertain in above.items()}
            level = above
        self._ancestors_of[person] = found
        return found

    def _blood(self, viewer: PersonId) -> dict[PersonId, _Blood]:
        """Everybody of one blood with the viewer, at the nearest."""
        known = self._blood_of.get(viewer)
        if known is not None:
            return known
        found: dict[PersonId, _Blood] = {}
        heap = [(up, up, uncertain, id) for id, (up, uncertain) in self._ancestors(viewer).items()]
        heapq.heapify(heap)
        while heap:  # the first time somebody comes out is their nearest way: a step down never makes a way shorter
            steps, up, uncertain, who = heapq.heappop(heap)
            if who in found:
                continue
            found[who] = _Blood(up, steps - up, uncertain)
            for child, link in self._children.get(who, {}).items():
                if child not in found:
                    heapq.heappush(heap, (steps + 1, up, uncertain or link, child))
        for sibling, blood in found.items():
            if (blood.up, blood.down) == (1, 1):  # a full one is so only when both parents are
                links = [
                    self._parents[who][parent]
                    for parent in self._common(viewer, sibling, blood)
                    for who in (viewer, sibling)
                ]
                found[sibling] = blood._replace(uncertain=any(links))
        self._blood_of[viewer] = found
        return found
