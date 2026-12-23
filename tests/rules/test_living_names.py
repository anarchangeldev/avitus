"""Living people in free texts, on an invented family."""

import time
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue, NameValue
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, FactKind, LifeStatus, NameKind, PrivacyOverride, Sex
from rodokmen.model.kinds import Entity
from rodokmen.model.values import NameForm, PersonName
from rodokmen.rules.living_names import NameWatch
from tests.factories import couple, evidence_chain, fact, person
from tests.project import make_project, open_store


def named(n: int, given: str | None, surname: str | None, sex: Sex, life: LifeStatus = LifeStatus.LIVING,
          *more: PersonName) -> tuple[Entity, ...]:  # fmt: skip
    """The person os-000n with a birth name and `more` names."""
    id = f"os-{n:04d}"
    names = (PersonName(given=given, surname=surname), *more)
    facts = (
        fact(FactKind.NAME, f"tv-{n * 100 + i:06d}", id, value=NameValue(name=name)) for i, name in enumerate(names)
    )
    return (evolve(person(id, sex), life=life), *evidence_chain(id), *facts)


def watch_of(root: Path, *people: tuple[Entity, ...]) -> NameWatch:
    project = make_project(root, *(e for p in people for e in p))
    with open_store(project) as store:
        return NameWatch.of(store, project.config)


DEAD = LifeStatus.DECEASED
FAMILY = (
    named(1, "Jan", "Novák", Sex.M),
    named(2, "Eva", "Nováková", Sex.F),
    named(3, "Marek", "Dvořáček", Sex.M),
    named(4, "Lenka", "Hájková", Sex.F),
    named(5, "Olga", "Veselá", Sex.F),
    named(6, "Jiří", "Krejčí", Sex.M),
    named(7, "Karel", "Novák", Sex.M, DEAD),
)


@pytest.fixture(scope="module")
def watch(tmp_path_factory: pytest.TempPathFactory) -> NameWatch:
    return watch_of(tmp_path_factory.mktemp("family"), *FAMILY)


def people(watch: NameWatch, text: str) -> list[str]:
    return [h.person for h in watch.find(text)]


@pytest.mark.parametrize(
    ("text", "who"),
    [
        ("Rodokmen Jana Nováka", 1),
        ("Novák Jan", 1),
        ("Janu Novákovi", 1),
        ("Evy Novákové", 2),
        ("s Evou M. Novákovou", 2),
        ("Markem Dvořáčkem", 3),
        ("Lence Hájkové", 4),
        ("Olze Veselé", 5),
        ("JAN NOVÁK", 1),
        ("Jan Novak", 1),
        ("Jiřího Krejčího", 6),
        ("Jiřímu Krejčímu", 6),
        ("Eva roz. Nováková", 2),
        ("Novák, Ing. Jan", 1),
        ("Eva Novák", 2),
        ("rodina Evy Novákových", 2),
        ("_Jan_ **Novák**", 1),
        ("jan.novak@example.cz", 1),
        ("Jan\u00a0Nova\u0301k", 1),  # decomposed letters, a hard space
        ("Jan No\u00advák", 1),  # a soft hyphen
        ("Jan\nNovák", 1),
    ],
)
def test_living_name_is_found_in_any_case_and_order(watch: NameWatch, text: str, who: int) -> None:
    assert people(watch, text) == [f"os-{who:04d}"]


@pytest.mark.parametrize(
    "text",
    [
        "Jan. Novák přišel",
        "Janov a Nováky",
        "{os-0001|Jana Nováka}",
        "Eva a její bratr Karel Novák",
        "Jan {os-0007} {os-0007} Novák",
        "Jan\n\nNovák",
        "Karel Novák a Eva",
        "",
    ],
)
def test_not_a_name(watch: NameWatch, text: str) -> None:
    assert watch.find(text) == ()


@pytest.mark.parametrize(
    ("text", "who"),
    [
        ("Jan a Eva Novákovi", (1, 2)),
        ("rodokmen Jana a Evy Novákových", (1, 2)),
        ("Jan, Bořivoj i Eva Novákovi", (1, 2)),
        ("Jan, Eva, Petr a Bořivoj Novákovi", (1, 2)),
        ("Jan & Eva M. Novákovi", (1, 2)),
        ("Jan Karel, a Eva Novákovi", (1, 2)),
        ("Jan, {os-0007} a Karel Novákovi", (1,)),
        ("Jan Novák a Eva", (1,)),
        ("Karel Novák, Eva a Lenka přišli", (2,)),  # „Novák, Eva“ may be her
        ("Eva a jejich soused Karel Novák", ()),
        ("Eva Malá a Karel Novák", ()),
        ("Eva. Jan a Karel Novákovi", (1,)),
    ],
)
def test_given_names_that_share_a_surname(watch: NameWatch, text: str, who: tuple[int, ...]) -> None:
    assert people(watch, text) == [f"os-{n:04d}" for n in who]


