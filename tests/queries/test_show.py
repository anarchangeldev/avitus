"""`show <id>`: the entity file, who refers to it, and the extra of its kind."""

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.errors import RodokmenError
from rodokmen.model.common import PlaceParent
from rodokmen.model.conclusions import EventValue
from rodokmen.model.dates import YearRange
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    DetailKind,
    FactKind,
    Hierarchy,
    PathMode,
    PathState,
    PersonaRole,
    PlaceKind,
    SearchResult,
    Thoroughness,
)
from rodokmen.model.ids import EntityId, PersonaId, PersonId, PlaceId, SearchId, SourceId, SurnameId, parse_id
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.lists import IdRedirect
from rodokmen.model.research import Coverage, ResearchPath, Search
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import DateDetail, PersonaName, PlaceDetail, PlaceRef
from rodokmen.project import Project
from rodokmen.queries.resolve import Resolved, resolve_id
from rodokmen.queries.show import (
    CoveredYears,
    LeadExtra,
    LeadPath,
    PersonExtra,
    PlaceAncestor,
    PlaceExtra,
    ShowOutput,
    SourceExtra,
    SurnameExtra,
    WanderingLine,
    show,
)
from rodokmen.queries.views import Clipped, SearchLine
from rodokmen.storage.store import Store
from tests.factories import (
    attr,
    couple,
    evidence_chain,
    fact,
    lead,
    note,
    parent_child,
    person,
    place,
    record,
    source,
    surname,
)
from tests.project import make_project, open_store

ALL = None


def run_show(project: Project, id: str, limit: int | None = 10) -> ShowOutput:
    with open_store(project) as store:
        return show(store, parse_id(id), limit)


def covering(id: str, *coverage: Coverage) -> Search:
    return Search(
        id=SearchId(id),
        goal="Hledání",
        started=date(2026, 1, 2),
        coverage=coverage,
        result=SearchResult.FOUND,
        attribution=attr(),
    )


def part(start: int | None, thoroughness: Thoroughness, source: str = "zd-0001") -> Coverage:
    years = None if start is None else YearRange(start=start, end=start + 9)
    return Coverage(source=SourceId(source), years=years, thoroughness=thoroughness)


def placed(place_id: str | None = None, original: str | None = None) -> PlaceRef:
    return PlaceRef(place=PlaceId(place_id) if place_id else None, original=original)


def mention(
    n: int,
    given: str,
    *,
    when: str | None = None,
    record_when: str | None = None,
    at: PlaceRef | None = None,
    record_at: PlaceRef | None = None,
    surname_id: str = "pj-0001",
) -> tuple[Record, Persona]:
    """A record and a persona in it; `when`/`at` are the persona's own, `record_*` the record's."""
    rec = record(f"ci-{n:06d}", "zd-0001")
    rec = Record.model_validate(
        rec.model_dump() | {"date": parse_cs(record_when) if record_when else None, "place": record_at}
    )
    details: list[DateDetail | PlaceDetail] = []
    if when:
        details.append(DateDetail(kind=DetailKind.EVENT_DATE, value=parse_cs(when)))
    if at:
        details.append(PlaceDetail(kind=DetailKind.EVENT_PLACE, value=at))
    persona = Persona(
        id=PersonaId(f"vy-{n:06d}"),
        record=rec.id,
        role=PersonaRole.PRINCIPAL,
        names=(
            PersonaName(
                original=f"{given} Novák", given=given or None, surname="Novák", surname_id=SurnameId(surname_id)
            ),
        ),
        details=tuple(details),
        attribution=attr(),
    )
    return rec, persona


def test_source_shows_backlinks_and_covered_years(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        source("zd-0002"),
        record("ci-000002", "zd-0001"),
        record("ci-000001", "zd-0001"),
        covering("hl-0001", part(1820, Thoroughness.ORIENTATION), part(None, Thoroughness.INDEX_ONLY)),
        covering("hl-0002", part(1800, Thoroughness.WITH_EVIDENCE), part(1700, Thoroughness.WITH_EVIDENCE, "zd-0002")),
    )

    out = run_show(project, "zd-0001")

    assert (out.id, out.kind, out.redirected_from) == ("zd-0001", EntityKind.SOURCE, None)
    assert out.entity == json.loads((project.root / "data/source/zd-0001.json").read_text(encoding="utf-8"))
    assert out.backlinks == Clipped[str](items=("ci-000001", "ci-000002", "hl-0001", "hl-0002"))
    assert out.extra == SourceExtra(
        records=2,
        coverage=Clipped[CoveredYears](
            items=(
                CoveredYears(
                    search=SearchId("hl-0002"),
                    years=YearRange(start=1800, end=1809),
                    thoroughness=Thoroughness.WITH_EVIDENCE,
                ),
                CoveredYears(
                    search=SearchId("hl-0001"),
                    years=YearRange(start=1820, end=1829),
                    thoroughness=Thoroughness.ORIENTATION,
                ),
                CoveredYears(search=SearchId("hl-0001"), years=None, thoroughness=Thoroughness.INDEX_ONLY),
            )
        ),
    )


