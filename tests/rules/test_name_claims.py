"""Whose name the words of a text are, and who was born long ago. All the people are invented."""

from collections.abc import Iterable
from datetime import date

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, NameValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import FactKind, IdentificationState, LifeStatus, PersonaRole, RecordKind, Sex
from rodokmen.model.ids import PersonId
from rodokmen.model.values import PersonName
from rodokmen.rules.name_claims import Claims, Mark, NameOwners
from rodokmen.rules.old_people import Age, Entities, FullName, Named, everybody
from tests.factories import fact, identification, parent_child, person, persona, record

TODAY = date(2026, 12, 24)


def named(id: str, age: Age, *names: str, sex: Sex = Sex.M, born: int | None = None, died: int | None = None) -> Named:
    def full(name: str) -> FullName:
        *given, surname = name.split()
        return tuple(given), (surname,)

    years = (frozenset({y} if y is not None else ()) for y in (born, died))
    return Named(id, age, sex, frozenset(map(full, names)), *years)


OLD = named("os-0001", Age.OLD, "Matyáš Jan Sova", born=1693, died=1750)
LIVING = named("os-0002", Age.PRIVATE, "Jan Sova")
SAME_OLD = named("os-0003", Age.OLD, "Karel Sova", born=1801, died=1870)
SAME_LIVING = named("os-0004", Age.PRIVATE, "Karel Sova")
EVA = named("os-0005", Age.PRIVATE, "Eva Sovová", sex=Sex.F)
YOUNG = named("os-0006", Age.YOUNG, "Vít Jan Sova", born=1950, died=2001)
UNDATED = named("os-0007", Age.UNKNOWN, "Prokop Jan Sova")
OWNERS = NameOwners([OLD, LIVING, SAME_OLD, SAME_LIVING, EVA, YOUNG, UNDATED])


def owned(claims: Claims, text: str, given: str, surname: str) -> str | None:
    places = [(text.index(word), text.index(word) + len(word)) for word in (given, surname)]
    owner = claims.owner(places[0], places[1])
    return owner.person.id if owner is not None else None


@pytest.mark.parametrize(
    ("text", "given", "surname", "owner"),
    [
        ("Matyáš Jan Sova", "Jan", "Sova", "os-0001"),
        ("Křest Matyáše Jana Sovy v Lhotce", "Jana", "Sovy", "os-0001"),
        ("Sova Matyáš Jan", "Jan", "Sova", "os-0001"),
        ("Jan Sova", "Jan", "Sova", None),
        ("Matyáš Jan Sova a Jan Sova", "Jan", "Sova", "os-0001"),
        ("Matyáš, Jan Sova", "Jan", "Sova", None),
        ("Matyáš. Jan Sova", "Jan", "Sova", None),
        ("Vít Jan Sova", "Jan", "Sova", None),  # died in 2001
        ("Prokop Jan Sova", "Jan", "Sova", None),  # nobody knows when
        ("Karel Sova", "Karel", "Sova", None),  # lives as well
        ("Karel Sova 1801–1870", "Karel", "Sova", "os-0003"),
        ("Karel Sova (* 1801)", "Karel", "Sova", "os-0003"),
        ("Karel Sova († 1870)", "Karel", "Sova", "os-0003"),
        ("Karel Sova (* 1870)", "Karel", "Sova", None),
        ("Karel Sova 1870", "Karel", "Sova", None),  # a year of death may be one of birth
        ("Karel Sova 1801–1871", "Karel", "Sova", None),
        ("Karel Sova 1983", "Karel", "Sova", None),
        ("1801 Karel Sova", "Karel", "Sova", None),
        ("Eva a Karel Sovovi 1801–1870", "Eva", "Sovovi", None),
    ],
)
def test_owner_of_a_name(text: str, given: str, surname: str, owner: str | None) -> None:
    assert owned(OWNERS.claims(text), text, given, surname) == owner


def test_second_name_in_the_same_text_is_still_of_the_living() -> None:
    text = "Matyáš Jan Sova a Jan Sova"
    second = text.rindex("Jan"), text.rindex("Jan") + 3
    assert OWNERS.claims(text).owner(second, (len(text) - 4, len(text))) is None


def test_a_mark_decides_between_people_of_one_name() -> None:
    text = "Karel Sova"
    assert owned(OWNERS.claims(text, [Mark(0, 10, "os-0003")]), text, "Karel", "Sova") == "os-0003"
    for wrong in ("os-0004", "os-0006", "os-0007", "os-9999"):  # lives, not old, of no known age, nobody
        assert owned(OWNERS.claims(text, [Mark(0, 10, wrong)]), text, "Karel", "Sova") is None


def test_a_mark_ends_where_the_name_of_a_living_person_goes_on() -> None:
    both = NameOwners([named("os-0001", Age.OLD, "Jan Kos"), named("os-0002", Age.PRIVATE, "Jan Kos Sova")])
    text = "Jan Kos Sova"
    assert owned(both.claims(text, [Mark(0, 7, "os-0001")]), text, "Jan", "Sova") is None


def test_the_longest_name_wins_also_for_the_living() -> None:
    both = NameOwners([OLD, LIVING, named("os-0008", Age.PRIVATE, "Matyáš Jan Sova")])
    text = "Matyáš Jan Sova"
    assert owned(both.claims(text), text, "Jan", "Sova") is None


