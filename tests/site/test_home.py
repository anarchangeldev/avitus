from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.config import ContactConfig, SiteConfig
from rodokmen.model.family import SiteText
from rodokmen.model.ids import MediaId
from rodokmen.site.home import articles, site_info, stats
from rodokmen.site.model import Edition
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
