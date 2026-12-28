import re
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import Place, PlaceName
from rodokmen.model.config import ContactConfig, SiteConfig
from rodokmen.model.dates import GenDate
from rodokmen.model.enums import RepositoryKind, SourceKind
from rodokmen.model.family import SiteText
from rodokmen.model.ids import MediaId, PersonId, PlaceId, RecordId, RepositoryId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Record, Repository, Source
from rodokmen.model.values import PlaceRef
from rodokmen.site.fact_rows import source_word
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


def _word(label: str) -> CitedSource:
    return CitedSource(label=label, detail=None, record=None, url=None)


def _book(title: str, **more: object) -> Source:
    changes: dict[str, object] = {"kind": SourceKind.BOOK, "title": title, "repository": None, "shelfmark": None}
    return sampled(Source, "zd-0001", **changes | more)


def _baptism(n: int, **more: object) -> Record:
    """A baptism of somebody long dead, at the first place of the sample."""
    changes: dict[str, object] = {"place": PlaceRef(place=PlaceId("mi-0001"))}
    return evolve(sampled(Record, "ci-000008", **changes | more), id=RecordId(f"ci-0009{n:02d}"))


def _in(year: int, **more: object) -> GenDate:
    return GenDate.model_validate({"original": str(year), "start": {"year": year}} | more)


@pytest.mark.parametrize("kind", [SourceKind.BOOK, SourceKind.WEB, SourceKind.NEWSPAPER, SourceKind.CASUALTY_LIST])
def test_overview_names_a_public_source_once_and_leads_to_it(tmp_path: Path, kind: SourceKind) -> None:
    book = _book("Dějiny mlýnů (1901)", author="A. Autor", kind=kind, url="https://knihy.example.org/mlyny")
    [one] = _cited(tmp_path, OVERVIEW, "ci-000008", "zd-0001", extra=(book,))
    assert one == evolve(_word("A. Autor: Dějiny mlýnů (1901)"), url="https://knihy.example.org/mlyny")


def test_overview_names_a_public_source_without_an_address(tmp_path: Path) -> None:
    assert _cited(tmp_path, OVERVIEW, "zd-0001", extra=(_book("Dějiny mlýnů", url=None),)) == (_word("Dějiny mlýnů"),)


def test_overview_says_where_and_when_the_registers_are_from(tmp_path: Path) -> None:
    there = PlaceRef(place=PlaceId("mi-0002"), house_number="7")
    records = (
        _baptism(1, date=_in(1799)),
        _baptism(2, date=_in(1745), place=there),
        _baptism(3, date=_in(1784)),
        _baptism(4, date=_in(1601, quality="about")),  # a year nobody is sure of is not given as sure
        _baptism(5, date=_in(1602, uncertain_reading=True)),
    )
    names = [sampled(Place, id).current_name for id in ("mi-0001", "mi-0002")]
    [line] = _cited(tmp_path, OVERVIEW, *(r.id for r in records), "zd-0001", extra=records)
    assert line == _word(f"matriky: {names[0]} 1784–1799; {names[1]} 1745")


def test_register_of_one_place_says_where_its_records_are_from(tmp_path: Path) -> None:
    register = sampled(Source, "zd-0001", places=(PlaceId("mi-0002"),), place_periods=())
    record = _baptism(1, date=_in(1745), place=None)
    [line] = _cited(tmp_path, OVERVIEW, record.id, "zd-0001", extra=(register, record))
    assert line == _word(f"matrika: {sampled(Place, 'mi-0002').current_name} 1745")


def test_overview_says_there_are_registers_it_cannot_place(tmp_path: Path) -> None:
    other = evolve(sampled(Source, "zd-0001"), id=SourceId("zd-0099"))
    records = (_baptism(1, date=_in(1745)), _baptism(2, source=other.id, place=None))
    [line] = _cited(tmp_path, OVERVIEW, *(r.id for r in records), extra=(other, *records))
    assert line == _word(f"matriky: {sampled(Place, 'mi-0001').current_name} 1745 a další")


def test_overview_says_only_the_word_for_a_register_from_nowhere(tmp_path: Path) -> None:
    lost = _baptism(1, place=PlaceRef(original="u Evy Novákové"))
    assert _cited(tmp_path, OVERVIEW, lost.id, extra=(lost,)) == (_word("matrika"),)


@pytest.mark.parametrize("kind", [SourceKind.FAMILY_STORY, SourceKind.FAMILY_TREE, SourceKind.DOCUMENT])
def test_overview_does_not_name_what_the_family_has(tmp_path: Path, kind: SourceKind) -> None:
    [word] = _cited(tmp_path, OVERVIEW, "zd-0001", extra=(_book("Sešit po babičce", kind=kind),))
    assert word == _word(source_word(kind))


def test_overview_does_not_name_a_book_the_family_keeps_or_told(tmp_path: Path) -> None:
    shelf = Repository(
        id=RepositoryId("ar-0099"),
        name="Doma",
        kind=RepositoryKind.PRIVATE,
        attribution=sampled(Source, "zd-0001").attribution,
    )
    kept = _book("Sešit receptů", repository=shelf.id)
    (tmp_path / "told").mkdir()
    assert _cited(tmp_path, OVERVIEW, "zd-0001", extra=(shelf, kept)) == (_word("kniha"),)
    told = _book("Sešit receptů", informant=PersonId("os-0008"))
    assert _cited(tmp_path / "told", OVERVIEW, "zd-0001", extra=(told,)) == (_word("kniha"),)


@pytest.mark.parametrize(
    "more",
    [
        {"title": "Vyprávění Evy Novákové"},
        {"author": "Eva Nováková"},
        {"url": "https://knihy.example.org/eva-novakova/"},
        {"url": "https://knihy.example.org/?kdo=Eva%20Nov%C3%A1kov%C3%A1"},
    ],
)
def test_source_with_a_living_name_does_not_get_to_the_overview(tmp_path: Path, more: dict[str, object]) -> None:
    book = _book("Dějiny mlýnů", url=None)
    assert _cited(tmp_path, OVERVIEW, "zd-0001", extra=(evolve(book, **more),)) == (_word("kniha"),)


def test_overview_does_not_name_the_book_with_a_record_of_somebody_living(tmp_path: Path) -> None:
    book = evolve(_book("Kdo je kdo"), id=SourceId("zd-0002"))
    assert _cited(tmp_path, OVERVIEW, "ci-000001", extra=(book,)) == (_word("kniha"),)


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
