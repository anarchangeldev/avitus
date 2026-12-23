"""The rules of `ideas`, one function each (the ideas of the old `napady.py` that the model can prove)."""

from collections import defaultdict
from collections.abc import Callable, Iterator
from datetime import date
from enum import StrEnum
from typing import NamedTuple

from rodokmen.model.common import Place, Surname
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact
from rodokmen.model.enums import Certainty, FactKind, NameKind, Sex
from rodokmen.model.ids import PersonId, PlaceId, SurnameId
from rodokmen.queries.idea_data import (
    IdeaData,
    IdeaPerson,
    Support,
    Wedding,
    exact_year,
    fact_support,
    support_of,
)
from rodokmen.queries.lineage import kekule

_TRADES = (FactKind.OCCUPATION, FactKind.SOCIAL_STATUS)
_EPIDEMICS = {
    1771: "hladomor",
    1772: "hladomor a tyfus",
    1805: "tyfus",
    1831: "cholera",
    1832: "cholera",
    1836: "cholera",
    1849: "cholera",
    1850: "cholera",
    1855: "cholera",
    1866: "cholera a prusko-rakouská válka",
    1873: "cholera",
    1918: "španělská chřipka",
    1919: "španělská chřipka",
}


class IdeaKind(StrEnum):
    BORN_BEFORE_MARRIAGE = "born_before_marriage"
    BORN_SOON_AFTER = "born_soon_after"
    NINE_MONTHS = "nine_months"
    YOUNG_MARRIAGE = "young_marriage"
    OLD_MARRIAGE = "old_marriage"
    AGE_GAP = "age_gap"
    MANY_MARRIAGES = "many_marriages"
    LONG_LIFE = "long_life"
    MOTHER_DIED = "mother_died"
    EPIDEMIC = "epidemic"
    BORN_AT_CHRISTMAS = "born_at_christmas"
    SAME_HOUSE = "same_house"
    ANCESTOR_TWICE = "ancestor_twice"
    OLDEST = "oldest"
    TRADES = "trades"


TITLES = {
    IdeaKind.BORN_BEFORE_MARRIAGE: "Dítě narozené před svatbou",
    IdeaKind.BORN_SOON_AFTER: "Svatba na poslední chvíli",
    IdeaKind.NINE_MONTHS: "Přesná trefa (asi 9 měsíců po svatbě)",
    IdeaKind.YOUNG_MARRIAGE: "Velmi mladý sňatek",
    IdeaKind.OLD_MARRIAGE: "Sňatek ve zralém věku",
    IdeaKind.AGE_GAP: "Velký věkový rozdíl manželů",
    IdeaKind.MANY_MARRIAGES: "Více sňatků",
    IdeaKind.LONG_LIFE: "Dlouhověkost",
    IdeaKind.MOTHER_DIED: "Matka zemřela krátce po porodu",
    IdeaKind.EPIDEMIC: "Úmrtí v roce epidemie nebo války",
    IdeaKind.BORN_AT_CHRISTMAS: "Narození o Vánocích",
    IdeaKind.SAME_HOUSE: "Rod v jednom domě",
    IdeaKind.ANCESTOR_TWICE: "Předek v rodokmenu vícekrát",
    IdeaKind.OLDEST: "Nejstarší doložení předci",
    IdeaKind.TRADES: "Řemesla a postavení v rodech",
}


class Found(NamedTuple):
    kind: IdeaKind
    text: str  # `{0}`, `{1}` stand for the persons
    persons: tuple[IdeaPerson, ...]
    support: Support


def _full_years(start: date, end: date) -> int:
    return end.year - start.year - ((end.month, end.day) < (start.month, start.day))


def _found(data: IdeaData, kind: IdeaKind, text: str, persons: tuple[PersonId, ...], *parts: Support) -> Found:
    return Found(kind, text, tuple(data.person(p) for p in persons), support_of(*parts))


