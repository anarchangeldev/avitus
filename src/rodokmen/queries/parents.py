"""Who may be the parents of a person: every pair side by side, what speaks for it, what against and what would decide.

The order says only what the data say (impossible last, then by the certainty somebody gave the links); it is no
probability, and the command never changes the preferred parents.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import timedelta
from itertools import chain
from typing import Final

from rodokmen.given_names import is_variant
from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, Couple, CoupleEvent, EventFact, NameFact, ParentChild, Person
from rodokmen.model.dates import GenDate, YearRange
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    DateQuality,
    FactKind,
    IdentificationState,
    ParentKind,
    PersonaRole,
    ReasoningState,
    RecordKind,
    Sex,
)
from rodokmen.model.ids import EntityId, PersonId, PlaceId, ReasoningId, RelationshipId, SurnameId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import Reasoning
from rodokmen.model.sources import Persona, Record
from rodokmen.model.text import mark_targets, replace_marks
from rodokmen.model.values import PlaceRef
from rodokmen.output import Output
from rodokmen.queries.absence import Looks, Village
from rodokmen.queries.calendar import HistoricEvent, renumbering
from rodokmen.queries.facts import AnyFact, best_fact
from rodokmen.queries.godparents import SPONSOR_ROLE
from rodokmen.queries.houses import house_key
from rodokmen.queries.lands import land_of
from rodokmen.queries.life_dates import (
    CHILDHOOD_DAYS,
    LAST_CHILD_DAYS,
    PREGNANCY_DAYS,
    before,
    event_days,
    months_apart,
)
from rodokmen.queries.names import related_stems
from rodokmen.queries.next_step import KnownBooks
from rodokmen.queries.person import marriage_of
from rodokmen.queries.views import PersonRef, person_ref, when_where
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import column, each, find, find_fact
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.text_norm import normalize

_KINDS: Final = (ParentKind.BIOLOGICAL, ParentKind.PUTATIVE, ParentKind.UNKNOWN)
_CERTAINTIES: Final = tuple(Certainty)  # from the surest
_USUAL_AGE: Final = {Sex.M: (20, 60), Sex.F: (17, 45)}  # outside it rare, not impossible
_TOWNS: Final = 3
_CHILDHOOD: Final = 10  # years a child most often died in
_LAST_THINGS: Final = (FactKind.DEATH, FactKind.BURIAL, FactKind.MEMORIAL)
_DAYS_OF_YEAR: Final = 365.25


class Reason(Frozen):
    text: str
    ids: tuple[str, ...]  # what it stands on


class CandidateParent(Frozen):
    person: PersonRef
    sex: Sex
    link: RelationshipId | None  # None = only asked about
    certainty: Certainty | None
    preferred: bool
    evidence: tuple[str, ...]
    age: str | None  # at the birth of the child

    def as_text(self) -> str:
        years = f" ({self.person.years})" if self.person.years else ""
        state = "bez vazby v datech" if self.link is None else ""
        if self.certainty is not None:
            state = f"{label(self.certainty)}{', dnes zvolený rodič' if self.preferred else ''}, {self.link}"
        age = f", při narození {self.age}" if self.age else ""
        return f"{self.person.name}{years} {self.person.id}: {state}{age}"


class Pair(Frozen):
    parents: tuple[CandidateParent, ...]
    wedding: str | None
    impossible: tuple[Reason, ...]
    against: tuple[Reason, ...]
    cleared: tuple[Reason, ...]  # what would speak against, and does not
    supporting: tuple[Reason, ...]
    baptism: tuple[Village, ...]  # where it would be, were they the parents, and how well it was searched


class _Here(Frozen):
    """That somebody was in a place."""

    what: str
    id: str
    house: str | None = None
    year: int | None = None


class Thought(Frozen):
    reasoning: ReasoningId
    about: tuple[PersonId, ...]  # which of the candidates
    text: str


class ParentsOutput(Output):
    child: PersonRef
    birth: str | None
    documented_birth: tuple[str, ...]  # the records of a birth or baptism somebody read
    pairs: tuple[Pair, ...]
    disproved: tuple[PersonRef, ...]
    childhood: Village | None  # how well its burial as a child was searched, when the baptism is documented
    thoughts: tuple[Thought, ...]

    def as_text(self) -> str:
        head = f"Kdo může být rodič: {self.child.name} ({self.child.id}){f', * {self.birth}' if self.birth else ''}"
        lines = [head]
        for n, pair in enumerate(self.pairs, 1):
            lines += ["", f"{n}. možnost{' – podle dat nemožná' if pair.impossible else ''}"]
            lines += [p.as_text() for p in pair.parents]
            lines += [f"svatba: {pair.wedding}"] if pair.wedding else []
            for sign, reasons in (
                ("nemožné", pair.impossible),
                ("proti", pair.against),
                ("námitka padla", pair.cleared),
                ("pro", pair.supporting),
            ):
                lines += [f"  {sign}: {r.text} ({', '.join(r.ids)})" for r in reasons]
            lines += [f"  křest hledat, {village.as_text().strip()}" for village in pair.baptism]
        if not self.pairs:
            lines.append("V datech nemá žádného možného rodiče.")
        if self.disproved:
            lines += ["", f"Vyvrácení: {', '.join(f'{p.name} ({p.id})' for p in self.disproved)}"]
        if self.documented_birth:
            lines += ["", f"Narození už doložené je, rodiče by měl říkat zápis: {', '.join(self.documented_birth)}"]
            if self.childhood is not None:
                deaths = self.childhood.as_text().strip()
                lines.append(f"Nezemřelo to dítě malé? Pak je křest někoho jiného. Úmrtí hledat, {deaths}")
        elif self.pairs:
            lines += ["", "Rozhodl by zápis o křtu dítěte s rodiči; zatím ho nikdo nečetl."]
        for thought in self.thoughts:
            lines += ["", f"Úvaha {thought.reasoning} ({', '.join(thought.about)}): {thought.text}"]
        return "\n".join(lines)


def parents(store: Store, child: PersonId, also: Sequence[PersonId]) -> ParentsOutput:
    """The candidates are the not disproved parents of the data and the persons `also` asked about."""
    return _Reader(store, child).read(also)


class _Reader:
    def __init__(self, store: Store, child: PersonId) -> None:
        store.get_as(Person, child)
        self._store = store
        self._child = child
        self._links = tuple(each(store, EntityKind.PARENT_CHILD, ParentChild))
        self._couples = tuple(
            c for c in each(store, EntityKind.COUPLE, Couple) if c.certainty is not Certainty.DISPROVED
        )
        self._books = KnownBooks(store)
        self._looks = Looks(store, self._books)
        self._facts: dict[PersonId, list[AnyFact]] = {}
        self._born = event_days(store, child, FactKind.BIRTH)
        self._sponsors: dict[PersonId, dict[SurnameId, Persona]] = {}

    def read(self, also: Sequence[PersonId]) -> ParentsOutput:
        mine = [x for x in self._links if x.child == self._child and x.kind in _KINDS]
        links = {x.parent: x for x in mine if x.certainty is not Certainty.DISPROVED}
        asked = [p for p in dict.fromkeys(also) if p not in links and p != self._child]
        pairs = [self._pair(people, links) for people in self._pairs([*links, *asked], links)]
        birth = self._best(self._child, FactKind.BIRTH)
        candidates = (*links, *asked)
        return ParentsOutput(
            child=person_ref(self._store, self._child),
            birth=when_where(self._store, birth.value.date, birth.value.place)
            if isinstance(birth, EventFact)
            else None,
            documented_birth=self._documented_birth(),
            pairs=tuple(sorted(pairs, key=_order)),
            disproved=tuple(
                person_ref(self._store, x.parent)
                for x in mine
                if x.certainty is Certainty.DISPROVED and x.parent not in candidates
            ),
            childhood=self._childhood(),
            thoughts=self._thoughts(candidates),
        )

    def _pairs(self, people: Sequence[PersonId], links: dict[PersonId, ParentChild]) -> list[tuple[PersonId, ...]]:
        """A man and a woman who are a couple, or whom the same evidence names; whoever is left stands alone."""
        found: list[tuple[PersonId, ...]] = []
        sexes = {p: self._store.get_as(Person, p).sex for p in people}
        women = [p for p in people if sexes[p] is Sex.F]
        men = [p for p in people if sexes[p] is Sex.M]
        married = {(m, w) for m in men for w in women if any({m, w} <= set(c.partners) for c in self._couples)}
        wives = {w for _, w in married}
        for man in men:
            of_couple = [w for w in women if (man, w) in married]
            named = [
                w
                for w in women
                if w not in wives and {man, w} <= links.keys() and links[man].evidence == links[w].evidence
            ]
            found += [(man, w) for w in of_couple or named]
        paired = {p for pair in found for p in pair}
        return [*found, *((p,) for p in people if p not in paired)]

    def _pair(self, people: tuple[PersonId, ...], links: dict[PersonId, ParentChild]) -> Pair:
        couple = next((c for c in self._couples if len(people) == 2 and set(people) == set(c.partners)), None)
        wedding = self._wedding(couple) if couple is not None else None
        siblings = self._children(people)
        impossible: list[Reason] = []
        against: list[Reason] = []
        cleared: list[Reason] = []
        supporting: list[Reason] = []
        for person in people:
            sure, odd = self._ages(person)
            impossible += sure
            against += odd
            against += self._other_name(person)
        if couple is not None and wedding is not None and (late := self._late_wedding(couple, wedding)) is not None:
            against.append(late)
        self._among_siblings(siblings, impossible, against, cleared, supporting)
        supporting += self._places(people, siblings, wedding, couple)
        supporting += self._same_work(people)
        supporting += self._same_sponsors(siblings)
        return Pair(
            parents=tuple(self._candidate(p, links.get(p)) for p in people),
            wedding=when_where(self._store, wedding.date, wedding.place) or None if wedding is not None else None,
            impossible=tuple(impossible),
            against=tuple(against),
            cleared=tuple(cleared),
            supporting=tuple(supporting),
            baptism=() if self._documented_birth() else self._baptism(people, siblings, wedding),
        )

    def _wedding(self, couple: Couple) -> CoupleEvent | None:
        """The marriage of the couple, or the entry of it nobody has made an event of."""
        if (event := marriage_of(couple)) is not None:
            return event
        records = (find(self._store, Record, e.record) for e in couple.evidence)
        entry = next((r for r in records if r is not None and r.kind is RecordKind.MARRIAGE), None)
        if entry is None:
            return None
        return CoupleEvent(
            kind=CoupleEventKind.MARRIAGE, date=entry.date, place=entry.place, certainty=couple.certainty
        )

    # --- the candidates --------------------------------------------------------------------------------------

    def _candidate(self, person: PersonId, link: ParentChild | None) -> CandidateParent:
        return CandidateParent(
            person=person_ref(self._store, person),
            sex=self._store.get_as(Person, person).sex,
            link=link.id if link else None,
            certainty=link.certainty if link else None,
            preferred=link.preferred if link else False,
            evidence=tuple(dict.fromkeys(str(e.record) for e in link.evidence)) if link else (),
            age=_age_text(self._age(person)),
        )

    def _age(self, person: PersonId) -> tuple[int, int, bool] | None:
        """The youngest and the oldest they can have been, and whether a date is only approximate."""
        born, theirs = self._date(self._child), self._date(person)
        days, their_days = born.bounds() if born else None, theirs.bounds() if theirs else None
        if born is None or theirs is None or days is None or their_days is None:
            return None
        if None in (days.earliest, days.latest, their_days.earliest, their_days.latest):
            return None
        assert days.earliest and days.latest and their_days.earliest and their_days.latest  # for the type checker
        youngest = int((days.earliest - their_days.latest).days // _DAYS_OF_YEAR)
        oldest = int((days.latest - their_days.earliest).days // _DAYS_OF_YEAR)
        return youngest, oldest, any(d.quality is not DateQuality.STATED for d in (born, theirs))

    def _ages(self, person: PersonId) -> tuple[list[Reason], list[Reason]]:
        """What no reading of the dates allows (as `check` says it), and an age that is only rare."""
        if self._born is None:
            return [], []
        sex = self._store.get_as(Person, person).sex
        name = person_ref(self._store, person).name
        fact, born = self._born
        death, birth = event_days(self._store, person, FactKind.DEATH), event_days(self._store, person, FactKind.BIRTH)
        sure: list[Reason] = []
        wait = timedelta(days=0 if sex is Sex.F else PREGNANCY_DAYS)
        if death is not None and before(death[1].latest, born.earliest, wait):
            sure.append(Reason(text=f"{name} zemřel(a) před narozením dítěte", ids=(death[0], fact)))
        if birth is not None and before(born.latest, birth[1].earliest, timedelta(days=-CHILDHOOD_DAYS)):
            sure.append(Reason(text=f"{name} měl(a) při narození dítěte méně než 12 let", ids=(birth[0], fact)))
        too_old = timedelta(days=LAST_CHILD_DAYS)
        if birth is not None and sex is Sex.F and before(birth[1].latest, born.earliest, too_old):
            sure.append(Reason(text=f"{name} by bylo přes 51 let", ids=(birth[0], fact)))
        if sure or birth is None or (age := self._age(person)) is None or sex not in _USUAL_AGE:
            return sure, []
        youngest, oldest = _USUAL_AGE[sex]
        if age[1] < youngest or age[0] > oldest:
            text = f"{name}: neobvyklý věk rodiče, {_age_text(age)}"
            return [], [Reason(text=text, ids=(birth[0], fact))]
        return [], []

    def _other_name(self, person: PersonId) -> list[Reason]:
        """A father is expected to bear the surname of the child; the spelling matters, one family is told by it."""
        if self._store.get_as(Person, person).sex is not Sex.M:
            return []
        mine, theirs = self._birth_name(self._child), self._birth_name(person)
        if mine is None or theirs is None or theirs[0] == mine[0]:
            return []
        if surname_stem(theirs[0]) in related_stems(self._store, surname_stem(mine[0])):
            return []
        return [Reason(text=f"jiné příjmení: otec {theirs[0]}, dítě {mine[0]}", ids=(theirs[1], mine[1]))]

    def _birth_name(self, person: PersonId) -> tuple[str, str] | None:
        fact = self._best(person, FactKind.NAME)
        return (fact.value.name.surname, fact.id) if isinstance(fact, NameFact) and fact.value.name.surname else None

    def _late_wedding(self, couple: Couple, wedding: CoupleEvent) -> Reason | None:
        bounds = wedding.date.bounds() if wedding.date is not None else None
        if bounds is None or self._born is None or not before(self._born[1].latest, bounds.earliest, timedelta(0)):
            return None
        return Reason(text="svatba až po narození dítěte", ids=(couple.id, self._born[0]))

    # --- their other children --------------------------------------------------------------------------------

    def _children(self, people: tuple[PersonId, ...]) -> list[PersonId]:
        """Other children both have; a link that is not sure counts too, the reason names the child."""
        of = [
            {x.child for x in self._links if x.parent == p and x.certainty is not Certainty.DISPROVED} for p in people
        ]
        common = set[PersonId].intersection(*of) - {self._child}
        return sorted(common, key=id_key)

    def _among_siblings(
        self,
        siblings: list[PersonId],
        impossible: list[Reason],
        against: list[Reason],
        cleared: list[Reason],
        supporting: list[Reason],
    ) -> None:
        if self._born is None:
            return
        fact, born = self._born
        near: list[tuple[int, PersonId]] = []
        for sibling in siblings:
            theirs = event_days(self._store, sibling, FactKind.BIRTH)
            name = person_ref(self._store, sibling)
            who = f"{name.name}{f' ({name.years})' if name.years else ''}"
            if theirs is not None and months_apart(born, theirs[1]):
                text = f"{who} se narodil(a) jen pár měsíců od dítěte"
                impossible.append(Reason(text=text, ids=(sibling, theirs[0], fact)))
            if self._same_given(sibling):
                (against if (reason := self._namesake(sibling, who))[0] else cleared).append(reason[1])
            if theirs is not None and theirs[1].earliest is not None and born.earliest is not None:
                near.append(((theirs[1].earliest - born.earliest).days, sibling))
        older = max((x for x in near if x[0] < 0), default=None)
        younger = min((x for x in near if x[0] > 0), default=None)
        if older is not None and younger is not None and younger[0] - older[0] < 10 * _DAYS_OF_YEAR:
            names = " a ".join(f"{(p := person_ref(self._store, x[1])).name} ({p.years})" for x in (older, younger))
            supporting.append(Reason(text=f"zapadá mezi jejich děti: {names}", ids=(older[1], younger[1])))

    def _same_given(self, sibling: PersonId) -> bool:
        mine, theirs = self._given(self._child), self._given(sibling)
        return bool(mine and theirs) and (mine == theirs or is_variant(mine, theirs))

    def _given(self, person: PersonId) -> str:
        fact = self._best(person, FactKind.NAME)
        given = fact.value.name.given if isinstance(fact, NameFact) else None
        return next(iter(normalize(given or "").split()), "")

    def _namesake(self, sibling: PersonId, who: str) -> tuple[bool, Reason]:
        """Whether a child of the same name speaks against: not when one of the two died before the other was born."""
        assert self._born is not None
        death, birth = (event_days(self._store, sibling, k) for k in (FactKind.DEATH, FactKind.BIRTH))
        if death is not None and before(death[1].latest, self._born[1].earliest, timedelta(0)):
            text = f"stejně pojmenovaný {who} zemřel dřív, jméno mohli dát znovu"
            return False, Reason(text=text, ids=(sibling, death[0]))
        mine = event_days(self._store, self._child, FactKind.DEATH)
        if mine is not None and birth is not None and before(mine[1].latest, birth[1].earliest, timedelta(0)):
            return False, Reason(text=f"{who} dostal jméno až po smrti dítěte", ids=(sibling, birth[0]))
        text = f"mají dítě stejného jména {who} a jeho dřívější úmrtí neznáme; není to totéž dítě?"
        return True, Reason(text=text, ids=(sibling,))

    # --- what they share with the child ---------------------------------------------------------------------

    def _places(
        self, people: tuple[PersonId, ...], siblings: list[PersonId], wedding: CoupleEvent | None, couple: Couple | None
    ) -> list[Reason]:
        mine: dict[PlaceId, list[_Here]] = defaultdict(list)
        for fact, ref in self._lived(self._child):
            if ref.place is not None and not self._books.is_wide(ref.place):
                mine[ref.place].append(
                    _Here(what=label(fact.kind), id=fact.id, house=ref.house_number, year=_year(fact))
                )
        theirs: dict[PlaceId, list[_Here]] = defaultdict(list)
        for person in people:
            for fact, ref in self._lived(person):
                if ref.place is not None and ref.place in mine:
                    who = person_ref(self._store, person).name
                    theirs[ref.place].append(
                        _Here(what=f"{label(fact.kind)} {who}", id=fact.id, house=ref.house_number, year=_year(fact))
                    )
        for sibling in siblings:
            birth = self._best(sibling, FactKind.BIRTH)
            ref = birth.value.place if isinstance(birth, EventFact) else None
            if birth is not None and ref is not None and ref.place is not None and ref.place in mine:
                who = person_ref(self._store, sibling).name
                theirs[ref.place].append(
                    _Here(what=f"narození dítěte {who}", id=birth.id, house=ref.house_number, year=_year(birth))
                )
        held = wedding.place.place if wedding is not None and wedding.place is not None else None
        if couple is not None and held is not None and held in mine:
            theirs[held].append(_Here(what="svatba", id=couple.id))
        found: list[Reason] = []
        for place, here in theirs.items():
            same = [(m, t) for m in mine[place] for t in here if m.house and t.house and _same_house(m.house, t.house)]
            what = f"stejný dům č. {same[0][1].house}" if same else "stejná obec"
            where = when_where(self._store, None, PlaceRef(place=place))
            text = f"{what}, {where}: dítě {_words(x.what for x in mine[place])}; oni {_words(x.what for x in here)}"
            if (event := self._renumbered(place, same)) is not None:
                text += f" (pozor, v letech {event.years} se domy někde přečíslovaly: může to být jiný dům, ověř)"
            found.append(Reason(text=text, ids=tuple(dict.fromkeys(x.id for x in chain(mine[place], here)))))
        return found

    def _renumbered(self, place: PlaceId, same: list[tuple[_Here, _Here]]) -> HistoricEvent | None:
        """When no two of the records with the number are surely from one numbering."""
        land = land_of(self._store, place)
        between = [renumbering(land, m.year, t.year) for m, t in same if m.year is not None and t.year is not None]
        return None if None in between else next(iter(between), None)

    def _lived(self, person: PersonId) -> list[tuple[EventFact | AttributeFact, PlaceRef]]:
        """Where the person belonged; the death and what follows it may be anywhere, the baptism of a parent too."""
        after = _LAST_THINGS if person == self._child else ()
        return [
            (f, f.value.place)
            for f in self._facts_of(person)
            if isinstance(f, EventFact | AttributeFact) and f.value.place is not None and f.kind not in after
        ]

    def _same_work(self, people: tuple[PersonId, ...]) -> list[Reason]:
        mine = {normalize(t): i for t, i in self._work(self._child)}
        return [
            Reason(text=f"stejné řemeslo: {text}", ids=(id, mine[normalize(text)]))
            for person in people
            for text, id in self._work(person)
            if normalize(text) in mine
        ]

    def _work(self, person: PersonId) -> list[tuple[str, str]]:
        facts = self._facts_of(person)
        return [
            (f.value.text, f.id)
            for f in facts
            if isinstance(f, AttributeFact) and f.kind is FactKind.OCCUPATION and f.value.text
        ]

    def _same_sponsors(self, siblings: list[PersonId]) -> list[Reason]:
        """A godparent of the child whose family stood godparent to a sibling too."""
        mine = self._sponsors_of(self._child)
        found: list[Reason] = []
        for sibling in siblings:
            theirs = self._sponsors_of(sibling)
            for surname in mine.keys() & theirs.keys():
                who = person_ref(self._store, sibling).name
                name = mine[surname].names[0].original
                text = f"kmotr(a) {name}, stejné příjmení má kmotr u dítěte {who}"
                found.append(Reason(text=text, ids=(mine[surname].id, theirs[surname].id)))
        return found

    def _sponsors_of(self, person: PersonId) -> dict[SurnameId, Persona]:
        if person not in self._sponsors:
            found: dict[SurnameId, Persona] = {}
            query = "select persona from identification where person = ? and state = ?"
            for id in column(self._store, query, person, IdentificationState.ACCEPTED.value):
                baptised = find(self._store, Persona, id)
                if baptised is None or baptised.role is not PersonaRole.CHILD:
                    continue
                for other in column(self._store, "select id from persona where record = ?", baptised.record):
                    sponsor = find(self._store, Persona, other)
                    if sponsor is not None and sponsor.role in SPONSOR_ROLE:
                        found |= {n.surname_id: sponsor for n in sponsor.names if n.surname_id is not None}
            self._sponsors[person] = found
        return self._sponsors[person]

    # --- what would decide ----------------------------------------------------------------------------------

    def _documented_birth(self) -> tuple[str, ...]:
        found = (
            str(e.record)
            for f in self._facts_of(self._child)
            if f.kind in (FactKind.BIRTH, FactKind.BAPTISM) and f.certainty is Certainty.DOCUMENTED
            for e in f.evidence
            if isinstance(e, EvidenceRef)
        )
        return tuple(dict.fromkeys(found))

    def _baptism(
        self, people: tuple[PersonId, ...], siblings: list[PersonId], wedding: CoupleEvent | None
    ) -> tuple[Village, ...]:
        """In the villages of the pair, those of their children first; not where one of them died."""
        birth = self._date(self._child)
        bounds = birth.bounds() if birth is not None else None
        name = self._birth_name(self._child)
        if bounds is None or bounds.earliest is None or bounds.latest is None or name is None:
            return ()
        births = [f for s in siblings if isinstance(f := self._best(s, FactKind.BIRTH), EventFact)]
        refs = [
            *(f.value.place for f in births),
            wedding.place if wedding is not None else None,
            *(ref for p in people for f, ref in self._lived(p) if f.kind not in _LAST_THINGS),
        ]
        towns = dict.fromkeys(
            r.place for r in refs if r is not None and r.place is not None and not self._books.is_wide(r.place)
        )
        years = YearRange(start=bounds.earliest.year, end=bounds.latest.year)
        looked = (self._looks.village(t, RecordKind.BIRTH, years, [name[0]], [self._child]) for t in towns)
        return tuple(looked)[:_TOWNS]

    def _childhood(self) -> Village | None:
        """The baptism may be of a namesake who died small: the deaths of the village in the years after
        it."""
        birth, name = self._best(self._child, FactKind.BIRTH), self._birth_name(self._child)
        place = birth.value.place.place if isinstance(birth, EventFact) and birth.value.place is not None else None
        born = _year(birth) if birth is not None else None
        if not self._documented_birth() or place is None or born is None or name is None or self._books.is_wide(place):
            return None
        return self._looks.village(
            place, RecordKind.DEATH, YearRange(start=born, end=born + _CHILDHOOD), [name[0]], [self._child]
        )

    def _thoughts(self, candidates: Iterable[PersonId]) -> tuple[Thought, ...]:
        """Reasonings that hold and speak of the child and of one of the candidates, the newest first."""
        wanted = set(candidates)
        found: list[Thought] = []
        for reasoning in each(self._store, EntityKind.REASONING, Reasoning):
            named = {*reasoning.about, *mark_targets(reasoning.text)}
            about = tuple(p for p in sorted(wanted, key=id_key) if p in named)
            if reasoning.state is ReasoningState.VALID and self._child in named and about:
                text = replace_marks(reasoning.text, _mark)
                found.append(Thought(reasoning=reasoning.id, about=about, text=text))
        return tuple(reversed(found))

    # --- reading --------------------------------------------------------------------------------------------

    def _facts_of(self, person: PersonId) -> list[AnyFact]:
        if person not in self._facts:
            ids = column(self._store, "select id from fact where person = ? and negated = 0", person)
            facts = (find_fact(self._store, i) for i in ids)
            self._facts[person] = [f for f in facts if f is not None and f.certainty is not Certainty.DISPROVED]
        return self._facts[person]

    def _best(self, person: PersonId, kind: FactKind) -> AnyFact | None:
        return best_fact(self._store, [f for f in self._facts_of(person) if f.kind is kind])

    def _date(self, person: PersonId) -> GenDate | None:
        birth = self._best(person, FactKind.BIRTH)
        return birth.value.date if isinstance(birth, EventFact) else None


def _order(pair: Pair) -> tuple[bool, int, bool, str]:
    ranks = [_CERTAINTIES.index(p.certainty) for p in pair.parents if p.certainty is not None]
    rank = max(ranks, default=len(_CERTAINTIES))
    return bool(pair.impossible), rank, not any(p.preferred for p in pair.parents), pair.parents[0].person.id


def _age_text(age: tuple[int, int, bool] | None) -> str | None:
    if age is None:
        return None
    youngest, oldest, vague = age
    years = str(youngest) if youngest == oldest else f"{youngest}–{oldest}"
    return f"{'asi ' if vague else ''}{years} let"


def _same_house(one: str, other: str) -> bool:
    return house_key(one) == house_key(other)


def _year(fact: AnyFact) -> int | None:
    date = fact.value.date if isinstance(fact, EventFact | AttributeFact) else None
    return date.start.year if date is not None and date.start is not None else None


def _words(items: Iterable[str]) -> str:
    return ", ".join(dict.fromkeys(items))


def _mark(id: EntityId, text: str | None, form: str | None) -> str:
    return f"{text or form} ({id})" if text or form else str(id)