def test_hit_says_where(watch: NameWatch) -> None:
    text = "Kronika {os-0007|dědy}: píše Jan Novák, čte Eva Nováková."
    assert [text[h.start : h.end] for h in watch.find(text)] == ["Jan Novák", "Eva Nováková"]


def test_every_given_name_and_surname_counts(tmp_path: Path) -> None:
    """Also a married name without a given one, a foreign form and the shown name; more given names are one hit."""
    married = PersonName(kind=NameKind.MARRIED, surname="Horáková")
    foreign = PersonName(given="Anna", surname="Malá", forms=(NameForm(lang="de", given="Johanna", surname="Klein"),))
    who = named(1, "Anna Marie", "Malá", Sex.F, LifeStatus.LIVING, married, foreign)
    shown = evolve(who[0], display_name="Anka Bílá")
    watch = watch_of(tmp_path, (shown, *who[1:]))
    for text in ("Marie Horáková", "Anně Malé", "Johanna Klein", "Anka Bílá", "Anna Marie Malá"):
        (hit,) = watch.find(text)
        assert text[hit.start : hit.end] == text


def test_who_is_private(tmp_path: Path) -> None:
    """The rule of `is_private`, with the year of birth and the manual override."""
    born = fact(FactKind.BIRTH, "tv-000900", "os-0002", value=EventValue(date=parse_cs("1850")))
    unknown = LifeStatus.UNKNOWN
    hidden = named(4, "Emil", "Hladký", Sex.M, DEAD)
    watch = watch_of(
        tmp_path,
        named(1, "Adam", "Hladký", Sex.M, unknown),
        (*named(2, "Bohumil", "Hladký", Sex.M, unknown), born),
        named(3, "David", "Hladký", Sex.M, DEAD),
        (evolve(hidden[0], privacy=PrivacyOverride.HIDE), *hidden[1:]),
    )
    assert watch.private == {"os-0001", "os-0004"}
    assert people(watch, "Adam Hladký; Bohumil Hladký; David Hladký; Emil Hladký") == ["os-0001", "os-0004"]


# --- namesakes ---


def test_dead_namesake_is_marked(tmp_path: Path) -> None:
    watch = watch_of(tmp_path, named(1, "Jan", "Novák", Sex.M), named(2, "Jan", "Nóvak", Sex.M, DEAD))
    (hit,) = watch.find("mlynář Jana Nováka")
    assert hit.person == "os-0001" and hit.namesake


def test_no_namesake(watch: NameWatch) -> None:
    (hit,) = watch.find("Jan Novák")
    assert not hit.namesake


def test_living_namesake_and_disproved_name_do_not_count(tmp_path: Path) -> None:
    dead = named(3, "Josef", "Novák", Sex.M, DEAD)
    wrong = fact(
        FactKind.NAME, "tv-000900", "os-0003", certainty=Certainty.DISPROVED,
        value=NameValue(name=PersonName(kind=NameKind.ALIAS, given="Jan", surname="Novák")),
    )  # fmt: skip
    watch = watch_of(tmp_path, named(1, "Jan", "Novák", Sex.M), named(2, "Jan", "Novák", Sex.M), (*dead, wrong))
    assert [h.namesake for h in watch.find("Jan Novák")] == [False, False]


@pytest.mark.parametrize(
    ("text", "namesake"),
    [
        ("Jan Novák", True),
        ("syn Jana Nováka", True),
        ("s Janem Novákem", True),
        ("Jana Nováková", False),
        ("Janě Novákové", False),
        ("Nováková Jana", False),
        ("Jana Novák", False),
    ],
)
def test_grammar_tells_a_dead_man_from_a_living_woman(tmp_path: Path, text: str, namesake: bool) -> None:
    """Word by word „Jana Nováka“ is also a form of Jana Nováková; his own name on his page is no leak."""
    watch = watch_of(tmp_path, named(1, "Jana", "Nováková", Sex.F), named(2, "Jan", "Novák", Sex.M, DEAD))
    assert all(h.namesake is namesake for h in watch.find(text))
    assert namesake or watch.find(text)


