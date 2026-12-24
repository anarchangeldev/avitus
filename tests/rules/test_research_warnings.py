"""Warnings about unfinished research on invented data: for each rule a project where it fires and ones where not."""

import gzip
import hashlib
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from rodokmen import clock
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import EventValue, Person
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    FactKind,
    LeadState,
    LifeStatus,
    MediaKind,
    PathMode,
    PathState,
    PrivacyOverride,
    ReasoningKind,
    ReasoningState,
    SearchResult,
    SiteTextKey,
)
from rodokmen.model.family import Article, SiteText
from rodokmen.model.ids import Agent, AnyId, ArticleId, LeadId, MediaId, PersonId, ReasoningId, SearchId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect
from rodokmen.model.log import NetworkLog, SearchStartLog
from rodokmen.model.research import Lead, Reasoning, ResearchPath, Search
from rodokmen.model.sources import Source
from rodokmen.model.text import Timestamp
from rodokmen.model.values import Attribution
from rodokmen.project import Project
from rodokmen.research.current import CURRENT_PATH, SEARCH_ENV, SESSION_ENV, set_current_search
from rodokmen.rules.warnings import ResearchWarning, check_warnings
from rodokmen.storage.log import append_log
from tests.factories import attr, evidence_chain, fact, lead, note, person, record, repository, search, source
from tests.project import make_project, open_store

P = "os-0001"
NOW = datetime(2026, 5, 31, 0, 30, tzinfo=clock.now().tzinfo)  # half past midnight: still 30 May in UTC


@pytest.fixture(autouse=True)
def at_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "now", lambda: NOW)
    monkeypatch.delenv(SEARCH_ENV, raising=False)


def found(project: Project, rule: str) -> list[ResearchWarning]:
    with open_store(project) as store:
        warnings = check_warnings(store, project, rule)
    assert all(w.rule == rule and w.hint and all(i in w.message for i in w.ids) for w in warnings)
    return list(warnings)


def fired(root: Path, rule: str, *entities: Entity) -> list[tuple[str, ...]]:
    return [w.ids for w in found(make_project(root, *entities), rule)]


# --- debt_open_search ---


def test_open_search_fires(tmp_path: Path) -> None:
    (warning,) = found(make_project(tmp_path, search("hl-0001")), "debt_open_search")
    assert warning.ids == ("hl-0001",)
    assert warning.hint and "RODOKMEN_SEARCH=hl-0001 rodokmen search end" in warning.hint


@pytest.mark.parametrize(
    "quiet",
    [search("hl-0001", SearchResult.NOT_FOUND), evolve(search("hl-0001"), next_step="projít další knihu")],
)
def test_open_search_quiet_when_ended_or_with_a_next_step(tmp_path: Path, quiet: Search) -> None:
    assert fired(tmp_path, "debt_open_search", quiet) == []


