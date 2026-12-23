"""The invented family of the sample: one table that both `entities.py` (the database) and `site_data.py` (the website
of it) are made of, so the two say the same. Every name, place and event is made up.

What is in it on purpose:
- the root os-0001 lives, and his dead grandfather os-0004 has the same name;
- os-0009 married twice and is an ancestor on both sides (numbers 9 and 13), her father too (18 and 26);
- the father of os-0012 is uncertain: os-0017 is preferred, os-0018 the other candidate;
- nobody knows whether os-0007 lives, so she is private by her year of birth;
- the living siblings os-0020 and os-0021 are one box in the overview, the living daughter os-0024 is not in it;
- the partner of os-0019 is known only by her given name.
"""

from typing import NamedTuple

from rodokmen.model.enums import Certainty, LifeStatus, Sex
from rodokmen.model.ids import PersonId, RelationshipId, SurnameId
from rodokmen.site.model import TreeRelation

M, F = Sex.M, Sex.F
LIVING, DEAD, UNKNOWN = LifeStatus.LIVING, LifeStatus.DECEASED, LifeStatus.UNKNOWN
ROOT = 1


class Who(NamedTuple):
    given: str
    surname: str
    sex: Sex
    life: LifeStatus
    born: str  # as `parse_cs` reads it
    died: str = ""
    place: int = 1  # of birth, a key of PLACES
    father: int | None = None
    mother: int | None = None
    job: str = ""
    relation: TreeRelation = TreeRelation.ANCESTOR
    certainty: Certainty = Certainty.DOCUMENTED

    @property
    def name(self) -> str:
        return f"{self.given} {self.surname}"

    @property
    def private(self) -> bool:
        """What `is_private` says of them with the default configuration."""
        return self.life is not DEAD

    @property
    def years(self) -> str:
        born, died = (" ".join(x.split(". ")[-1:]) for x in (self.born, self.died))
        return f"{born}–{died}" if died else f"* {born}"


_R = TreeRelation
PEOPLE: dict[int, Who] = {
    1: Who("Jan", "Novák", M, LIVING, "5. 3. 1980", father=2, mother=3, relation=_R.ROOT),
    2: Who("Petr", "Novák", M, LIVING, "12. 9. 1950", father=4, mother=5),
    3: Who("Marie", "Hájková", F, DEAD, "1. 2. 1955", "7. 8. 2015", 3, father=6, mother=7, job="učitelka"),
    4: Who("Jan", "Novák", M, DEAD, "20. 5. 1920", "3. 11. 1995", father=8, mother=9, job="truhlář"),
    5: Who("Anna", "Dvořáčková", F, DEAD, "1925", "2001", 3, father=10, mother=11, certainty=Certainty.FAMILY),
    6: Who("Karel", "Hájek", M, DEAD, "8. 4. 1912", "1988", 2, father=12, mother=9, job="kovář"),
    7: Who("Ludmila", "Veselá", F, UNKNOWN, "1928", "", 3, father=13, mother=14),
    8: Who("František", "Novák", M, DEAD, "4. 10. 1885", "17. 1. 1960", father=15, mother=16, job="mlynář"),
    9: Who("Kateřina", "Kolářová", F, DEAD, "asi 1890", "1966", 2, father=19),
    10: Who("Vojtěch", "Dvořáček", M, DEAD, "1893", "1970", 3, certainty=Certainty.FAMILY),
    11: Who("Rozálie", "Vlková", F, DEAD, "1898", "1980", 3, certainty=Certainty.PROBABLE),
    12: Who("Josef", "Hájek", M, DEAD, "1888", "12. 9. 1916", 2, father=17, job="vozka"),
    13: Who("Matěj", "Veselý", M, DEAD, "1895", "1970", 3),
    14: Who("Barbora", "Růžičková", F, DEAD, "1900", "1985", 3, certainty=Certainty.FOREIGN_TREE),
    15: Who("Václav", "Novák", M, DEAD, "28. 9. 1850", "1915", job="sedlák"),
    16: Who("Alžběta", "Malá", F, DEAD, "1855", certainty=Certainty.PROBABLE),
    17: Who("Tomáš", "Hájek", M, DEAD, "1860", "1931", 2, certainty=Certainty.DISPUTED),
    18: Who("Jakub", "Hájek", M, DEAD, "1858", "1920", 2, relation=_R.CANDIDATE, certainty=Certainty.DISPUTED),
    19: Who("Adam", "Kolář", M, DEAD, "1861", "1930", 2, job="tkadlec"),
    20: Who("Eva", "Nováková", F, LIVING, "1983", father=2, mother=3, relation=_R.BLOOD),
    21: Who("Tomáš", "Novák", M, LIVING, "1986", father=2, mother=3, relation=_R.BLOOD),
    22: Who("Věra", "Nováková", F, DEAD, "1948", "1950", father=4, mother=5, relation=_R.BLOOD),
    23: Who("Lenka", "Hrubá", F, LIVING, "1982", "", 3, father=25, relation=_R.PARTNER),
    24: Who("Klára", "Nováková", F, LIVING, "2010", father=1, mother=23, relation=_R.BLOOD),
    25: Who("Oldřich", "Hrubý", M, DEAD, "1945", "2010", 3, relation=_R.PARTNER_FAMILY, certainty=Certainty.FAMILY),
}
OTHER_FATHER = (18, 12)  # the candidate who is not preferred: (parent, child)