@pytest.mark.parametrize(
    ("man", "woman", "text", "namesake"),
    [
        ("Novák", "Nováková", "Jany Novákové", True),
        ("Novák", "Nováková", "Jana Nováková", True),
        ("Novák", "Nováková", "Jana Nováka", False),
        ("Veselý", "Veselá", "Jana Veselá", True),
        ("Veselý", "Veselá", "Jana Veselého", False),
        ("Krejčí", "Krejčí", "Jana Krejčí", True),
        ("Krejčí", "Krejčí", "Jana Krejčího", False),
        ("Sova", "Sovová", "Jana Sovy", False),
    ],
)
def test_grammar_tells_a_dead_woman_from_a_living_man(
    tmp_path: Path, man: str, woman: str, text: str, namesake: bool
) -> None:
    watch = watch_of(tmp_path, named(1, "Jan", man, Sex.M), named(2, "Jana", woman, Sex.F, DEAD))
    assert [h.namesake for h in watch.find(text)] == [namesake]


def test_names_in_a_row_are_not_the_name_across_them(tmp_path: Path) -> None:
    others = named(2, "Jan", "Novák", Sex.M, DEAD), named(3, "Karel", "Dvořák", Sex.M, DEAD)
    watch = watch_of(tmp_path, named(1, "Karel", "Novák", Sex.M), *others)
    assert [h.namesake for h in watch.find("Jan Novák, Karel Dvořák")] == [True]
    assert [h.namesake for h in watch.find("Novák Karel, mlynář")] == [False]


# --- given names alone ---


def lone(watch: NameWatch, text: str) -> dict[str, str]:
    return {piece.text: piece.kind.value for piece in watch.alone(text)}


def test_given_names_that_stand_alone(watch: NameWatch) -> None:
    text = "Přišla Eva a Evě podobná Lenka. Jan Novák, {os-0001|Jan} a Karel. Markem Dvořáčkem to jan začalo."
    assert lone(watch, text) == dict.fromkeys(("Eva", "Evě", "Lenka"), "given")


@pytest.mark.parametrize(
    "text",
    [
        "Babička Eva pekla.",
        "po babičce Evě",
        "s prababičkou Evou",
        "matka Evy",
        "sestry (Eva)",
        "Dcera: Eva",
        "její vnučce Evě",
        "tety Evy",
    ],
)
def test_relative_only_the_living_are_called_like(watch: NameWatch, text: str) -> None:
    assert list(lone(watch, text).values()) == ["relative"]


@pytest.mark.parametrize("text", ["Vnučka. Eva", "Může Eva", "Druhá Eva", "{os-0007|babička} Eva", "mám Evu"])
def test_not_right_after_a_word_of_kinship(watch: NameWatch, text: str) -> None:
    assert list(lone(watch, text).values()) == ["given"]


def test_relative_somebody_dead_is_called_like(tmp_path: Path) -> None:
    watch = watch_of(tmp_path, named(1, "Eva", "Nováková", Sex.F), named(2, "Eva", "Malá", Sex.F, DEAD))
    assert lone(watch, "babička Eva") == {"Eva": "given"}


# --- pieces of a name ---


@pytest.mark.parametrize(
    ("text", "who"),
    [
        ("Dopis: E. Nováková", 2),
        ("pro E. M. Novákovou", 2),
        ("E Nováková", 2),
        ("Nováková E., učitelka", 2),
        ("Eva Marie Sofie Nováková", 2),
        ("Nováková Marie Anna Eva", 2),
    ],
)
def test_initial_and_more_given_names(watch: NameWatch, text: str, who: int) -> None:
    (hit,) = watch.find(text)
    assert (hit.person, hit.namesake) == (f"os-{who:04d}", False)


@pytest.mark.parametrize(
    "text",
    [
        "J. Nováková",  # not Jan
        "K. Novák",  # dead
        "O Novákovi",
        "U Nováků",
        "Karel E. Novák",
        "Eva přišla Marie Nováková",
        "Eva {os-0007} {os-0007} Nováková",
        "Přišla. E. Dvořáček",
    ],
)
def test_not_a_name_with_an_initial(watch: NameWatch, text: str) -> None:
    assert watch.find(text) == ()


def test_initial_of_the_dead_too(tmp_path: Path) -> None:
    watch = watch_of(tmp_path, named(1, "Jan", "Novák", Sex.M), named(2, "Josef", "Novák", Sex.M, DEAD))
    assert [h.namesake for h in watch.find("J. Novák")] == [True]


