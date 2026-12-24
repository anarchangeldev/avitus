from datetime import date, timedelta
from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.common import Place, PlaceName, PlaceParent
from rodokmen.model.conclusions import AttributeValue, EventFact
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty, CoordsSource, FactKind, Hierarchy, PlaceKind
from rodokmen.model.ids import PlaceId, RecordId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import Ledger
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.values import Coords, PlaceRef
from rodokmen.site.model import Edition, NewsItem
from rodokmen.site.news import advance, news, release_keys
from rodokmen.storage.lists import encode_ledger, read_ledger, write_ledger
from tests.factories import fact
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


def test_new_pictures_houses_and_parents(tmp_path: Path) -> None:
    keys = {"so-000004#os-0015", "os-0008#os-0015", "os-0008#os-0016", "mi-0900"}
    items = made(tmp_path, Edition.VSE, *keys, changed=old_house())
    assert sorted((i.kind.value, i.text, i.person and i.person.id) for i in items) == [
        ("house", "Dům na mapě: Lhotka č. 9107", "os-0008"),
        ("parents", f"Nově nalezení rodiče: {PEOPLE[8].name}", "os-0008"),  # both of them, one item
        ("picture", f"Nová fotka nebo dokument: {PEOPLE[15].name}", "os-0015"),
    ]


def test_overview_has_no_news_of_pictures_and_houses(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.PREHLED, *old_house()) as ctx:
        assert not {"so-000004#os-0015", "mi-0900"} & set(release_keys(ctx))
        ledger = advance(Ledger(), (), FIRST)  # as if everything were new
        assert not {"picture", "house"} & {i.kind.value for i in news(ctx, ledger)}


def test_parents_of_a_new_person_are_no_news_of_their_own(tmp_path: Path) -> None:
    items = made(tmp_path, Edition.VSE, "os-0008", "os-0008#os-0015", "os-0008#os-0016")
    assert said(items) == [("person", "os-0008")]


def test_the_living_have_no_news_of_pictures_and_parents(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        ledger = advance(Ledger(), (), FIRST)
        kinds = {i.kind.value for i in news(ctx, ledger) if i.person is not None and i.person.living}
        assert kinds == {"person"}
        assert "so-000001#os-0001" in release_keys(ctx)  # so that it is no news when they die


def test_a_kind_the_ledger_does_not_know_yet_begins_with_the_next_release(tmp_path: Path) -> None:
    """What had been on the website for long must not come out as new only because it is watched now."""
    with site_context(tmp_path, Edition.VSE, *old_house()) as ctx:
        keys = set(release_keys(ctx))
        before = Ledger(
            baseline=FIRST, seen=dict.fromkeys((k for k in keys if "#os-" not in k and k != "mi-0900"), FIRST)
        )
        assert news(ctx, before) == ()
        after = advance(before, keys - {"mi-0900"}, TODAY - timedelta(days=3))
        assert after.baseline == FIRST
        assert said(news(ctx, after)) == [("house", "os-0008")]
        write_ledger(tmp_path, after)
        assert read_ledger(tmp_path) == after


def old_house() -> tuple[Entity, ...]:
    """A residence of os-0008 in a house whose point is a place of its own."""
    village = sampled(Place, "mi-0002")
    house = evolve(
        village,
        id=PlaceId("mi-0900"),
        kind=PlaceKind.BUILDING,
        names=(PlaceName(text="č. p. 9107"),),
        parents=(PlaceParent(place=village.id, hierarchy=Hierarchy.CIVIL),),
        coords=Coords(lat=49.2105, lon=15.5205, source=CoordsSource.RUIAN),
    )
    lived = AttributeValue(
        text="tady bydlel", date=parse_cs("1850"), place=PlaceRef(place=village.id, house_number="9107")
    )
    proof = (EvidenceRef(record=RecordId("ci-000008")),)
    return house, fact(FactKind.RESIDENCE, "tv-000900", pid(8), value=lived, evidence=proof)


def test_database_does_not_mind_the_ledger(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        write_ledger(ctx.project.root, advance(Ledger(), release_keys(ctx), FIRST))
        with ctx.store.read():
            assert ctx.store.integrity() == ()