def test_backlinks_and_coverage_are_clipped_without_detail(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        source("zd-0001"),
        *(record(f"ci-{n:06d}", "zd-0001") for n in range(1, 301)),
        *(covering(f"hl-{n:04d}", part(1700 + n, Thoroughness.WITH_EVIDENCE)) for n in range(1, 41)),
    )

    short = run_show(project, "zd-0001")
    full = run_show(project, "zd-0001", ALL)

    assert (len(short.backlinks.items), short.backlinks.more) == (10, 330)
    assert isinstance(short.extra, SourceExtra)
    assert (short.extra.records, len(short.extra.coverage.items), short.extra.coverage.more) == (300, 10, 30)
    assert len(short.model_dump_json()) < 3000
    assert (len(full.backlinks.items), full.backlinks.more) == (340, 0)


def test_place_shows_its_parents_and_counts(tmp_path: Path) -> None:
    def under(id: str, hierarchy: Hierarchy) -> PlaceParent:
        return PlaceParent(place=PlaceId(id), hierarchy=hierarchy)

    project = make_project(
        tmp_path,
        surname("pj-0001", "Novák", ("novak",)),
        place("mi-0004", "Čechy", kind=PlaceKind.LAND),
        place("mi-0003", "Okres", kind=PlaceKind.DISTRICT, parents=(under("mi-0004", Hierarchy.CIVIL),)),
        place("mi-0002", "Farnost", kind=PlaceKind.PARISH),
        place("mi-0001", "Testov", parents=(under("mi-0003", Hierarchy.CIVIL), under("mi-0002", Hierarchy.CHURCH))),
        source("zd-0001"),
        *evidence_chain("os-0001"),
        person("os-0001"),
        fact(FactKind.BIRTH, "tv-000001", "os-0001", value=EventValue(place=placed("mi-0001"))),
        *mention(101, "Jan", record_at=placed("mi-0001")),
        *mention(102, "Josef", at=placed("mi-0001")),
        note("po-0001", "o {mi-0001}"),
    )

    extra = run_show(project, "mi-0001").extra

    assert extra == PlaceExtra(
        parents=(
            PlaceAncestor(id=PlaceId("mi-0003"), name="Okres", kind=PlaceKind.DISTRICT, hierarchy=Hierarchy.CIVIL),
            PlaceAncestor(id=PlaceId("mi-0002"), name="Farnost", kind=PlaceKind.PARISH, hierarchy=Hierarchy.CHURCH),
            PlaceAncestor(id=PlaceId("mi-0004"), name="Čechy", kind=PlaceKind.LAND, hierarchy=Hierarchy.CIVIL),
        ),
        facts=1,
        records=2,
    )


def test_surname_shows_where_and_when_it_occurs(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        surname("pj-0001", "Novák", ("novak",)),
        source("zd-0001"),
        place("mi-0001", "Testov"),
        *mention(1, "Josef Maria", when="1805", at=placed("mi-0001")),
        *mention(2, "Anna", record_when="1801", record_at=placed("mi-0001", "Testow")),
        *mention(3, "Anna", when="1809", record_when="1900", at=placed("mi-0001")),
        *mention(4, "", when="1803", at=placed(original="Neznámov")),
        *mention(5, "Jan", when="1812", at=placed("mi-0001")),
        *mention(6, "Karel", when="1799"),
        *mention(7, "Bez roku", at=placed("mi-0001")),
    )

    extra = run_show(project, "pj-0001").extra

    def line(where: str, decade: int, count: int, years: tuple[int, int], *names: str) -> WanderingLine:
        return WanderingLine(
            place=where,
            decade=decade,
            count=count,
            first_year=years[0],
            last_year=years[1],
            given_names=Clipped[str](items=names),
        )

    assert extra == SurnameExtra(
        wandering=Clipped[WanderingLine](
            items=(
                line("?", 1790, 1, (1799, 1799), "Karel"),
                line("Testov", 1800, 3, (1801, 1809), "Anna", "Josef"),
                line("Neznámov", 1800, 1, (1803, 1803), "?"),
                line("Testov", 1810, 1, (1812, 1812), "Jan"),
            )
        )
    )


