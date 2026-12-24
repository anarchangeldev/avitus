from datetime import date, timedelta
from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventFact
from rodokmen.model.enums import Certainty
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import Ledger
from rodokmen.site.model import Edition, NewsItem
from rodokmen.site.news import advance, news, release_keys
from rodokmen.storage.lists import encode_ledger, read_ledger, write_ledger
from tests.site.family import PEOPLE, pid
from tests.site.project import TODAY, sampled, site_context

FIRST = date(2026, 12, 1)


def made(
    tmp_path: Path, edition: Edition, *new: str, days: dict[str, date] | None = None, changed: tuple[Entity, ...] = ()
) -> tuple[NewsItem, ...]:
    """With the ledger of a release that had everything but `new`; `days` are of what came later."""
    with site_context(tmp_path, edition, *changed) as ctx:
        keys = set(release_keys(ctx))
        assert set(new) | (days or {}).keys() <= keys
        ledger = advance(Ledger(), keys - set(new), FIRST)
        found = news(ctx, evolve(ledger, seen=ledger.seen | (days or {})))
        assert ctx.problems == []
        return found


def said(items: tuple[NewsItem, ...]) -> list[tuple[str, str]]:
    return [(i.kind.value, str(i.person.id if i.person else i.article)) for i in items]


def test_first_release_has_no_news(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        assert news(ctx, Ledger()) == ()
        assert news(ctx, advance(Ledger(), release_keys(ctx), TODAY)) == ()


def test_new_person_with_birth_is_one_item(tmp_path: Path) -> None:
    items = made(tmp_path, Edition.PREHLED, "os-0015", "tv-000115")
    assert said(items) == [("person", "os-0015")]
    assert (items[0].date, items[0].text) == (TODAY, f"Přibyla nová osoba: {PEOPLE[15].name}")


def test_birth_that_came_later_is_news_of_its_own(tmp_path: Path) -> None:
    days = {"os-0015": TODAY - timedelta(days=9)}
    assert said(made(tmp_path, Edition.PREHLED, "tv-000115", days=days)) == [
        ("birth", "os-0015"),
        ("person", "os-0015"),
    ]


def test_kinds_of_news(tmp_path: Path) -> None:
    death = sampled(EventFact, "tv-000212", certainty=Certainty.DOCUMENTED)
    items = made(tmp_path, Edition.PREHLED, "vz-000105#marriage", "tv-000212", "za-0002", changed=(death,))
    assert [(i.kind.value, i.text) for i in items] == [
        ("marriage", f"Doložená svatba: {PEOPLE[8].name} a {PEOPLE[9].name}"),
        ("death", f"Doložené úmrtí: {PEOPLE[12].name}"),
        ("article", "Nový příběh: Vozka ve válce"),
    ]


def test_old_news_is_gone(tmp_path: Path) -> None:
    days = {"za-0001": TODAY - timedelta(days=365), "za-0002": TODAY - timedelta(days=364)}
    with site_context(tmp_path, Edition.PREHLED) as ctx:
        ledger = Ledger(baseline=date(2025, 1, 1), seen=dict.fromkeys(release_keys(ctx), date(2025, 1, 1)) | days)
        assert said(news(ctx, ledger)) == [("article", "za-0002")]


def test_living_person_is_no_news_in_overview(tmp_path: Path) -> None:
    new = ("os-0020", "tv-000120", "vz-000101#marriage", "vz-000102#marriage")
    assert made(tmp_path, Edition.PREHLED, *new) == ()
    assert said(made(tmp_path, Edition.VSE, *new)) == [("person", "os-0020")]


def test_undocumented_fact_and_private_article_are_not_in_the_ledger(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        keys = release_keys(ctx)
        assert len(keys) == len(set(keys))
        assert not {"tv-000105", "za-0003", "tv-000402"} & set(keys) and "tv-000101" in keys
        assert pid(1) in keys


def test_ledger_is_sorted_and_stable(tmp_path: Path) -> None:
    ledger = advance(Ledger(), ["za-0001", "os-10000", "vz-000105#marriage", "os-9999"], FIRST)
    later = advance(ledger, ["os-9999", "os-0001"], TODAY)
    assert later.baseline == FIRST and later.seen["os-9999"] == FIRST and later.seen["os-0001"] == TODAY
    assert later.seen["za-0001"] == FIRST  # it stays when it is gone: should it come back, it is no news
    lines = encode_ledger(later).decode().splitlines()
    assert [x.split('"')[1] for x in lines if "-" in x.split(":")[0]] == [
        "os-0001", "os-9999", "os-10000", "vz-000105#marriage", "za-0001",
    ]  # fmt: skip
    assert read_ledger(tmp_path) == Ledger()
    write_ledger(tmp_path, later)
    assert read_ledger(tmp_path) == later
    before = (tmp_path / "data" / "site_releases.json").read_bytes()
    write_ledger(tmp_path, read_ledger(tmp_path))
    assert (tmp_path / "data" / "site_releases.json").read_bytes() == before
    assert [p.name for p in (tmp_path / "data").iterdir()] == ["site_releases.json"]


def test_database_does_not_mind_the_ledger(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        write_ledger(ctx.project.root, advance(Ledger(), release_keys(ctx), FIRST))
        with ctx.store.read():
            assert ctx.store.integrity() == ()
