from pathlib import Path

import pytest

from rodokmen.labels import czech
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeFact, AttributeValue, EventFact, EventValue, NameValue, Person
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, DetailKind, FactKind, PersonaRole, RecordKind, Restriction
from rodokmen.model.ids import PersonaId, PersonId, PlaceId, RecordId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona
from rodokmen.model.values import Age, PersonName, PlaceRef, TextDetail
from rodokmen.site.families import ancestor_slots
from rodokmen.site.model import ANONYMOUS, CoupleView, Edition, PersonPage
from rodokmen.site.people import person_pages
from rodokmen.site.research import research
from tests.factories import fact, identification, persona, record
from tests.site.family import PEOPLE, pid
from tests.site.project import note, sampled, site_context
from tests.site.sample import sample_site

FULL, OVERVIEW = Edition.VSE, Edition.PREHLED


def pages(tmp_path: Path, edition: Edition, *changed: Entity) -> dict[PersonId, PersonPage]:
    with site_context(tmp_path, edition, *changed) as ctx:
        found = person_pages(ctx)
        assert ctx.problems == []
        return {p.id: p for p in found}


def _by_id(page: PersonPage) -> PersonPage:
    """The sample lists the siblings by ID, the website by age and the living by name."""
    return evolve(page, siblings=tuple(sorted(page.siblings, key=lambda s: str(s.id))))


@pytest.mark.parametrize("edition", list(Edition))
def test_pages_come_to_the_sample(tmp_path: Path, edition: Edition) -> None:
    """All but what the sample only sketches: the words of the sources and the order of marriages."""
    made = pages(tmp_path, edition)
    expected = {p.id: p for p in sample_site(edition).persons}
    assert list(made) == list(expected)
    for id, page in expected.items():
        sketched = {"facts": (), "couples": ()}
        assert _by_id(evolve(made[id], **sketched)) == _by_id(evolve(page, **sketched))
        assert _by_ids(made[id].couples) == _by_ids(page.couples)
        rows = {(r.kind, r.label, r.date, r.place, r.text) for r in page.facts}
        assert {(r.kind, r.label, r.date, r.place, r.text) for r in made[id].facts} >= rows


def _by_ids(couples: tuple[CoupleView, ...]) -> list[CoupleView]:
    """The sample lists the couples and their children by ID, the website by time."""
    ordered = (evolve(c, children=tuple(sorted(c.children, key=lambda x: str(x.id)))) for c in couples)
    return sorted(ordered, key=lambda c: str(c.family))


@pytest.mark.parametrize(
    ("given", "surname", "unknown"), [("Marie", None, True), (None, "Steiner", False), ("Marie", "Nová", False)]
)
def test_page_says_that_the_surname_is_unknown(
    tmp_path: Path, given: str | None, surname: str | None, unknown: bool
) -> None:
    name = PersonName(given=given, surname=surname)
    own = (EvidenceRef(record=RecordId("ci-000008"), persona=PersonaId("vy-000008")),)
    changed = fact(FactKind.NAME, "tv-000008", pid(8), value=NameValue(name=name), preferred=True, evidence=own)
    assert pages(tmp_path, FULL, changed)[pid(8)].surname_unknown is unknown


def test_conflicting_birth_is_shown_as_other_value(tmp_path: Path) -> None:
    birth = pages(tmp_path, FULL)[pid(8)].facts[0]
    assert (birth.kind, birth.date) == (FactKind.BIRTH, "4. 10. 1885")
    assert [(o.date, o.place, o.sources[0].label) for o in birth.others] == [("1884", "Lhotka", "od rodiny")]


def test_facts_go_from_birth_to_death(tmp_path: Path) -> None:
    made = pages(tmp_path, OVERVIEW)
    assert [r.kind.value for r in made[pid(8)].facts] == ["birth", "occupation", "death"]
    names = [r for r in made[pid(3)].facts if r.kind is FactKind.NAME]
    assert [(r.label, r.text) for r in names] == [("Jméno po sňatku", "Marie Nováková")]