def test_unknown_word_next_to_a_surname_of_the_living(watch: NameWatch) -> None:
    text = "Evička Nováková a Karlík Novák. Paní Hájková, Testov. V Hájkové. {os-0007} Hájková; přišla Hájková"
    assert lone(watch, text) == {"Evička Nováková": "unknown", "Paní Hájková": "unknown"}
    assert lone(watch, "Nováková Evička") == {"Nováková Evička": "unknown"}


def test_people_without_a_whole_name(tmp_path: Path) -> None:
    """`find` cannot know them, so what is known of them is looked for alone."""
    watch = watch_of(
        tmp_path, named(3, "Zdena", None, Sex.F), named(1, None, "Zelinková", Sex.F), named(2, "Jan", "Novák", Sex.M),
        named(4, None, None, Sex.F), named(5, "Karel", None, Sex.M, DEAD),
    )  # fmt: skip
    assert watch.nameless == ("os-0001", "os-0003", "os-0004")
    assert lone(watch, "Zdena se ptá, kde je Zelinková. Karel ne.") == {"Zdena": "given", "Zelinková": "surname"}


@pytest.mark.parametrize(("born", "found"), [("1945", True), (None, True), ("1880", False)])
def test_partner_known_by_name_may_live(tmp_path: Path, born: str | None, found: bool) -> None:
    dead = named(1, "Karel", "Novák", Sex.M, DEAD)
    birth = (fact(FactKind.BIRTH, "tv-000900", "os-0001", value=EventValue(date=parse_cs(born))),) if born else ()
    wife = PersonName(given="Dorota", surname="Malá")
    watch = watch_of(tmp_path, (*dead, *birth, couple("vz-000001", "os-0001", partner_name=wife)))
    assert people(watch, "Dorota Malá") == (["os-0001"] if found else [])
    assert lone(watch, "babička Dorota") == ({"Dorota": "relative"} if found else {})
    assert watch.private == frozenset()


# --- details ---


@pytest.mark.parametrize(
    "text",
    [
        "Jan Novák se narodil 5. 3.",
        "Jan Novák, nar. 15. března v Testově",
        "Jan Novák, nar. 1987",
        "{os-0001} 1987",
        "{os-0001|Honza} se oženil roku 1915.",
        "Jan Novák, jan@example.cz",
        "Jan Novák, tel. 777 123 456",
        "Jan Novák 777123456",
        "Jan Novák +420 777 123 456",
    ],
)
def test_detail_of_a_living_person(watch: NameWatch, text: str) -> None:
    assert [h.person for h in watch.details(text)] == ["os-0001"]


@pytest.mark.parametrize(
    "text",
    [
        "děd Jana Nováka padl 1914",
        "děd Jana Nováka padl 5. 3. 1914 u Testova",
        "Vypráví Jan Novák. Mlýn shořel 1987.",
        "Vypráví Jan Novák! 1987 shořel mlýn",
        "{os-0007} zemřel 5. 3. 1987",
        "Jan Novák bydlí v čísle 12",
        "{os-0001}",
    ],
)
def test_old_year_is_no_detail(watch: NameWatch, text: str) -> None:
    assert watch.details(text) == ()


def test_detail_says_where(watch: NameWatch) -> None:
    text = "Nic. A {os-0001|Honza} s Evou Novákovou 1987."
    assert [text[h.start : h.end] for h in watch.details(text)] == ["{os-0001|Honza}", "Evou Novákovou"]


# --- the whole ---


def test_broken_file_stops_unless_skipped(tmp_path: Path) -> None:
    project = make_project(tmp_path, *FAMILY[0], *FAMILY[1])
    with open_store(project) as store:
        (tmp_path / "data/fact/tv-000100.json").write_text("{", encoding="utf-8")
        with pytest.raises(RodokmenError):
            NameWatch.of(store, project.config)
        watch = NameWatch.of(store, project.config, skip_broken=True)
    assert people(watch, "Jan Novák, Eva Nováková") == ["os-0002"]


def test_time_grows_with_the_text_only(watch: NameWatch) -> None:
    text = "Mlýn v Testově koupil roku 1850 Karel Novák a po něm Jan Novák. " * 5_000
    start = time.process_time()
    assert len(watch.find(text)) == 5_000
    assert time.process_time() - start < 5


def test_empty_database(tmp_path: Path) -> None:
    watch = watch_of(tmp_path)
    assert watch.find("Jan Novák 1987") == watch.details("Jan Novák 1987") == watch.alone("Jan") == ()