PERSON_MEDIA = {1: ("so-000001", "so-000002"), 4: ("so-000001", "so-000002"), 15: ("so-000004",)}


class Pair(NamedTuple):
    first: int
    second: int | None
    married: str = ""
    partner_name: str = ""


COUPLES: dict[int, Pair] = {
    101: Pair(1, 23, "14. 6. 2008"),
    102: Pair(2, 3, "1978"),
    103: Pair(4, 5, "26. 10. 1946"),
    104: Pair(6, 7, "1952"),
    105: Pair(8, 9, "11. 2. 1919"),
    106: Pair(9, 12, "1911"),
    107: Pair(10, 11, "1922"),
    108: Pair(13, 14),
    109: Pair(15, 16),
    110: Pair(19, None, partner_name="Dorota"),
}


class Village(NamedTuple):
    name: str
    lat: float
    lon: float
    inside: int | None = None  # without coordinates of its own: it takes those of the place it lies in


# where people were born; everybody died in Testov
PLACES = {
    1: Village("Testov", 49.21, 15.52),
    2: Village("Lhotka", 49.21, 15.52, 1),
    3: Village("Smyšlenec", 49.43, 16.1),
}


class Family(NamedTuple):
    """A surname of the register; `head` is the ancestor in the third generation whose line it names."""

    masculine: str
    feminine: str
    head: int | None = None


SURNAMES = {
    1: Family("Novák", "Nováková", 8),
    2: Family("Kolář", "Kolářová", 9),
    3: Family("Dvořáček", "Dvořáčková", 10),
    4: Family("Vlk", "Vlková", 11),
    5: Family("Hájek", "Hájková", 12),
    6: Family("Veselý", "Veselá", 13),
    7: Family("Růžička", "Růžičková", 14),
    8: Family("Malý", "Malá"),
    9: Family("Hrubý", "Hrubá"),
    10: Family("Mlynář", "Mlynářová"),
}


def pid(n: int) -> PersonId:
    return PersonId(f"os-{n:04d}")


def couple_id(n: int) -> RelationshipId:
    return RelationshipId(f"vz-{n:06d}")


def surname_of(name: str) -> SurnameId:
    return next(SurnameId(f"pj-{n:04d}") for n, f in SURNAMES.items() if name in (f.masculine, f.feminine))


def pedigree(root: int) -> dict[int, int]:
    """Ahnentafel number → person, by the preferred parents."""
    out = {1: root}
    for number in range(1, 32):
        if number in out:
            who = PEOPLE[out[number]]
            out |= {2 * number + i: p for i, p in enumerate((who.father, who.mother)) if p is not None}
    return dict(sorted(out.items()))


def numbers(n: int) -> tuple[int, ...]:
    """Where the person stands in the pedigree of the root."""
    return tuple(number for number, who in pedigree(ROOT).items() if who == n)


def line_of(n: int) -> SurnameId | None:
    """The line of an ancestor from the third generation up."""
    own = numbers(n)
    if not own or own[0] < 8:
        return None
    return surname_of(PEOPLE[pedigree(ROOT)[own[0] >> (own[0].bit_length() - 4)]].surname)


def couple_children(pair: Pair) -> tuple[int, ...]:
    both = {pair.first, pair.second}
    return tuple(n for n, who in PEOPLE.items() if {who.father, who.mother} == both)


def siblings(n: int) -> tuple[int, ...]:
    """Those with a common parent, half siblings too."""
    mine = {PEOPLE[n].father, PEOPLE[n].mother} - {None}
    return tuple(k for k, who in PEOPLE.items() if k != n and mine & {who.father, who.mother})