def births_and_marriages(data: IdeaData) -> Iterator[Found]:
    """A child's birth against the first exact marriage of their two parents."""
    weddings: dict[frozenset[str], list[Wedding]] = defaultdict(list)
    for wedding in data.weddings:
        if wedding.day is not None and len(wedding.couple.partners) == 2:
            weddings[frozenset(wedding.couple.partners)].append(wedding)
    for person in data.persons:
        links = data.parents.get(person.id, [])
        found = weddings.get(frozenset(link.parent for link in links), [])
        born = data.dated(person.id, FactKind.BIRTH)
        if born is None or not found:
            continue
        wedding = min(found, key=lambda w: w.day or date.max)
        assert wedding.day is not None
        days = (born.day - wedding.day).days
        if -3650 < days < 0:
            kind, when = IdeaKind.BORN_BEFORE_MARRIAGE, f"{-days} dní před svatbou rodičů"
        elif 0 <= days < 245:
            kind, when = IdeaKind.BORN_SOON_AFTER, f"{days} dní po svatbě rodičů"
        elif 255 <= days <= 280:
            kind, when = IdeaKind.NINE_MONTHS, f"{days} dní po svatbě rodičů"
        else:
            continue
        persons = (person.id, *(PersonId(link.parent) for link in links))
        parts = (born.support, wedding.support, *(data.link_support(link) for link in links))
        yield _found(data, kind, f"{{0}}: narození {when} ({{1}} a {{2}})", persons, *parts)


def ages_at_marriage(data: IdeaData) -> Iterator[Found]:
    for wedding in data.weddings:
        if wedding.day is None:
            continue
        births = [(p, data.dated(p, FactKind.BIRTH)) for p in wedding.couple.partners]
        for partner, born in births:
            if born is None:
                continue
            age = _full_years(born.day, wedding.day)
            if 19 <= age < 45:
                continue
            kind = IdeaKind.YOUNG_MARRIAGE if age < 19 else IdeaKind.OLD_MARRIAGE
            yield _found(data, kind, f"{{0}}: svatba ve věku {age} let", (partner,), born.support, wedding.support)
        dated = [(p, born) for p, born in births if born is not None]
        if len(dated) == 2:
            (first, a), (second, b) = dated
            gap = _full_years(*sorted((a.day, b.day)))
            if gap >= 12:
                text = f"{{0}} a {{1}}: věkový rozdíl {gap} let"
                yield _found(data, IdeaKind.AGE_GAP, text, (first, second), a.support, b.support, wedding.support)


def many_marriages(data: IdeaData) -> Iterator[Found]:
    by_person: dict[PersonId, list[Wedding]] = defaultdict(list)
    for wedding in data.weddings:
        for partner in wedding.couple.partners:
            by_person[partner].append(wedding)
    for person, weddings in by_person.items():
        if len(weddings) > 1:
            text = f"{{0}}: sňatků {len(weddings)}"
            yield _found(data, IdeaKind.MANY_MARRIAGES, text, (person,), *(w.support for w in weddings))


def lives(data: IdeaData) -> Iterator[Found]:
    """Long life, a death shortly after a birth, a death in a bad year, a birth at Christmas."""
    for person in data.persons:
        born, died = data.dated(person.id, FactKind.BIRTH), data.dated(person.id, FactKind.DEATH)
        if born and died and (age := _full_years(born.day, died.day)) >= 85:
            text = f"{{0}}: dožité roky {age}"
            yield _found(data, IdeaKind.LONG_LIFE, text, (person.id,), born.support, died.support)
        if born and born.source_day in ((12, 24), (12, 25)):
            text = f"{{0}}: narození {born.source_day[1]}. 12. {born.day.year}"
            yield _found(data, IdeaKind.BORN_AT_CHRISTMAS, text, (person.id,), born.support)
        death = data.best(person.id, FactKind.DEATH)
        if isinstance(death, EventFact) and (year := exact_year(death.value.date)) in _EPIDEMICS:
            cause = f"příčina v zápisu: {death.value.cause}" if death.value.cause else "ověř příčinu v zápisu"
            text = f"{{0}}: úmrtí {year}, {_EPIDEMICS[year]}? ({cause})"
            yield _found(data, IdeaKind.EPIDEMIC, text, (person.id,), fact_support(death))
        if born is None:
            continue
        for link in data.parents.get(person.id, []):
            mother = PersonId(link.parent)
            if link.sex is not Sex.F or (end := data.dated(mother, FactKind.DEATH)) is None:
                continue
            days = (end.day - born.day).days
            if 0 <= days <= 60:
                text = f"{{0}}: úmrtí {days} dní po narození dítěte ({{1}})"
                parts = (end.support, born.support, data.link_support(link))
                yield _found(data, IdeaKind.MOTHER_DIED, text, (mother, person.id), *parts)


type _House = tuple[PlaceId, str]