def test_missing_death_of_an_ancestor_is_said(tmp_path: Path) -> None:
    row = pages(tmp_path, OVERVIEW)[pid(16)].facts[-1]
    assert (row.kind, row.label, row.text, row.sources) == (FactKind.DEATH, "Úmrtí", "zatím nevíme", ())


def test_restricted_fact_is_nowhere(tmp_path: Path) -> None:
    death = sampled(EventFact, "tv-000208", restriction=Restriction.PRIVACY)
    for edition in Edition:
        page = pages(tmp_path, edition, death)[pid(8)]
        assert "tajný" not in page.model_dump_json() and "vyvrácený" not in page.model_dump_json()
        assert czech(FactKind.EMIGRATION) not in page.model_dump_json().lower()
        assert page.years == "* 1885"
        assert page.facts[-1].text == "zatím nevíme"


@pytest.mark.parametrize("edition", list(Edition))
def test_what_tells_a_restricted_birth_is_nowhere(tmp_path: Path, edition: Edition) -> None:
    """The baptism, the register, the grave and the age; what else the register says stays."""
    who, own = pid(8), (EvidenceRef(record=RecordId("ci-000008"), persona=PersonaId("vy-000008")),)
    when = EventValue(date=parse_cs("6. 10. 1885"))
    changed = (
        sampled(EventFact, "tv-000108", restriction=Restriction.PRIVACY),
        fact(FactKind.BAPTISM, "tv-000901", who, value=when, evidence=own),
        fact(FactKind.ORIGIN, "tv-000902", who, value=AttributeValue(text="z mlýna"), evidence=own),
        sampled(EventFact, "tv-000208", value=EventValue(date=parse_cs("1950"), age=Age(original="64 let", years=64))),
        evolve(record("ci-000901", "zd-0006", RecordKind.GRAVESTONE), title="Hrob s letopočtem 1885"),
        persona("vy-000901", "ci-000901"),
        identification("zt-0901", "vy-000901", who),
    )
    with site_context(tmp_path, edition, *changed) as ctx:
        page = next(p for p in person_pages(ctx) if p.id == who)
        found = research(ctx)
        said = page.model_dump_json() + (found.model_dump_json() if found is not None else "")
    assert page.years == "1884–1950"  # what another source says is open, as in an export
    assert "z mlýna" in said
    for secret in ("1885", "64 let", "ci-000008", "ci-000901", "fol. 18"):
        assert secret not in said, secret


def test_overview_sources_are_words_only(tmp_path: Path) -> None:
    for page in pages(tmp_path, OVERVIEW).values():
        for row in page.facts:
            for source in (*row.sources, *(s for o in row.others for s in o.sources)):
                assert (source.detail, source.record, source.url) == (None, None, None)
    source = pages(tmp_path, FULL)[pid(8)].facts[0].sources[0]
    assert (source.label, source.detail) == ("matrika", "Matrika narozených Testov, fol. 18")
    assert source.record == "ci-000008" and source.url is not None


def test_living_children_are_one_link_in_overview(tmp_path: Path) -> None:
    couples = pages(tmp_path, OVERVIEW)[pid(3)].couples
    assert [(c.id, c.name, c.living) for c in couples[0].children] == [(None, ANONYMOUS, True)]


def test_ancestor_twice_has_two_slots_and_also(tmp_path: Path) -> None:
    made = pages(tmp_path, OVERVIEW)
    assert made[pid(9)].also == (13,)
    with site_context(tmp_path, FULL) as ctx:
        slots = ancestor_slots(ctx, ctx.root)
    assert [(s.number, s.line) for s in slots if s.person.id == pid(9)] == [(9, "pj-0002"), (13, "pj-0002")]


def test_card_of_a_living_person(tmp_path: Path) -> None:
    made = pages(tmp_path, FULL)
    for n in (n for n, who in PEOPLE.items() if who.private):
        page = made[pid(n)]
        assert (page.years, page.facts, page.notes, page.mentions, page.research) == ("", (), (), (), None)
    assert not {pid(n) for n, who in PEOPLE.items() if who.private} & pages(tmp_path, OVERVIEW).keys()