def test_lead_shows_its_paths_with_searches(tmp_path: Path) -> None:
    paths = (
        ResearchPath(
            text="Projít matriku " + "a" * 200,
            mode=PathMode.ONLINE,
            state=PathState.DONE,
            searches=(SearchId("hl-0001"),),
        ),
        ResearchPath(text="Napsat do archivu", mode=PathMode.WRITTEN, state=PathState.OPEN),
    )
    clue = lead("st-0001")
    project = make_project(
        tmp_path,
        source("zd-0001"),
        covering("hl-0001", part(1800, Thoroughness.WITH_EVIDENCE)),
        type(clue).model_validate(clue.model_dump() | {"paths": paths}),
    )

    extra = run_show(project, "st-0001").extra

    assert isinstance(extra, LeadExtra)
    first, second = extra.paths.items
    assert first == LeadPath(
        text=("Projít matriku " + "a" * 200)[:119] + "…",
        state=PathState.DONE,
        searches=Clipped[SearchLine](
            items=(
                SearchLine(
                    id=SearchId("hl-0001"),
                    goal="Hledání",
                    started=date(2026, 1, 2),
                    result=SearchResult.FOUND,
                    coverage=1,
                ),
            )
        ),
    )
    assert second.searches == Clipped[SearchLine](items=())


def test_person_gets_advice_and_other_kinds_nothing(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), note("po-0001", "o {os-0001}"))

    out = run_show(project, "os-0001")

    assert out.extra == PersonExtra(hint="použij `rodokmen person show os-0001`")
    assert out.backlinks.items == ("po-0001",)
    assert run_show(project, "po-0001").extra is None