def same_house(data: IdeaData) -> Iterator[Found]:
    """One house in at least three generations of fathers and children."""
    houses: dict[str, dict[_House, list[Support]]] = defaultdict(lambda: defaultdict(list))
    for person, facts in data.facts.items():
        for fact in facts:
            if not isinstance(fact, EventFact | AttributeFact):
                continue
            ref = fact.value.place
            if ref and ref.place and ref.house_number and not ref.uncertain:
                houses[person][(ref.place, ref.house_number)].append(fact_support(fact))
    fathers = {child: link for child, links in data.parents.items() for link in links if link.sex is Sex.M}
    longest: dict[tuple[_House, str], list[str]] = {}  # by house and the oldest of the line
    for person in data.persons:
        for house in houses.get(person.id, {}):
            line = [str(person.id)]
            while (link := fathers.get(line[-1])) and link.parent not in line and house in houses.get(link.parent, {}):
                line.append(link.parent)
            if len(line) >= 3 and len(line) > len(longest.get((house, line[-1]), ())):
                longest[(house, line[-1])] = line
    for (house, _), line in longest.items():
        place, number = house
        name = data.store.get_as(Place, place).current_name
        many = "generace" if len(line) < 5 else "generací"
        people = ", ".join(f"{{{i}}}" for i in range(len(line)))
        parts = [s for who in line for s in houses[who][house]]
        parts += [data.link_support(fathers[child]) for child in line[:-1]]
        text = f"{name} č. {number}: {len(line)} {many} ({people})"
        yield _found(data, IdeaKind.SAME_HOUSE, text, tuple(PersonId(p) for p in line), *parts)


def ancestors(data: IdeaData) -> Iterator[Found]:
    """Pedigree collapse, the oldest documented ancestors and the trades of the surnames."""
    root = data.project.config.root_person
    numbers = kekule(data.store, root) if root else {}
    for person, taken in numbers.items():
        if len(taken) < 2:
            continue
        links = [li for child in numbers for li in data.parents.get(child, []) if li.parent == person]
        text = f"{{0}}: předek vícekrát (Kekulého čísla {', '.join(map(str, taken))})"
        yield _found(data, IdeaKind.ANCESTOR_TWICE, text, (person,), *(data.link_support(li) for li in links))
    yield from _oldest(data, tuple(numbers))
    yield from _trades(data, tuple(numbers) or tuple(p.id for p in data.persons))


def _oldest(data: IdeaData, people: tuple[PersonId, ...]) -> Iterator[Found]:
    dated: list[tuple[int, PersonId, Support]] = []
    for person in people:
        birth = data.best(person, FactKind.BIRTH)
        if not isinstance(birth, EventFact) or birth.certainty is not Certainty.DOCUMENTED:
            continue
        if (year := exact_year(birth.value.date)) is not None:
            dated.append((year, person, fact_support(birth)))
    for year, person, support in sorted(dated, key=lambda t: t[0])[:3]:
        yield _found(data, IdeaKind.OLDEST, f"{{0}}: narození {year}", (person,), support)


def _trades(data: IdeaData, people: tuple[PersonId, ...]) -> Iterator[Found]:
    """Occupations and social standing by the surname of the birth name."""
    # by the surname of the register, else by its spelling
    lines: dict[str, dict[PersonId, list[AttributeFact]]] = defaultdict(dict)
    for person in people:
        names = [
            f for f in data.facts.get(person, ()) if isinstance(f, NameFact) and f.value.name.kind is NameKind.BIRTH
        ]
        jobs = [
            f for f in data.facts.get(person, ()) if isinstance(f, AttributeFact) and f.kind in _TRADES and f.value.text
        ]
        preferred = sorted(names, key=lambda f: not f.preferred)
        surname = next((key for f in preferred if (key := f.value.name.surname_id or f.value.name.surname)), None)
        if surname and jobs:
            lines[surname][person] = jobs
    for surname, line in lines.items():
        jobs = [f for facts in line.values() for f in facts]
        trades = ", ".join(dict.fromkeys(f.value.text or "" for f in jobs))
        name = data.store.get_as(Surname, surname).name if isinstance(surname, SurnameId) else surname
        yield _found(data, IdeaKind.TRADES, f"{name}: {trades}", tuple(line), *(fact_support(f) for f in jobs))


RULES: tuple[Callable[[IdeaData], Iterator[Found]], ...] = (
    births_and_marriages,
    ages_at_marriage,
    many_marriages,
    lives,
    same_house,
    ancestors,
)
