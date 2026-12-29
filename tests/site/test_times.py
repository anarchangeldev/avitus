from pathlib import Path

from rodokmen.model.ids import PersonId
from rodokmen.queries.calendar import OWN_FILE, HistoricEvent
from rodokmen.queries.homes import Home, Homes
from rodokmen.site.model import Edition
from rodokmen.site.people import person_pages
from rodokmen.site.times import lived_through, milestones
from tests.site.project import site_context


def event(start: int, short: str | None = None, **more: object) -> HistoricEvent:
    kind = "zajímavost" if short else "hledání"
    return HistoricEvent.model_validate({"start": start, "title": "Něco", "kind": kind, "short": short, **more})


def shown(events: list[HistoricEvent], *areas: str, land: str | None = "Česko") -> list[str]:
    homes = Homes((Home(1800, land, frozenset(areas)),))
    return [row.text for row in lived_through(events, 1800, 1850, homes)]


def test_what_only_helps_the_search_never_goes_out() -> None:
    assert shown([event(1810), event(1811, "sucho")]) == ["sucho"]
    assert milestones([event(1810), event(1811, "sucho")]) == ()


def test_only_the_years_of_the_life() -> None:
    assert shown([event(1800, "rok narození"), event(1801, "po něm"), event(1851, "po smrti")]) == ["po něm"]


def test_three_at_most_the_region_and_curiosities_first() -> None:
    region = event(1840, "požár", regions=["Lhota"])
    known = event(1805, "bitva", kind="milník", weight=3)
    rest = [event(1810, "sucho", weight=2), event(1812, "mráz"), event(1815, "vítr")]
    assert shown([known, *rest, region], "Lhota", "okres Kolín") == ["sucho", "mráz", "požár"]
    assert shown([region], "Ves") == []


def test_an_event_of_another_land_or_of_a_group_is_left_out() -> None:
    assert shown([event(1810, "tam", lands=["Slovensko"]), event(1811, "oni", only="Židé")]) == []
    assert shown([event(1810, "tam", lands=["Slovensko"])], land="Slovensko") == ["tam"]


def test_a_milestone_of_a_far_land_stays_on_the_cards_of_its_people() -> None:
    there = event(1810, "tam", kind="milník", lands=["USA"])
    assert shown([there], land="USA") == ["tam"] and milestones([there]) == ()


def test_a_long_milestone_tells_its_end_too() -> None:
    war = event(1618, "začíná válka", kind="milník", end=1648, short_end="konec války", weight=2)
    assert [(m.year, m.text) for m in milestones([war])] == [(1618, "začíná válka"), (1648, "konec války")]


def test_the_living_have_no_times_and_own_events_are_read(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        years = {id: ctx.years(id) for id in ctx.shown}
        own = "".join(
            f'[[events]]\nstart = {year}\ntitle = "Požár"\nkind = "zajímavost"\nshort = "hoří {year}"\n'
            f'regions = ["Testov"]\n'
            for year in range(1700, 2000)
        )
        (ctx.project.root / OWN_FILE).write_text(own, encoding="utf-8")
        pages = person_pages(ctx)
    assert any(p.living for p in pages) and all(not p.times for p in pages if p.living)
    assert any(row.text.startswith("hoří") for p in pages for row in p.times), years
    assert all(isinstance(p.id, PersonId) and len(p.times) <= 3 for p in pages)