def test_merged_id_shows_the_survivor(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"))
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0002"), new=(PersonId("os-0001"),), note="sloučeno"))

    out = run_show(project, "os-0002")

    assert (out.id, out.redirected_from) == ("os-0001", "os-0002")
    assert out.backlinks.items == ()


def test_cli_show(tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch) -> None:
    make_project(tmp_path, source("zd-0001"), *(record(f"ci-{n:06d}", "zd-0001") for n in range(1, 13)))
    monkeypatch.chdir(tmp_path)

    short = json.loads(cli(["show", "zd-0001"]).stdout)
    assert (short["kind"], short["backlinks"]["more"], short["extra"]["records"]) == ("source", 2, 12)
    assert json.loads(cli(["show", "zd-0001", "--detail"]).stdout)["backlinks"]["more"] == 0
    text = cli(["--text", "show", "zd-0001"]).stdout
    assert "zd-0001 (pramen)" in text and "další: 2" in text

    bad = cli(["show", "nic"])
    assert (bad.exit_code, json.loads(bad.stdout)["error"]) == (2, "bad_id")
    missing = cli(["show", "zd-0009"])
    assert (missing.exit_code, json.loads(missing.stdout)["error"]) == (2, "not_found")


def test_text_of_every_extra(
    tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch
) -> None:
    clue = lead("st-0001")
    path = ResearchPath(
        text="Projít matriku", mode=PathMode.ONLINE, state=PathState.OPEN, searches=(SearchId("hl-0001"),)
    )
    make_project(
        tmp_path,
        person("os-0001"),
        surname("pj-0001", "Novák", ("novak",)),
        place("mi-0002", "Farnost", kind=PlaceKind.PARISH),
        place("mi-0001", "Testov", parents=(PlaceParent(place=PlaceId("mi-0002"), hierarchy=Hierarchy.CHURCH),)),
        source("zd-0001"),
        covering("hl-0001", part(1800, Thoroughness.WITH_EVIDENCE)),
        *mention(1, "Jan", when="1805", at=placed("mi-0001")),
        type(clue).model_validate(clue.model_dump() | {"paths": (path,)}),
    )
    monkeypatch.chdir(tmp_path)

    def text(id: str) -> str:
        return cli(["--text", "show", id]).stdout

    assert "1800–1809 s doklady (hl-0001)" in text("zd-0001")
    assert "Farnost (mi-0002, církevní)" in text("mi-0001")
    assert "1800 Testov 1× (1805–1805): Jan" in text("pj-0001")
    assert "Projít matriku [otevřená]" in text("st-0001") and "hl-0001 nalezeno: Hledání" in text("st-0001")
    assert "rodokmen person show os-0001" in text("os-0001")


def test_split_id_names_the_successors(tmp_path: Path) -> None:
    project = make_project(tmp_path, person("os-0001"), person("os-0002"))
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0003"), new=(PersonId("os-0001"), PersonId("os-0002"))))

    with pytest.raises(RodokmenError) as raised:
        run_show(project, "os-0003")

    assert (raised.value.code, raised.value.hint) == ("not_found", "rozděleno na os-0001, os-0002")


@pytest.mark.parametrize(
    ("id", "kind"), [("vz-000001", EntityKind.PARENT_CHILD), ("vz-000002", EntityKind.COUPLE)], ids=["parent", "couple"]
)
def test_relationships_share_the_vz_series(tmp_path: Path, id: str, kind: EntityKind) -> None:
    project = make_project(
        tmp_path,
        person("os-0001"),
        person("os-0002"),
        *evidence_chain("os-0001"),
        *evidence_chain("os-0002"),
        parent_child("vz-000001", "os-0001", "os-0002", preferred=True),
        couple("vz-000002", "os-0001", "os-0002"),
    )

    out = run_show(project, id)

    assert (out.id, out.kind, out.extra) == (id, kind, None)
    assert out.entity == json.loads((project.root / f"data/{kind.value}/{id}.json").read_text(encoding="utf-8"))


def test_path_text_is_whole_with_detail(tmp_path: Path) -> None:
    text = "a" * 200
    clue = lead("st-0001")
    path = ResearchPath(text=text, mode=PathMode.ONLINE, state=PathState.OPEN)
    project = make_project(tmp_path, type(clue).model_validate(clue.model_dump() | {"paths": (path,)}))

    short, full = run_show(project, "st-0001").extra, run_show(project, "st-0001", ALL).extra

    assert isinstance(short, LeadExtra) and isinstance(full, LeadExtra)
    assert (short.paths.items[0].text, full.paths.items[0].text) == ("a" * 119 + "…", text)


def test_blank_given_name_counts_as_unknown(tmp_path: Path) -> None:
    project = make_project(
        tmp_path, surname("pj-0001", "Novák", ("novak",)), source("zd-0001"), *mention(1, "  ", when="1805")
    )

    extra = run_show(project, "pj-0001").extra

    assert isinstance(extra, SurnameExtra)
    assert extra.wandering.items[0].given_names.items == ("?",)


def test_surname_reads_a_shared_record_and_place_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = mention(1, "Jan", record_when="1805", record_at=placed("mi-0001"))
    second = mention(2, "Anna")[1]
    second = Persona.model_validate(second.model_dump() | {"record": first[0].id})
    project = make_project(
        tmp_path,
        surname("pj-0001", "Novák", ("novak",)),
        source("zd-0001"),
        place("mi-0001", "Testov"),
        *first,
        second,
    )
    read: list[str] = []
    get_as = Store.get_as

    def spy[E: Entity](self: Store, cls: type[E], id: EntityId) -> E:
        read.append(str(id))
        return get_as(self, cls, id)

    monkeypatch.setattr(Store, "get_as", spy)

    run_show(project, "pj-0001")

    assert sorted(read) == ["ci-000001", "mi-0001", "vy-000001", "vy-000002"]


def test_cli_show_reads_one_state(
    tmp_path: Path, cli: Callable[[list[str]], Result], monkeypatch: pytest.MonkeyPatch
) -> None:
    make_project(tmp_path, source("zd-0001"))
    monkeypatch.chdir(tmp_path)
    inside: list[bool] = []
    resolve = resolve_id

    def spy(store: Store, text: str) -> Resolved:
        inside.append(store.conn.in_transaction)
        return resolve(store, text)

    monkeypatch.setattr("rodokmen.commands.show.resolve_id", spy)

    cli(["show", "zd-0001"])

    assert inside == [True]