def test_above_an_uncertain_parent_everybody_is_uncertain(tmp_path: Path) -> None:
    father = sampled(Person, pid(17))
    slots = {s.number: s.certainty for s in pages(tmp_path, FULL, father)[pid(1)].ancestors}
    assert slots[24] is Certainty.DISPUTED and slots[12] is Certainty.DOCUMENTED


@pytest.mark.parametrize("edition", list(Edition))
def test_birthday_of_a_living_child_is_not_the_date_of_a_fact(tmp_path: Path, edition: Edition) -> None:
    """The record of her daughter's birth in 1983 says where os-0003 lived and what she did, but not when."""
    proof = (EvidenceRef(record=RecordId("ci-000020")),)
    then = AttributeValue(text="Lhotka 7", date=parse_cs("7. 6. 1983"))
    changed = (
        fact(FactKind.RESIDENCE, "tv-000900", pid(3), value=then, evidence=proof),
        fact(FactKind.RESIDENCE, "tv-000901", pid(3), value=evolve(then, text="Testov", date=parse_cs("1970")),
             evidence=proof),
        fact(FactKind.DEATH, "tv-000203", pid(3), value=EventValue(date=parse_cs("1983")), evidence=proof),
    )  # fmt: skip
    rows = {(r.label, r.text): r.date for r in pages(tmp_path, edition, *changed)[pid(3)].facts}
    assert rows["Bydliště", "Lhotka 7"] == "" and rows["Bydliště", "Testov"] == "1970"
    assert rows["Úmrtí", ""] == "1983"  # her own


def test_note_with_a_living_relative_stops_the_overview(tmp_path: Path) -> None:
    with site_context(tmp_path, OVERVIEW, note("Mlýn po něm má vnučka Eva.")) as ctx:
        person_pages(ctx)
        assert [(p.rule, p.entity, p.field) for p in ctx.problems] == [("given_name", "po-0001", "text")]


def _birth(id: str, when: str | None) -> EventFact:
    value = EventValue(date=parse_cs(when) if when else None, place=PlaceRef(place=PlaceId("mi-0001")))
    return sampled(EventFact, id, value=value)


def test_less_told_by_another_source_is_no_other_value(tmp_path: Path) -> None:
    row = pages(tmp_path, FULL, _birth("tv-000402", None))[pid(8)].facts[0]
    assert (row.date, row.place, row.others) == ("4. 10. 1885", "Testov", ())
    assert [s.label for s in row.sources] == ["matrika", "od rodiny"]


def test_other_source_fills_what_the_best_one_leaves_out(tmp_path: Path) -> None:
    row = pages(tmp_path, FULL, _birth("tv-000108", None), _birth("tv-000402", "1884"))[pid(8)].facts[0]
    assert (row.date, row.place, row.others) == ("1884", "Testov", ())


def test_words_in_brackets_follow_without_a_semicolon(tmp_path: Path) -> None:
    job = sampled(AttributeFact, "tv-000308", description="(podle vnučky)")
    assert pages(tmp_path, FULL, job)[pid(8)].facts[1].text == "mlynář (podle vnučky)"


def test_who_stood_by_and_where_the_surname_comes_back(tmp_path: Path) -> None:
    def sponsor(id: str, record: str, name: str) -> Persona:
        made = evolve(persona(id, record, name, "pj-0001"), role=PersonaRole.GODPARENT)
        return evolve(made, details=(TextDetail(kind=DetailKind.OCCUPATION, value="sládek"),))

    one, other = sponsor("vy-000901", "ci-000008", "Novák"), sponsor("vy-000902", "ci-000009", "Novák")
    made = pages(tmp_path, FULL, one, other)
    (baptism, wedding) = made[pid(8)].company
    assert [(s.name, s.role, s.about, s.again) for s in baptism.sponsors] == [
        ("Jan Novák", "kmotr(a)", "sládek", (RecordId("ci-000009"),))
    ]
    assert wedding.record == "ci-000101"
    assert all(page.company == () for page in pages(tmp_path, OVERVIEW, one, other).values())


def test_no_company_from_a_record_with_a_living_person(tmp_path: Path) -> None:
    for id, page in pages(tmp_path, FULL).items():
        assert not page.living or page.company == (), id
