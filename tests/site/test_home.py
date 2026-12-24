import re
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import Place, PlaceName
from rodokmen.model.config import ContactConfig, SiteConfig
from rodokmen.model.family import SiteText
from rodokmen.model.ids import MediaId, PlaceId, RecordId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Source
from rodokmen.site.home import articles, site_info, stats
from rodokmen.site.model import CitedSource, Edition, StoryPlace
from rodokmen.site.places import map_places
from tests.site.project import article, sampled, site_context
from tests.site.sample import sample_config, sample_site

FULL, OVERVIEW = Edition.VSE, Edition.PREHLED
PICTURE = MediaId("so-000001")


@pytest.mark.parametrize("edition", list(Edition))
def test_home_comes_to_the_sample(tmp_path: Path, edition: Edition) -> None:
    expected = sample_site(edition)
    with site_context(tmp_path, edition) as ctx:
        assert site_info(ctx, [PICTURE]) == expected.site
        assert stats(ctx) == expected.stats
        made = articles(ctx)
        assert ctx.problems == []
    assert [a.id for a in made] == [a.id for a in expected.articles]
    assert made[0].teaser == expected.articles[0].teaser and made[0].persons == expected.articles[0].persons
    assert made[0].html == expected.articles[0].html
    assert [a.sources for a in made] == [a.sources for a in expected.articles]
    assert [a.places for a in made] == [a.places for a in expected.articles]


@pytest.mark.parametrize("edition", list(Edition))
def test_story_is_where_it_says_even_when_no_ancestor_lived_there(tmp_path: Path, edition: Edition) -> None:
    island = evolve(sampled(Place, "mi-0003"), id=PlaceId("mi-0099"), names=(PlaceName(text="Ostrůvek"),))
    story = evolve(article("Text."), places=(island.id,))
    with site_context(tmp_path, edition, island, story) as ctx:
        assert island.coords is not None
        [place] = articles(ctx)[0].places
        assert place == StoryPlace(name="Ostrůvek", lat=island.coords.lat, lon=island.coords.lon)
        assert ctx.problems == [] and ctx.review == []
        assert "Ostrůvek" not in {p.name for p in map_places(ctx)}


def test_story_at_a_place_nobody_has_found_is_only_reported(tmp_path: Path) -> None:
    lost = evolve(sampled(Place, "mi-0003"), id=PlaceId("mi-0099"), coords=None, parents=())
    with site_context(tmp_path, FULL, lost, evolve(article("Text."), places=(lost.id,))) as ctx:
        assert articles(ctx)[0].places == ()
        assert [(p.rule, p.entity) for p in ctx.review] == [("story_place_nowhere", "za-0001")]


def _cited(tmp_path: Path, edition: Edition, *ids: str, extra: tuple[Entity, ...] = ()) -> tuple[CitedSource, ...]:
    sources = tuple(RecordId(i) if i.startswith("ci-") else SourceId(i) for i in ids)
    with site_context(tmp_path, edition, evolve(article("Text."), sources=sources), *extra) as ctx:
        made = articles(ctx)[0].sources
        assert ctx.problems == []
    return made


def test_record_with_somebody_living_says_no_date(tmp_path: Path) -> None:
    [full] = _cited(tmp_path, FULL, "ci-000001")
    assert full.label and not re.search("[0-9]{4}", full.label + (full.detail or ""))


def test_overview_says_only_the_word_for_a_record_with_somebody_living(tmp_path: Path) -> None:
    [word] = _cited(tmp_path, OVERVIEW, "ci-000001")
    assert word == CitedSource(label=word.label, detail=None, record=None, url=None) and " " not in word.label


def test_source_named_by_a_living_person_does_not_get_to_the_overview(tmp_path: Path) -> None:
    told = sampled(Source, "zd-0001", title="Vyprávění Evy Novákové", author="Eva Nováková")
    [word] = _cited(tmp_path, OVERVIEW, "zd-0001", extra=(told,))
    assert word.label == "matrika" and word.detail is None


@pytest.mark.parametrize("edition", list(Edition))
def test_record_of_a_restricted_fact_is_not_a_source(tmp_path: Path, edition: Edition) -> None:
    assert _cited(tmp_path, edition, "ci-000107") == ()


def test_each_source_and_what_its_title_says_are_there_once(tmp_path: Path) -> None:
    book = sampled(Source, "zd-0001", title="A. Autor: Dějiny mlýnů (1901), sign. 1", author="A. Autor")
    [one] = _cited(tmp_path, FULL, "zd-0001", "zd-0001", extra=(book,))
    assert one.label == "A. Autor: Dějiny mlýnů (1901), sign. 1"
    assert one.detail == "Archiv Smyšlenec" and one.url == "https://archiv.example.org/kniha/1"


def test_private_article_is_not_exported(tmp_path: Path) -> None:
    with site_context(tmp_path, FULL) as ctx:
        assert "za-0003" not in {a.id for a in articles(ctx)}


def test_overview_has_no_intro_image(tmp_path: Path) -> None:
    with site_context(tmp_path, OVERVIEW) as ctx:
        assert site_info(ctx, [PICTURE]).intro_image is None
    with site_context(tmp_path, FULL) as ctx:
        assert site_info(ctx, []).intro_image is None  # the picture is not among those of the edition


def _named(title: str, contact: str) -> SiteConfig:
    return SiteConfig(title=title, contact=ContactConfig(name=contact))


def test_title_with_a_living_name_stops_the_overview(tmp_path: Path) -> None:
    config = evolve(sample_config(), site=_named("Rodokmen Evy Novákové", "Eva Nováková"))
    with site_context(tmp_path, OVERVIEW, config=config) as ctx:
        assert site_info(ctx, []).contact is None  # it is left out, it stops nothing
        assert [(p.rule, p.entity, p.field) for p in ctx.problems] == [("living_name", "rodokmen.toml", "site.title")]
    with site_context(tmp_path, FULL, config=config) as ctx:
        assert site_info(ctx, []).contact == "Eva Nováková"
        assert ctx.problems == []


def test_given_name_alone_is_for_review(tmp_path: Path) -> None:
    changed = article("Ráno Eva pekla."), sampled(SiteText, "intro", paragraphs=("Vítá tě Klára.",))
    with site_context(tmp_path, OVERVIEW, *changed) as ctx:
        articles(ctx)
        site_info(ctx, [])
        assert ctx.problems == []
        assert [(p.rule, p.entity, p.field) for p in ctx.review] == [
            ("lone_name", "za-0001", "text"),
            ("lone_name", "intro", "paragraphs"),
        ]


@pytest.mark.parametrize("edition", list(Edition))
def test_description_with_a_living_relative_stops_the_overview(tmp_path: Path, edition: Edition) -> None:
    site = SiteConfig(title="Rodokmen", description="Pro babičku Evu")
    with site_context(tmp_path, edition, config=evolve(sample_config(), site=site)) as ctx:
        site_info(ctx, [])
        expected = [("given_name", "site.description")] if edition is OVERVIEW else []
        assert [(p.rule, p.field) for p in ctx.problems] == expected
