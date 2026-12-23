from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import Couple, Person
from rodokmen.model.enums import LifeStatus
from rodokmen.model.ids import SurnameId
from rodokmen.model.values import PersonName
from rodokmen.site.families import LINE_COLORS, couple_views, couples_of, family_pages, line_pages
from rodokmen.site.model import ANONYMOUS, Edition, FamilyPage
from rodokmen.site.texts import to_html
from tests.site.family import COUPLES, PEOPLE, couple_id, pid
from tests.site.project import sampled, site_context
from tests.site.sample import sample_site

FULL, OVERVIEW = Edition.VSE, Edition.PREHLED


@pytest.mark.parametrize("edition", list(Edition))
def test_families_and_lines_come_to_the_sample(tmp_path: Path, edition: Edition) -> None:
    expected = sample_site(edition)
    with site_context(tmp_path, edition) as ctx:
        assert [_by_id(f) for f in family_pages(ctx)] == [_by_id(f) for f in expected.families]
        assert line_pages(ctx) == expected.lines
        assert ctx.problems == []


def _by_id(family: FamilyPage) -> FamilyPage:
    """The sample lists the children by ID, the website by age."""
    return evolve(family, children=tuple(sorted(family.children, key=lambda c: str(c.id))))


def test_marriage_of_a_living_partner_has_no_date(tmp_path: Path) -> None:
    with site_context(tmp_path, FULL) as ctx:
        for page in family_pages(ctx):
            pair = COUPLES[page.id.number]
            living = any(n is not None and PEOPLE[n].private for n in (pair.first, pair.second))
            assert bool(page.marriage) == (bool(pair.married) and not living)
            assert not (living and page.records)


def test_family_of_only_living_partners_is_not_in_overview(tmp_path: Path) -> None:
    with site_context(tmp_path, OVERVIEW) as ctx:
        assert couple_id(101) not in {f.id for f in family_pages(ctx)}


def test_partner_known_by_name_may_be_living(tmp_path: Path) -> None:
    """The widow of somebody born in 1945 has no card that would say so."""
    couple = sampled(Couple, couple_id(110), partners=(pid(25),), partner_name=PersonName(given="Dorota"))
    with site_context(tmp_path, OVERVIEW, couple) as ctx:
        page = next(f for f in family_pages(ctx) if f.id == couple.id)
        assert [p.name for p in page.partners] == [PEOPLE[25].name, ANONYMOUS]
    with site_context(tmp_path, FULL, couple) as ctx:
        page = next(f for f in family_pages(ctx) if f.id == couple.id)
        assert page.partners[1].name == "Dorota"


def test_wedding_of_a_partner_who_may_live_is_theirs(tmp_path: Path) -> None:
    """Of the widow of a dead man only the name is known; the wedding would say how old she is."""
    wedding = sampled(Couple, couple_id(105)).events[0]
    name = PersonName(given="Dorota", surname="Malá")
    couple = sampled(Couple, couple_id(110), partners=(pid(25),), partner_name=name, events=(wedding,))
    old = evolve(couple, partners=(pid(19),))
    with site_context(tmp_path, FULL, couple) as ctx:
        page = next(f for f in family_pages(ctx) if f.id == couple.id)
        assert (page.marriage, page.records) == ("", ())
        assert [c.marriage for c in couple_views(ctx, pid(25)) if c.partner and c.partner.name == "Dorota Malá"] == [""]
    with site_context(tmp_path, OVERVIEW, couple) as ctx:
        to_html(ctx, "Přijela Dorota Malá.", entity="po-0001", field="text")
        assert [p.rule for p in ctx.problems] == ["living_name"]
    (tmp_path / "old").mkdir()
    with site_context(tmp_path / "old", FULL, old) as ctx:
        assert next(f for f in family_pages(ctx) if f.id == couple.id).marriage


@pytest.mark.parametrize("edition", list(Edition))
def test_living_children_stand_last(tmp_path: Path, edition: Edition) -> None:
    """Between two dead ones they would tell how old they are; also when the couple is ordered by hand."""
    late = evolve(sampled(Person, pid(21)), life=LifeStatus.DECEASED)
    couple = sampled(Couple, couple_id(102), child_order=(pid(20), pid(1), pid(21)))
    with site_context(tmp_path, edition, late, couple) as ctx:
        dead = PEOPLE[21].name
        for children in (
            next(f for f in family_pages(ctx) if f.id == couple.id).children,
            couple_views(ctx, pid(3))[0].children,
        ):
            living = ["Eva Nováková", "Jan Novák"] if edition is FULL else [ANONYMOUS]
            assert [c.name for c in children] == [dead, *living]
        assert ctx.by_age([pid(20), pid(21), pid(1)]) == [pid(21), pid(20), pid(1)]


def test_line_of_a_living_founder_is_not_in_overview(tmp_path: Path) -> None:
    line = sampled(Surname, "pj-0010", family=pid(1))
    with site_context(tmp_path, OVERVIEW, line) as ctx:
        assert line.id not in {x.id for x in line_pages(ctx)}
    with site_context(tmp_path, FULL, line) as ctx:
        assert next(x for x in line_pages(ctx) if x.id == line.id).color in LINE_COLORS


def test_order_of_couples_given_by_hand(tmp_path: Path) -> None:
    with site_context(tmp_path, OVERVIEW) as ctx:
        assert [c.id for c in couples_of(ctx, pid(9))] == [couple_id(106), couple_id(105)]
    person = evolve(sampled(Person, pid(9)), couple_order=(couple_id(105), couple_id(106)))
    with site_context(tmp_path, FULL, person) as ctx:
        assert [c.id for c in couples_of(ctx, pid(9))] == [couple_id(105), couple_id(106)]


def test_line_tells_its_public_note_not_the_working_one(tmp_path: Path) -> None:
    with site_context(tmp_path, FULL) as ctx:
        assert ctx.surnames[SurnameId("pj-0001")].note == "Založeno při převodu."
        assert [x.text for x in line_pages(ctx) if x.text] == ["<p>Mlynářský rod od potoka.</p>"]