# ---------------------------------------------------------------- who is old


def ages(*changed: object, private: Iterable[str] = (), records: Iterable[object] = ()) -> dict[str, Age]:
    kinds: dict[str, list[object]] = {name: [] for name in Entities._fields}
    names = {
        "Person": "persons", "ParentChild": "parents", "Identification": "identifications", "Persona": "personas",
        "Record": "records", "Couple": "couples",
    }  # fmt: skip
    for entity in (*changed, *records):
        kinds[names.get(type(entity).__name__, "facts")].append(entity)
    everyone = everybody(Entities(**kinds), {PersonId(id) for id in private}, TODAY)  # pyright: ignore[reportArgumentType]
    return {who.id: who.age for who in everyone}


def event(kind: FactKind, when: str, id: str = "tv-000001", of: str = "os-0001") -> object:
    return fact(kind, id, of, value=EventValue(date=parse_cs(when)))


def test_a_name_for_a_text() -> None:
    who = fact(FactKind.NAME, "tv-000009", "os-0001", value=NameValue(name=PersonName(given="Vít", surname="Kos")))
    found = everybody(Entities([person("os-0001")], [who], (), (), (), (), ()), (), TODAY)
    assert found[0].names == {(("Vít",), ("Kos",))}


@pytest.mark.parametrize(
    ("born", "age"),
    [
        ("23. 12. 1926", Age.OLD),
        ("24. 12. 1926", Age.YOUNG),  # a hundred today, not more
        ("25. 12. 1926", Age.YOUNG),
        ("1925", Age.OLD),
        ("1926", Age.YOUNG),  # maybe on the last day of the year
        ("1693", Age.OLD),
        ("po 1800", Age.UNKNOWN),
    ],
)
def test_the_limit_of_a_hundred_years(born: str, age: Age) -> None:
    assert ages(person("os-0001"), event(FactKind.BIRTH, born)) == {"os-0001": age}


def test_life_wins_over_any_date() -> None:
    living = evolve(person("os-0001"), life=LifeStatus.LIVING)
    assert ages(living, event(FactKind.BIRTH, "1693")) == {"os-0001": Age.PRIVATE}
    assert ages(person("os-0001"), event(FactKind.BIRTH, "1693"), private=["os-0001"]) == {"os-0001": Age.PRIVATE}


def test_without_a_birth_the_rest_of_the_life_says_it() -> None:
    assert ages(person("os-0001")) == {"os-0001": Age.UNKNOWN}
    assert ages(person("os-0001"), event(FactKind.DEATH, "1801")) == {"os-0001": Age.OLD}
    assert ages(person("os-0001"), event(FactKind.DEATH, "1980")) == {"os-0001": Age.UNKNOWN}
    # a wrong birth is not mended by an old child
    late, child = event(FactKind.BIRTH, "1950"), event(FactKind.BIRTH, "1700", "tv-000002", "os-0002")
    link = parent_child("vz-000001", "os-0001", "os-0002")
    assert ages(person("os-0001"), person("os-0002"), late, child, link)["os-0001"] is Age.YOUNG


def test_parents_of_the_old_are_old_and_children_are_not() -> None:
    people = [person(f"os-000{n}") for n in (1, 2, 3)]
    links = [parent_child("vz-000001", "os-0001", "os-0002"), parent_child("vz-000002", "os-0002", "os-0003")]
    found = ages(*people, *links, event(FactKind.BIRTH, "1850", of="os-0002"))
    assert found == {"os-0001": Age.OLD, "os-0002": Age.OLD, "os-0003": Age.UNKNOWN}


@pytest.mark.parametrize(
    ("kind", "role", "when", "age"),
    [
        (RecordKind.BIRTH, PersonaRole.GODPARENT, "1801", Age.OLD),
        (RecordKind.BIRTH, PersonaRole.GODPARENT, "1950", Age.UNKNOWN),
        (RecordKind.BIRTH, PersonaRole.MENTION, "1801", Age.UNKNOWN),  # a note of a later day
        (RecordKind.FAMILY_TREE_PERSON, PersonaRole.PRINCIPAL, "1801", Age.UNKNOWN),
    ],
)
def test_people_of_a_record(kind: RecordKind, role: PersonaRole, when: str, age: Age) -> None:
    written = evolve(persona("vy-000001", "ci-000001", "Kos", "pj-0001"), role=role)
    of_day = evolve(record("ci-000001", "zd-0001", kind), date=parse_cs(when))
    assert ages(written, records=[of_day]) == {"vy-000001": age}
    link = identification("zt-000001", "vy-000001", "os-0001")
    assert ages(person("os-0001"), written, link, records=[of_day]) == {"os-0001": age}
    maybe = evolve(link, state=IdentificationState.PROPOSED)
    assert ages(person("os-0001"), written, maybe, records=[of_day], private=["os-0001"]) == {"os-0001": Age.PRIVATE}


def test_a_living_woman_with_the_surname_of_a_man_is_still_watched_for() -> None:
    """A clerk writes „Milada Dolánek“: the form is none of hers, only its stem is."""
    owners = NameOwners([named("os-0001", Age.PRIVATE, "Milada Dolánková", sex=Sex.F)])

    assert [c.person.id for c in owners.claims("Křest Milada Dolánek 1919").living] == ["os-0001"]