def test_open_search_quiet_for_the_current_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The one in the file belongs to the main session, the one in the environment to its helper."""
    project = make_project(tmp_path, *(search(f"hl-000{n}") for n in (1, 2, 3)))
    set_current_search(tmp_path, SearchId("hl-0001"))
    monkeypatch.setenv(SEARCH_ENV, "hl-0002")
    assert [w.ids for w in found(project, "debt_open_search")] == [("hl-0003",)]


def test_open_search_quiet_for_the_current_one_under_an_older_id(tmp_path: Path) -> None:
    """The search commands follow a merge, so the warning must not tell to end the one in use."""
    project = make_project(tmp_path, search("hl-0001"), search("hl-0002"))
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=SearchId("hl-0009"), new=(SearchId("hl-0001"),)))
    set_current_search(tmp_path, SearchId("hl-0009"))
    assert [w.ids for w in found(project, "debt_open_search")] == [("hl-0002",)]


def test_open_search_survives_a_broken_current_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path, search("hl-0001"), search("hl-0002"))
    set_current_search(tmp_path, SearchId("hl-0001"))
    monkeypatch.setenv(SEARCH_ENV, "nesmysl")
    assert [w.ids for w in found(project, "debt_open_search")] == [("hl-0002",)]
    (tmp_path / CURRENT_PATH).write_bytes(b"\xff\xfe")
    assert len(found(project, "debt_open_search")) == 2


def test_open_search_quiet_for_the_one_another_session_works_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path, search("hl-0001"))
    monkeypatch.setenv(SESSION_ENV, "prvni")
    set_current_search(tmp_path, SearchId("hl-0001"))
    monkeypatch.setenv(SESSION_ENV, "druha")
    assert found(project, "debt_open_search") == []
    os.utime(tmp_path / f"{CURRENT_PATH}-prvni", (0, 0))  # that session is long gone
    assert [w.ids for w in found(project, "debt_open_search")] == [("hl-0001",)]


# --- debt_no_coverage ---


def test_no_coverage_fires(tmp_path: Path) -> None:
    assert fired(tmp_path, "debt_no_coverage", search("hl-0001", SearchResult.FOUND)) == [("hl-0001",)]


def test_no_coverage_quiet(tmp_path: Path) -> None:
    covered = search("hl-0001", SearchResult.FOUND, with_evidence=True)
    assert fired(tmp_path, "debt_no_coverage", source("zd-0001"), covered, search("hl-0002")) == []


def test_no_coverage_quiet_when_nothing_could_be_read(tmp_path: Path) -> None:
    assert fired(tmp_path, "debt_no_coverage", search("hl-0001", SearchResult.UNAVAILABLE)) == []


# --- debt_log ---


def request(at: datetime, search: str | None = None) -> NetworkLog:
    id = SearchId(search) if search else None
    return NetworkLog(event="network", at=at, url="https://archiv.example/1", search=id)


def test_log_fires_once_with_the_count(tmp_path: Path) -> None:
    """Today and yesterday by the local calendar."""
    project = make_project(tmp_path)
    for at in (NOW, NOW - timedelta(hours=1), datetime(2026, 5, 30, 0, 0, tzinfo=NOW.tzinfo)):
        append_log(tmp_path, request(at))
    (warning,) = found(project, "debt_log")
    assert warning.ids == () and "3" in warning.message


def test_log_quiet(tmp_path: Path) -> None:
    """Requests of a search, older ones and other events."""
    project = make_project(tmp_path)
    append_log(tmp_path, request(NOW, "hl-0001"))
    append_log(tmp_path, request(datetime(2026, 5, 29, 23, 59, tzinfo=NOW.tzinfo)))
    append_log(tmp_path, SearchStartLog(event="search_start", at=NOW, goal="Cíl"))
    assert found(project, "debt_log") == []


def test_log_finds_yesterday_in_a_packed_month(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = make_project(tmp_path)
    for day in (30, 31):
        append_log(tmp_path, request(datetime(2026, 5, day, 12, tzinfo=NOW.tzinfo)))
    days = sorted((tmp_path / "log").glob("2026-05-*.jsonl"))
    (tmp_path / "log" / "2026-05.jsonl.gz").write_bytes(gzip.compress(b"".join(d.read_bytes() for d in days)))
    for d in days:
        d.unlink()
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 6, 1, 12, tzinfo=NOW.tzinfo))
    (warning,) = found(project, "debt_log")
    assert "1" in warning.message


def test_log_skips_a_broken_line(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    rel = append_log(tmp_path, request(NOW))
    with (tmp_path / rel).open("ab") as f:
        f.write(b"\xff{\n")
    append_log(tmp_path, request(NOW))
    (warning,) = found(project, "debt_log")
    assert "2" in warning.message


# --- debt_media ---


def media(id: str, path: str) -> MediaFile:
    return MediaFile(
        id=MediaId(id), kind=MediaKind.SCAN, path=path, sha256="0" * 64, size=1, mime="image/jpeg",
        attribution=attr(),
    )  # fmt: skip


def touch(root: Path, *paths: str) -> None:
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(b"x")


def test_media_fires(tmp_path: Path) -> None:
    project = make_project(tmp_path, media("so-000001", "vyzkum/a/1.jpg"))
    touch(tmp_path, "vyzkum/a/1.jpg", "vyzkum/a/2.jpg", "dokumenty/list.pdf")
    assert [w.ids for w in found(project, "debt_media")] == [("dokumenty/list.pdf",), ("vyzkum/a/2.jpg",)]


def test_media_quiet(tmp_path: Path) -> None:
    """Known files, dotfiles, dot folders, READMEs and other folders."""
    project = make_project(tmp_path, media("so-000001", "vyzkum/k\u0159est.jpg"))
    touch(
        tmp_path,
        "vyzkum/k\u0159est.jpg",
        "vyzkum/.DS_Store",
        "vyzkum/a/.cache/b/1.jpg",
        "vyzkum/a/README.md",
        "soukrome/x.jpg",
    )
    assert found(project, "debt_media") == []


def test_media_quiet_on_a_copy_of_a_stored_file(tmp_path: Path) -> None:
    """`media add` refuses the copy, so nothing could be done about it; another file of the same size is a debt."""
    stored = evolve(media("so-000001", "vyzkum/a/1.json"), sha256=hashlib.sha256(b"x").hexdigest())
    project = make_project(tmp_path, stored)
    touch(tmp_path, "vyzkum/a/1.json", "vyzkum/a/2.json", "vyzkum/b/1.json")
    (tmp_path / "vyzkum/b/3.json").write_bytes(b"y")
    assert [w.ids for w in found(project, "debt_media")] == [("vyzkum/b/3.json",)]


def test_media_quiet_on_another_unicode_form_of_the_name(tmp_path: Path) -> None:
    project = make_project(tmp_path, media("so-000001", "vyzkum/k\u0159est.jpg"))
    touch(tmp_path, "vyzkum/kr\u030cest.jpg")
    if not (tmp_path / "vyzkum/k\u0159est.jpg").exists():
        pytest.skip("this disk tells the names apart")
    assert found(project, "debt_media") == []


def test_media_quiet_on_another_spelling_of_the_same_file(tmp_path: Path) -> None:
    """A disk that ignores case has one file under both names."""
    project = make_project(tmp_path, media("so-000001", "vyzkum/A/Krest.JPG"))
    touch(tmp_path, "vyzkum/a/krest.jpg")
    if not (tmp_path / "vyzkum/A/Krest.JPG").exists():
        pytest.skip("this disk tells the names apart")
    assert found(project, "debt_media") == []


def test_media_does_not_follow_links(tmp_path: Path) -> None:
    root, outside = tmp_path / "p", tmp_path / "outside"
    project = make_project(root)
    touch(outside, "1.jpg")
    touch(root, "vyzkum/a/2.jpg")
    (root / "vyzkum/out").symlink_to(outside)
    (root / "vyzkum/a/out.jpg").symlink_to(outside / "1.jpg")
    (root / "vyzkum/a/loop").symlink_to(root / "vyzkum")
    (root / "dokumenty").symlink_to(outside)
    assert [w.ids for w in found(project, "debt_media")] == [("vyzkum/a/2.jpg",)]


# --- leads ---


def path(state: PathState) -> ResearchPath:
    return ResearchPath(text="projít knihu", mode=PathMode.ONLINE, state=state)


def written(at: Timestamp | None) -> Attribution:
    return Attribution(by=Agent("claude"), at=at)


@pytest.mark.parametrize("state", [LeadState.NEW, LeadState.IN_PROGRESS])
def test_lead_no_path_fires(tmp_path: Path, state: LeadState) -> None:
    done = evolve(lead("st-0002", state=state), paths=(path(PathState.DONE),))
    assert fired(tmp_path, "lead_no_path", lead("st-0001", state=state), done) == [("st-0001",), ("st-0002",)]


def test_lead_no_path_quiet(tmp_path: Path) -> None:
    going = evolve(lead("st-0001"), paths=(path(PathState.DONE), path(PathState.OPEN)))
    assert fired(tmp_path, "lead_no_path", going, lead("st-0002", state=LeadState.PARKED)) == []


@pytest.mark.parametrize("at", [date(2026, 4, 30), datetime(2026, 4, 30, 12, tzinfo=UTC)])
def test_lead_stale_fires(tmp_path: Path, at: Timestamp) -> None:
    (warning,) = found(make_project(tmp_path, evolve(lead("st-0001"), attribution=written(at))), "lead_stale")
    assert warning.ids == ("st-0001",) and "31" in warning.message


@pytest.mark.parametrize(
    ("at", "state"),
    [
        (date(2026, 5, 1), LeadState.NEW),
        (datetime(2026, 4, 30, 23, tzinfo=UTC), LeadState.NEW),  # 1 May in Prague
        (None, LeadState.NEW),
        (date(2020, 1, 1), LeadState.IN_PROGRESS),
    ],
)
def test_lead_stale_quiet(tmp_path: Path, at: Timestamp | None, state: LeadState) -> None:
    assert fired(tmp_path, "lead_stale", evolve(lead("st-0001", state=state), attribution=written(at))) == []


def reasoning(state: ReasoningState, about: tuple[AnyId, ...] = ()) -> Reasoning:
    return Reasoning(
        id=ReasoningId("uv-0001"), kind=ReasoningKind.DEAD_END, state=state, text="Nevede nikam.", about=about,
        attribution=attr(),
    )  # fmt: skip


CLOSED = lead("st-0001", state=LeadState.REJECTED)


@pytest.mark.parametrize(
    "entities",
    [
        (CLOSED,),
        (lead("st-0001", state=LeadState.PARKED),),
        (CLOSED, reasoning(ReasoningState.WITHDRAWN, (LeadId("st-0001"),))),
        (CLOSED, reasoning(ReasoningState.VALID)),
    ],
)
def test_lead_closed_unexplained_fires(tmp_path: Path, entities: tuple[Entity, ...]) -> None:
    assert fired(tmp_path, "lead_closed_unexplained", *entities) == [("st-0001",)]


@pytest.mark.parametrize(
    "entities",
    [
        (evolve(CLOSED, justification="Jiná rodina."),),
        (CLOSED, reasoning(ReasoningState.VALID, (LeadId("st-0001"),))),
        (
            evolve(CLOSED, attribution=evolve(attr(), reasoning=ReasoningId("uv-0001"))),
            reasoning(ReasoningState.VALID),
        ),
        (lead("st-0001", state=LeadState.CONFIRMED), lead("st-0002")),
    ],
)
def test_lead_closed_unexplained_quiet(tmp_path: Path, entities: tuple[Entity, ...]) -> None:
    assert fired(tmp_path, "lead_closed_unexplained", *entities) == []


# --- privacy_mark ---

LIVING = evolve(person(P), life=LifeStatus.LIVING)
MARKED = f"Vypráví {{{P}}} a znovu {{{P}|Jan}}."


def article(text: str, public: bool = True) -> Article:
    return Article(id=ArticleId("za-0001"), title="Mlýn", text=text, order=1, public=public, attribution=attr())


def public_lead() -> Lead:
    return evolve(lead("st-0001"), description=MARKED, public=True)


@pytest.mark.parametrize(
    ("entity", "key"),
    [
        (evolve(note("po-0001", MARKED), public=True), "po-0001"),
        (public_lead(), "st-0001"),
        (article(MARKED), "za-0001"),
        (SiteText(key=SiteTextKey.INTRO, paragraphs=("Úvod.", MARKED), attribution=attr()), "intro"),
    ],
)
def test_privacy_mark_fires_once(tmp_path: Path, entity: Entity, key: str) -> None:
    assert fired(tmp_path, "privacy_mark", LIVING, entity) == [(key, P)]


@pytest.mark.parametrize(
    ("who", "entity"),
    [
        (LIVING, note("po-0001", MARKED)),
        (LIVING, article(MARKED, public=False)),
        (LIVING, article("Bez značky.")),
        (person(P), article(MARKED)),
        (evolve(LIVING, privacy=PrivacyOverride.PUBLISH), article(MARKED)),
    ],
)
def test_privacy_mark_quiet(tmp_path: Path, who: Person, entity: Entity) -> None:
    assert fired(tmp_path, "privacy_mark", who, entity) == []


JAN = (LIVING, *evidence_chain(P), fact(FactKind.NAME, "tv-000001", P))  # Jan Testovský


def published(**texts: str) -> MediaFile:
    return evolve(media("so-000001", "vyzkum/1.jpg"), publish=True, **texts)


@pytest.mark.parametrize(
    ("entity", "key"),
    [
        (evolve(note("po-0001", "Vypráví Jan Testovský."), public=True), "po-0001"),
        (evolve(lead("st-0001", "Dědictví Jana Testovského"), public=True), "st-0001"),
        (evolve(lead("st-0001"), public=True, paths=(ResearchPath(text="zeptat se Jana Testovského",
                mode=PathMode.FAMILY, state=PathState.OPEN),)), "st-0001"),
        (evolve(article("Text."), teaser="U Jana Testovského"), "za-0001"),
        (SiteText(key=SiteTextKey.FOOTER, paragraphs=("Píše Jan Testovský.",), attribution=attr()), "footer"),
        (published(caption="Jan Testovský na mlýně"), "so-000001"),
        (published(found="v pozůstalosti Jana Testovského"), "so-000001"),
        (evolve(note("po-0001", "Bez jména."), public=True, about=(PersonId(P),)), "po-0001"),
    ],
)  # fmt: skip
def test_check_reports_unmarked_name_in_note_about_and_caption(tmp_path: Path, entity: Entity, key: str) -> None:
    assert fired(tmp_path, "privacy_mark", *JAN, entity) == [(key, P)]


@pytest.mark.parametrize(
    "entity",
    [
        note("po-0001", "Vypráví Jan Testovský."),
        evolve(note("po-0001", "Vypráví Jan Testovský."), about=(PersonId(P),)),
        evolve(published(caption="Jan Testovský"), publish=False),
        published(why="ptal se Jan Testovský"),
        article("Testovský mlýn"),
    ],
)
def test_unmarked_name_quiet(tmp_path: Path, entity: Entity) -> None:
    assert fired(tmp_path, "privacy_mark", *JAN, entity) == []


def test_unmarked_name_says_that_it_may_be_a_namesake(tmp_path: Path) -> None:
    other = "os-0002"
    dead = (person(other), *evidence_chain(other), fact(FactKind.NAME, "tv-000002", other))
    (warning,) = found(make_project(tmp_path, *JAN, *dead, article("Jan Testovský")), "privacy_mark")
    assert "zemřelého" in warning.message


@pytest.mark.parametrize(("born", "count"), [("1. 5. 1801", 0), ("1. 5. 1990", 1)])
def test_privacy_mark_takes_the_year_of_birth(tmp_path: Path, born: str, count: int) -> None:
    unknown = evolve(person(P), life=LifeStatus.UNKNOWN)
    birth = fact(FactKind.BIRTH, "tv-000001", P, value=EventValue(date=parse_cs(born)))
    assert len(fired(tmp_path, "privacy_mark", unknown, *evidence_chain(P), birth, article(MARKED))) == count


# --- verified_changed ---


def verified(read: Timestamp | None, changed: Timestamp | None, verified: bool = True) -> tuple[Entity, ...]:
    r = evolve(
        record("ci-000001", "zd-0001"),
        verified=verified,
        read_by=Attribution(by=Agent("user"), at=read),
        attribution=evolve(attr(), changed=changed),
    )
    return source("zd-0001"), r


@pytest.mark.parametrize(
    ("read", "changed"),
    [
        (date(2026, 5, 1), date(2026, 5, 2)),
        (date(2026, 5, 1), datetime(2026, 5, 1, 23, tzinfo=UTC)),  # 2 May in Prague
        (datetime(2026, 5, 1, 10, tzinfo=UTC), datetime(2026, 5, 1, 11, tzinfo=UTC)),
    ],
)
def test_verified_changed_fires(tmp_path: Path, read: Timestamp, changed: Timestamp) -> None:
    assert fired(tmp_path, "verified_changed", *verified(read, changed)) == [("ci-000001",)]


@pytest.mark.parametrize(
    "entities",
    [
        verified(date(2026, 5, 1), None),
        verified(None, date(2026, 5, 1)),
        verified(date(2026, 5, 1), datetime(2026, 5, 1, 12, tzinfo=UTC)),  # the same day: the order is unknown
        verified(datetime(2026, 5, 1, 11, tzinfo=UTC), datetime(2026, 5, 1, 10, tzinfo=UTC)),
        verified(date(2026, 5, 1), date(2026, 5, 2), verified=False),
        (source("zd-0001"), evolve(record("ci-000001", "zd-0001"), verified=True)),
    ],
)
def test_verified_changed_quiet(tmp_path: Path, entities: tuple[Entity, ...]) -> None:
    assert fired(tmp_path, "verified_changed", *entities) == []


def test_broken_files_do_not_stop_the_check(tmp_path: Path) -> None:
    """The integrity rules report them; the year of birth in a broken fact counts as unknown, so the person as
    private."""
    unknown = evolve(person(P), life=LifeStatus.UNKNOWN)
    birth = fact(FactKind.BIRTH, "tv-000001", P, value=EventValue(date=parse_cs("1801")))
    project = make_project(tmp_path, unknown, *evidence_chain(P), birth, article(MARKED), search("hl-0001"), CLOSED)
    with open_store(project) as store:  # the index still knows the facts, only the files are broken since
        for name in ("fact/tv-000001", "search/hl-0001", "record/ci-000001"):
            (tmp_path / "data" / f"{name}.json").write_text("{", encoding="utf-8")
        rules = [w.rule for w in check_warnings(store, project)]
    assert rules == ["lead_closed_unexplained", "privacy_mark", "source_incomplete", "article_no_sources"]


# --- same_source ---------------------------------------------------------------------------------------------------

_BOOK = "https://example.org/kniha/7"


def _book(id: str, **changes: object) -> Source:
    return evolve(source(id), **changes)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({"url": _BOOK}, {"url": _BOOK}),
        ({"url": _BOOK, "shelfmark": "Testov 7"}, {"url": _BOOK}),
        (
            {"repository": "ar-0001", "shelfmark": "Testov 7", "url": f"{_BOOK}?s=1"},
            {"repository": "ar-0001", "shelfmark": "Testov 7", "url": f"{_BOOK}?s=9"},
        ),
    ],
)
def test_one_book_twice(tmp_path: Path, first: dict[str, object], second: dict[str, object]) -> None:
    project = make_project(tmp_path, repository("ar-0001"), _book("zd-0001", **first), _book("zd-0002", **second))
    (warning,) = found(project, "same_source")
    assert warning.ids == ("zd-0001", "zd-0002")
    assert "source merge zd-0001 zd-0002" in (warning.hint or "")


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({}, {}),
        ({"shelfmark": "Testov 7"}, {"shelfmark": "Testov 7"}),  # nobody knows of which archive
        ({"url": _BOOK, "shelfmark": "Testov 7"}, {"url": _BOOK, "shelfmark": "Testov 8"}),
        ({"url": _BOOK}, {"url": _BOOK, "kind": "web"}),
        (
            {"repository": "ar-0001", "fond": "A", "shelfmark": "7"},
            {"repository": "ar-0001", "fond": "B", "shelfmark": "7"},
        ),
    ],
)
def test_two_books(tmp_path: Path, first: dict[str, object], second: dict[str, object]) -> None:
    project = make_project(tmp_path, repository("ar-0001"), _book("zd-0001", **first), _book("zd-0002", **second))
    assert found(project, "same_source") == []
