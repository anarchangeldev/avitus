import io
import json
import re
import shlex
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from typer.testing import Result

from rodokmen.archives import ADAPTERS
from rodokmen.archives.base import (
    ArchiveContext,
    ImageRequest,
    ImageResult,
    SearchResult,
    VolumeDescription,
    VolumeHit,
    deliver,
)
from rodokmen.archives.browser import snippet, snippet_names
from rodokmen.cli_run import run_command
from rodokmen.commands.archive import run_archive_image, run_archive_search, run_archive_volume
from rodokmen.errors import RodokmenError
from rodokmen.images.ops import OVERVIEW_PIXELS, Box
from rodokmen.model.base import evolve
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import DateQuality, RepositoryKind, SourceKind, SourceQuality
from rodokmen.model.ids import Agent, EntityId, RepositoryId, SourceId
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.model.sources import Repository, Source
from rodokmen.net import brake
from rodokmen.net.clock import FakeClock
from rodokmen.net.http import Request, Response
from rodokmen.output import Output
from rodokmen.write.finding import Finding
from rodokmen.write.resolve import build_entities, resolve_keys
from tests.factories import attr, record, source
from tests.net.fakes import FakeTransport
from tests.project import make_project

START = datetime(2026, 12, 20, 10, 0, tzinfo=UTC).timestamp()
ARON = "https://aron.vychodoceskearchivy.cz"
LISTVIEW = f"{ARON}/api/aron/apu/listview?listType=SEARCH"
BOOK = f"{ARON}/apu/v1"
ARON_NAME = "SOA Zámrsk (ARON)"

type Cli = Callable[[list[str]], Result]


def year(value: int) -> GenDate:
    return GenDate(original=str(value), start=PartialDate(year=value), quality=DateQuality.STATED)


class SampleAdapter:
    """Answers from memory; only `image` reads a file, as if it came from the cache."""

    name = "sample"
    site = "aron.vychodoceskearchivy.cz"

    def __init__(self, scan: Path) -> None:
        self.scan = scan
        self.result = SearchResult(hits=(VolumeHit(id="v1", title="Kniha 1", years="1801-1820", frames=12),), total=1)
        self.kind = SourceKind.PARISH_REGISTER
        self.shelfmark: str | None = "sign. 12"
        self.described: dict[str, Any] = {}  # what one test wants to be different
        self.asked: list[tuple[str, dict[str, str]]] = []
        self.requests: list[ImageRequest] = []

    def search(self, ctx: ArchiveContext, query: str, options: Mapping[str, str]) -> SearchResult:
        self.asked.append((query, dict(options)))
        return self.result

    def volume(self, ctx: ArchiveContext, id: str) -> VolumeDescription:
        volume = VolumeDescription(
            id=id,
            title="Kniha 1",
            shelfmark=self.shelfmark,
            frames=12,
            url=BOOK,
            source_kind=self.kind,
            covers=Period(start=year(1801), end=year(1820)),
        )
        return evolve(volume, **self.described)

    def image(self, ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        self.requests.append(req)
        return deliver(ctx, self, req, self.scan, from_cache=True, notes=("karton 12, obraz 34",))

    def link(self, ctx: ArchiveContext, id: str, frame: int) -> str:
        return f"{BOOK}#{frame}"


@pytest.fixture
def sample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SampleAdapter:
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (3000, 2000)).save(scan)
    adapter = SampleAdapter(scan)
    monkeypatch.setitem(ADAPTERS, "sample", adapter)
    return adapter


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> FakeTransport:
    """Every request of a command ends here; one without a prepared answer fails."""
    fake = FakeTransport()

    def make(rules: object) -> FakeTransport:
        return fake

    monkeypatch.setattr("rodokmen.net.client.UrllibTransport", make)
    return fake


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport) -> Path:
    """The working folder: a project."""
    path = tmp_path / "project"
    make_project(path)
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def online(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("rodokmen.commands.archive.is_online", lambda: True)


def error(result: Result, code: int = 2) -> dict[str, Any]:
    assert result.exit_code == code, result.stdout
    return json.loads(result.stdout)


# --- list ------------------------------------------------------------------------------------------------------------


def site(result: Result, suffix: str) -> dict[str, Any]:
    assert result.exit_code == 0, result.stdout
    return next(site for site in json.loads(result.stdout)["sites"] if site["site"] == suffix)


def test_list_shows_access_limits_and_procedure(cli: Cli, folder: Path) -> None:
    result = cli(["archive", "list"])
    opava, aron = site(result, "archives.cz"), site(result, "aron.vychodoceskearchivy.cz")

    assert (opava["portal"], opava["access"], opava["request_s"]) == (None, "browser", 4)
    assert opava["procedure"] == "reference/archivy/zaopava.md"
    assert (aron["portal"], aron["access"], aron["stopped"]) == ("aron", "script", [])


def test_every_adapter_is_listed(cli: Cli, folder: Path) -> None:
    portals = {site["portal"] for site in json.loads(cli(["archive", "list"]).stdout)["sites"]}
    assert set(ADAPTERS) <= portals


def test_list_as_text_says_how_to_read_each_site(cli: Cli, folder: Path) -> None:
    out = cli(["--text", "archive", "list"]).stdout

    assert "aron – SOA Zámrsk (ARON), aron.vychodoceskearchivy.cz: skriptem, dotaz 1 za 2 s, snímek 1 za 2 s" in out
    assert "ZA Opava, archives.cz: JEN V PROHLÍŽEČI" in out
    assert "actapublica.eu: NEPOUŽÍVAT" in out
    assert "reference/archivy/zaopava.md" in out


def test_list_shows_a_stop(cli: Cli, folder: Path) -> None:
    assert cli(["brake", "stop", "ebadatelna.soapraha.cz", "HTTP", "403"]).exit_code == 3

    praha = site(cli(["archive", "list"]), "soapraha.cz")

    assert [stop["site"] for stop in praha["stopped"]] == ["ebadatelna.soapraha.cz"]
    assert "ZASTAVENO ebadatelna.soapraha.cz do " in cli(["--text", "archive", "list"]).stdout


def test_list_works_with_a_broken_project(cli: Cli, folder: Path) -> None:
    (folder / "rodokmen.toml").write_text("not toml")

    result = cli(["archive", "list"])

    assert site(result, "archives.cz")["access"] == "browser"
    assert "konfiguraci projektu nejde načíst" in result.stderr
    assert error(cli(["archive", "search", "aron", "Lhota"]))["error"] == "config_invalid"


# --- search ----------------------------------------------------------------------------------------------------------


def test_search_passes_the_query_and_options(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    result = cli(["archive", "search", "sample", "Novák", "Jan", "--opt", "fond=A=B", "--opt", "max=5"])

    assert sample.asked == [("Novák Jan", {"fond": "A=B", "max": "5"})]
    data = json.loads(result.stdout)
    assert (data["complete"], data["total"], data["notes"], data["hits"][0]["id"]) == (True, 1, [], "v1")


@pytest.mark.parametrize("options", [["--opt", "fond"], ["--opt", "=x"], ["--opt", "a=1", "--opt", "a=2"]])
def test_malformed_option_is_a_usage_error(cli: Cli, folder: Path, sample: SampleAdapter, options: list[str]) -> None:
    assert error(cli(["archive", "search", "sample", "x", *options]))["error"] == "usage"
    assert sample.asked == []


def test_incomplete_search_cannot_be_overlooked(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    note = "Vypsáno 1 z 300 svazků, chybí 299."
    sample.result = evolve(sample.result, total=300, complete=False, notes=(note,))

    lines = cli(["--text", "archive", "search", "sample", "x"]).stdout.splitlines()

    assert lines[0].startswith("POZOR: VÝSLEDEK JE NEÚPLNÝ. Nalezeno: 1 z 300")
    assert note in lines[1]
    assert lines[-1] == lines[0]  # a long list scrolls the first line away
    assert any("v1" in line and "Kniha 1" in line for line in lines)


def test_json_search_starts_with_what_is_missing(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    keys = list(json.loads(cli(["archive", "search", "sample", "x"]).stdout))
    assert keys == ["complete", "total", "notes", "hits"]


def test_complete_search_as_text(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    sample.result = evolve(sample.result, notes=("Stejnojmenná obec v jiné farnosti.",))

    out = cli(["--text", "archive", "search", "sample", "x"]).stdout

    assert "NEÚPLNÝ" not in out
    assert out.splitlines()[0] == "Pozn.: Stejnojmenná obec v jiné farnosti."
    assert "1801-1820" in out and "snímků: 12" in out


def test_fewer_hits_than_the_portal_reports_are_never_complete(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    sample.result = evolve(sample.result, total=300)  # the adapter forgot to say so

    data = json.loads(cli(["archive", "search", "sample", "x"]).stdout)

    assert data["complete"] is False
    assert "300" in data["notes"][0]
    assert "NEÚPLNÝ. Nalezeno: 1 z 300" in cli(["--text", "archive", "search", "sample", "x"]).stdout


def test_truncated_search_of_the_real_kramerius(folder: Path) -> None:
    body = (Path(__file__).parent / "archives" / "fixtures" / "kramerius" / "search.json").read_bytes()

    class Kramerius(FakeTransport):
        def send(self, req: Request) -> Response:
            return Response(status=200, url=req.url, body=body)

    found = run_archive_search(folder, "kramerius", "x", [], clock=FakeClock(START), transport=Kramerius())

    assert (found.complete, found.total, len(found.hits), len(found.notes)) == (False, 41, 2, 1)
    assert "Nalezeno: 2 z 41" in found.as_text().splitlines()[-1]


def test_no_hits_as_text(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    sample.result = SearchResult(hits=())
    assert cli(["--text", "archive", "search", "sample", "x"]).stdout.strip() == "Nic nenalezeno."


# --- volume ----------------------------------------------------------------------------------------------------------


def volume_in(project: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch, *entities: Entity) -> dict[str, Any]:
    make_project(project, *entities)
    monkeypatch.chdir(project)
    result = cli(["archive", "volume", "sample", "v1"])
    assert result.exit_code == 0, result.stdout
    return json.loads(result.stdout)


def repository(id: str, portal: str | None, name: str = "Archiv") -> Repository:
    return Repository(id=RepositoryId(id), kind=RepositoryKind.ARCHIVE, name=name, portal=portal, attribution=attr())


def written(draft: dict[str, Any]) -> tuple[Entity, ...]:
    """The entities `write` would make of the draft."""
    new: dict[EntityKind, EntityId] = {
        EntityKind.REPOSITORY: RepositoryId("ar-0100"),
        EntityKind.SOURCE: SourceId("zd-0100"),
    }
    ids, finding = resolve_keys(Finding.model_validate_json(json.dumps(draft)), lambda kind: new[kind])
    return build_entities(finding, ids, Agent("claude"), datetime(2026, 12, 20, tzinfo=UTC))


def test_volume_drafts_the_source_and_its_repository(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    other = (repository("ar-0001", None), repository("ar-0002", "https://www.portafontium.eu/"))
    data = volume_in(tmp_path / "p", cli, monkeypatch, *other)

    assert (data["id"], data["url"], data["existing"]) == ("v1", BOOK, None)
    assert [draft["key"] for draft in data["draft"]["drafts"]] == ["@repository", "@source"]
    new_repository, new_source = written(data["draft"])
    assert isinstance(new_repository, Repository) and isinstance(new_source, Source)
    assert (new_repository.name, new_repository.portal) == ("SOA Zámrsk (ARON)", ARON)
    assert new_repository.kind is RepositoryKind.ARCHIVE
    assert new_source.repository == "ar-0100"
    assert (new_source.kind, new_source.quality) == (SourceKind.PARISH_REGISTER, SourceQuality.ORIGINAL)
    assert (new_source.title, new_source.shelfmark, new_source.url) == ("Kniha 1", "sign. 12", BOOK)
    assert new_source.covers == Period(start=year(1801), end=year(1820))
    make_project(tmp_path / "accepted", new_repository, new_source)  # the write gate takes them too


@pytest.mark.parametrize("portal", [f"{ARON}/apu", "http://ARON.vychodoceskearchivy.cz"])
def test_volume_uses_the_repository_with_the_same_portal(
    cli: Cli,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    transport: FakeTransport,
    sample: SampleAdapter,
    portal: str,
) -> None:
    data = volume_in(tmp_path / "p", cli, monkeypatch, repository("ar-0007", portal, "soa  Zámrsk (ARON)"))

    [new_source] = written(data["draft"])
    assert isinstance(new_source, Source) and new_source.repository == "ar-0007"
    assert (data["notes"], data["possible"]["repositories"]) == ([], [])


@pytest.mark.parametrize(
    ("names", "chosen"),
    [
        (["SOA Vzorov", "SOkA Vzorov"], "ar-0002"),
        (["SOA Vzorov"], None),  # another archive on the same portal
        (["SOkA Vzorov", "SOKA Vzorov"], None),  # which one?
    ],
)
def test_one_portal_may_serve_several_archives(
    cli: Cli,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    transport: FakeTransport,
    sample: SampleAdapter,
    names: list[str],
    chosen: str | None,
) -> None:
    sample.described = {"archive": "SOkA Vzorov"}
    known = [repository(f"ar-{n:04d}", ARON, name) for n, name in enumerate(names, 1)]

    data = volume_in(tmp_path / "p", cli, monkeypatch, *known)

    *new_repository, new_source = written(data["draft"])
    assert isinstance(new_source, Source)
    if chosen is not None:
        assert (new_repository, new_source.repository) == ([], chosen)
        return
    assert new_source.repository == "ar-0100"
    [created] = new_repository
    assert isinstance(created, Repository) and (created.name, created.portal) == ("SOkA Vzorov", ARON)
    assert [match["id"] for match in data["possible"]["repositories"]] == [item.id for item in known]
    [note] = data["notes"]
    assert "SOkA Vzorov" in note and "@repository" in note
    text = cli(["--text", "archive", "volume", "sample", "v1"]).stdout
    assert note in text and "ar-0001" in text and "stejný portál" in text


@pytest.mark.parametrize("kind", [SourceKind.INDEX, SourceKind.PARISH_REGISTER_DUPLICATE])
def test_copies_are_derivative_sources(cli: Cli, folder: Path, sample: SampleAdapter, kind: SourceKind) -> None:
    sample.kind = kind

    draft = json.loads(cli(["archive", "volume", "sample", "v1"]).stdout)["draft"]

    new_source = written(draft)[1]
    assert isinstance(new_source, Source) and new_source.quality is SourceQuality.DERIVATIVE


def test_volume_already_in_the_project_is_not_drafted_again(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    sources = (evolve(source("zd-0001"), url=f"{BOOK}0"), evolve(source("zd-0002"), url=BOOK))
    data = volume_in(tmp_path / "p", cli, monkeypatch, *sources)

    assert (data["existing"], data["draft"]) == ("zd-0002", None)
    assert "v projektu už je: zd-0002" in cli(["--text", "archive", "volume", "sample", "v1"]).stdout


@pytest.mark.parametrize(
    ("url", "same"),
    [
        ("http://ARON.vychodoceskearchivy.cz/apu/v1/", True),
        (f"{BOOK}#scan=3", True),
        (BOOK.replace("//", "//www."), True),
        (f"{BOOK}?x=1", False),
        (f"{ARON}/apu/V1", False),
        ("https://[broken", False),
    ],
)
def test_the_same_address_may_be_written_differently(
    cli: Cli,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    transport: FakeTransport,
    sample: SampleAdapter,
    url: str,
    same: bool,
) -> None:
    data = volume_in(tmp_path / "p", cli, monkeypatch, evolve(source("zd-0001"), url=url))
    assert data["existing"] == ("zd-0001" if same else None)


def test_volume_is_known_by_the_links_of_its_records(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    """Older data: the source has no address, its records link to frames of the volume."""
    entry = evolve(record("ci-000001", "zd-0002"), url=f"{BOOK}/dao/x/file/y")
    other = evolve(record("ci-000002", "zd-0001"), url=f"{BOOK}0/dao/x/file/y")  # an address that only begins alike
    data = volume_in(tmp_path / "p", cli, monkeypatch, source("zd-0001"), source("zd-0002"), entry, other)

    assert (data["existing"], data["draft"]) == ("zd-0002", None)
    assert "odkaz" in data["notes"][0]


def test_volume_linked_from_two_sources_is_not_decided(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    links = [evolve(record(f"ci-00000{n}", f"zd-000{n}"), url=f"{BOOK}/file/{n}") for n in (1, 2)]
    data = volume_in(tmp_path / "p", cli, monkeypatch, source("zd-0001"), source("zd-0002"), *links)

    assert data["existing"] is None and data["draft"] is not None
    assert [(m["id"], m["reason"]) for m in data["possible"]["sources"]] == [
        ("zd-0001", "vedou sem odkazy jeho zápisů"),
        ("zd-0002", "vedou sem odkazy jeho zápisů"),
    ]


def test_draft_keeps_what_was_read(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    check = "Pozor: druh knihy (N, X) ověř – může to být i index nebo druhopis."
    read = {"years": "asi 1650–1720", "places": "Vzorov, Lhotice", "note": f"Obsah: Lhotice = fol. 1–20\n{check}"}
    sample.described = {"covers": None, **read}

    def note() -> str | None:
        new_source = written(json.loads(cli(["archive", "volume", "sample", "v1"]).stdout)["draft"])[1]
        assert isinstance(new_source, Source)
        return new_source.note

    assert note() == f"Roky podle portálu: asi 1650–1720\nObce podle portálu: Vzorov, Lhotice\n{read['note']}"
    sample.described = {"years": "1801-1820"}  # in `covers` already
    assert note() is None


def test_volume_shows_possible_matches_and_decides_nothing(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    """Older data: the source has no address and the same archive no portal."""
    sample.shelfmark = "R 8-5 (poř.č. 13143)"  # as ARON gives it, with a number people leave out
    old = repository("ar-0001", None)
    data = volume_in(
        tmp_path / "p",
        cli,
        monkeypatch,
        old,
        repository("ar-0002", "https://www.portafontium.eu/"),
        evolve(source("zd-0001"), shelfmark="r  8-5", title="Old book", repository=old.id),
        evolve(source("zd-0002"), shelfmark="R 8-55"),
        source("zd-0003"),
    )

    assert data["existing"] is None
    assert data["possible"] == {
        "sources": [{"id": "zd-0001", "name": "Old book", "reason": "stejná signatura", "repository": "ar-0001"}],
        "repositories": [{"id": "ar-0001", "name": "Archiv", "reason": "je bez portálu", "repository": None}],
    }
    assert [draft["key"] for draft in data["draft"]["drafts"]] == ["@repository", "@source"]

    out = cli(["--text", "archive", "volume", "sample", "v1"]).stdout
    assert "zd-0001" in out and "Old book" in out and "stejná signatura" in out
    assert "ar-0001" in out and "bez portálu" in out
    assert "zd-0002" not in out and "ar-0002" not in out


def test_known_repository_leaves_no_repositories_to_choose_from(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    data = volume_in(
        tmp_path / "p", cli, monkeypatch, repository("ar-0001", None), repository("ar-0007", ARON, ARON_NAME)
    )

    assert data["possible"]["repositories"] == []
    assert "archiv: ar-0007" in cli(["--text", "archive", "volume", "sample", "v1"]).stdout


def test_volume_without_a_shelfmark_matches_nothing(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    sample.shelfmark = None
    data = volume_in(tmp_path / "p", cli, monkeypatch, source("zd-0001"))
    assert data["possible"]["sources"] == []


def test_volume_as_text(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    out = cli(["--text", "archive", "volume", "sample", "v1"]).stdout
    assert "sign. 12" in out and BOOK in out and "období: 1801–1820" in out
    assert "pramen s touto adresou v projektu není" in out
    assert "archiv v projektu není" in out and "SOA Zámrsk (ARON)" in out  # the draft brings a new one


def test_help_warns_about_two_drafts_of_one_archive(cli: Cli) -> None:
    out = " ".join(cli(["archive", "volume", "--help"]).stdout.replace("│", " ").split())
    assert "@repository" in out


def test_volume_outside_a_project_has_no_draft(
    cli: Cli, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, sample: SampleAdapter
) -> None:
    monkeypatch.chdir(tmp_path)
    data = json.loads(cli(["archive", "volume", "sample", "v1"]).stdout)
    assert (data["title"], data["existing"], data["draft"]) == ("Kniha 1", None, None)


# --- image and link --------------------------------------------------------------------------------------------------


def test_image_default_is_half_resolution_in_the_project(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    data = json.loads(cli(["archive", "image", "sample", "v1", "3"]).stdout)

    assert data["path"] == (folder / "pracovni" / "archiv" / "sample-v1-3.jpg").as_posix()
    assert (data["width"], data["height"], data["file_width"], data["file_height"]) == (3000, 2000, 1500, 1000)
    reduced = "soubor je zmenšený na 1/2; na výřez do zdroje/ stáhni --level 0"
    assert data["notes"] == ["karton 12, obraz 34", reduced]
    with Image.open(data["path"]) as image:
        assert image.size == (1500, 1000)


def test_reduced_file_is_said_in_the_text_too(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    def text(*options: str) -> str:
        return cli(["--text", "archive", "image", "sample", "v1", "3", *options]).stdout

    assert "Soubor má 750 × 500 px" in text("--level", "2") and "zmenšený na 1/4;" in text("--level", "2")
    assert "Soubor má 3000 × 2000 px" in text("--level", "0") and "zmenšený" not in text("--level", "0")
    assert "--level 0 bez --overview" in text("--overview")


@pytest.mark.parametrize("out", ["zdroje/x.jpg", "Vyrezy/x.jpg", "pracovni/../zdroje/x.jpg", "x.png", "x"])
def test_image_never_overwrites_evidence(cli: Cli, folder: Path, sample: SampleAdapter, out: str) -> None:
    data = error(cli(["archive", "image", "sample", "v1", "3", "--out", out]))

    assert data["error"] == "usage" and "--out" in data["message"]
    assert sample.requests == []  # nothing is downloaded for it
    assert not (folder / "zdroje").exists()


def test_image_overview_fits_the_budget(cli: Cli, folder: Path, sample: SampleAdapter) -> None:
    data = json.loads(cli(["archive", "image", "sample", "v1", "3", "--overview"]).stdout)

    with Image.open(data["path"]) as image:
        assert image.width * image.height <= OVERVIEW_PIXELS


def test_image_options(cli: Cli, folder: Path, sample: SampleAdapter, tmp_path: Path) -> None:
    out = tmp_path / "x.jpg"
    args = ["--level", "0", "--box", "0.1,0.1,0.5,0.5", "--out", str(out)]

    result = cli(["--text", "archive", "image", "sample", "v1", "3", *args])

    assert result.stdout.splitlines()[0] == str(out)
    assert "Pozn.: karton 12, obraz 34" in result.stdout
    with Image.open(out) as image:
        assert image.size == (1200, 800)


@pytest.mark.parametrize(
    ("options", "said"),
    [
        (["--overview", "--box", "0,0,1,0.5"], "přehled"),
        (["--box", "10,20,30,40"], "zlomky"),
        (["--level", "-1"], "--level smí být nejméně 0"),
        (["--level", "11"], "--level smí být nejvýš 10"),
    ],
)
def test_bad_image_request_is_a_usage_error(
    cli: Cli, folder: Path, sample: SampleAdapter, options: list[str], said: str
) -> None:
    result = cli(["archive", "image", "sample", "secret-id", "3", *options])

    data = error(result)
    assert data["error"] == "usage" and said in data["message"]
    assert "secret-id" not in result.output  # a Matricula address holds a token
    assert sample.requests == []


def test_help_says_which_level_is_the_full_resolution(cli: Cli) -> None:
    plain = re.sub(r"\x1b\[[0-9;]*m", "", cli(["archive", "image", "--help"]).stdout)  # typer colours it on GitHub
    out = " ".join(plain.replace("│", " ").split())
    assert "0 = plné rozlišení" in out and "1 = poloviční (výchozí)" in out


def test_link_sends_nothing(cli: Cli, folder: Path, sample: SampleAdapter, transport: FakeTransport) -> None:
    assert json.loads(cli(["archive", "link", "sample", "v1", "3"]).stdout) == {"url": f"{BOOK}#3", "notes": []}
    assert cli(["--text", "archive", "link", "sample", "v1", "3"]).stdout.strip() == f"{BOOK}#3"
    assert transport.sent == []


def test_link_of_a_browser_portal_comes_from_the_rules(cli: Cli, folder: Path) -> None:
    result = cli(["archive", "link", "digi.ceskearchivy.cz", "123", "4"])
    assert json.loads(result.stdout) == {"url": "https://digi.ceskearchivy.cz/123/4", "notes": []}
    assert error(cli(["archive", "link", "mza.cz", "1", "4"]))["error"] == "browser_only"  # no permalink there


def test_link_without_a_frame_says_so(cli: Cli, folder: Path) -> None:
    data = json.loads(cli(["archive", "link", "archives.cz", "ABC", "7"]).stdout)

    assert data["url"] == "https://digi.archives.cz/da/permalink?xid=ABC"
    [note] = data["notes"]
    assert "na svazek" in note and "snímek 7" in note
    assert cli(["--text", "archive", "link", "archives.cz", "ABC", "7"]).stdout.splitlines() == [
        data["url"],
        f"Pozn.: {note}",
    ]


@pytest.mark.parametrize(("volume", "path"), [("123", "d/123"), ("d/123", "d/123"), ("a/123", "a/123")])
def test_link_of_ebadatelna_knows_both_series(cli: Cli, folder: Path, volume: str, path: str) -> None:
    data = json.loads(cli(["archive", "link", "ebadatelna.soapraha.cz", volume, "4"]).stdout)
    assert data == {"url": f"https://ebadatelna.soapraha.cz/{path}/4", "notes": []}


def test_link_of_opava_takes_both_shapes_of_the_id(cli: Cli, folder: Path) -> None:
    ids = ("0A1B2C3D4E5F60718293A4B5C6D7E8F9", "09aaaaaaaaaaaaaa:30bbbbbb:1201ccccccc:-7d2d")
    urls = [json.loads(cli(["archive", "link", "archives.cz", id, "7"]).stdout)["url"] for id in ids]
    base = "https://digi.archives.cz/da/permalink?xid="
    assert urls == [f"{base}{id.replace(':', '%3A')}" for id in ids]


@pytest.mark.parametrize(
    ("portal", "volume"),
    [
        *(("digi.ceskearchivy.cz", volume) for volume in ("", " ", ".", "a/../b", "a//b", "a:b", "/12", "12 3", "٣")),
        ("digi.ceskearchivy.cz", "https://digi.ceskearchivy.cz/12/4"),
        *(("soapraha.cz", volume) for volume in ("", "x/123", "d/", "d/12/3", "d123", "abc", "123\n")),
        *(("archives.cz", volume) for volume in ("", "https://digi.archives.cz/da/x", "a/b", "a b", "a&b=1", "-")),
    ],
)
def test_link_from_the_rules_needs_a_plain_volume(cli: Cli, folder: Path, portal: str, volume: str) -> None:
    assert error(cli(["archive", "link", portal, "--", volume, "4"]))["error"] == "usage"


@pytest.mark.parametrize(
    ("portal", "volume", "said"),
    [("soal", "a1/kniha-7/0001.jpg", "ne stránka archivu"), ("matricula", "wien/st-x/01-01", "neověřuje")],
)
def test_link_that_is_not_checked_says_so(cli: Cli, folder: Path, portal: str, volume: str, said: str) -> None:
    [note] = json.loads(cli(["archive", "link", portal, volume, "4"]).stdout)["notes"]
    assert said in note


@pytest.mark.parametrize("portal", ["digi.ceskearchivy.cz", "sample"])
def test_link_needs_a_frame_that_exists(cli: Cli, folder: Path, sample: SampleAdapter, portal: str) -> None:
    assert error(cli(["archive", "link", portal, "12", "--", "-1"]))["error"] == "usage"


def test_fetch_saves_the_frames_and_goes_on(cli: Cli, folder: Path, sample: SampleAdapter, online: None) -> None:
    command = ["archive", "fetch", "sample", "v1", "3-4", "--out", "vyzkum/kniha_sn{}.jpg"]
    first = json.loads(cli(command).output.splitlines()[-1])
    assert first["files"] == ["vyzkum/kniha_sn3.jpg", "vyzkum/kniha_sn4.jpg"]
    assert (folder / "vyzkum/kniha_sn3.jpg").is_file()
    again = json.loads(cli(command).stdout)
    assert (len(again["files"]), again["kept"], len(sample.requests)) == (2, 2, 2)


@pytest.mark.parametrize("out", ["vyzkum/kniha.jpg", "zdroje/sn{}.jpg", "vyzkum/sn{}.png"])
def test_fetch_checks_the_target_first(cli: Cli, folder: Path, sample: SampleAdapter, online: None, out: str) -> None:
    assert error(cli(["archive", "fetch", "sample", "v1", "3", "--out", out]))["error"] == "usage"
    assert sample.requests == []


# --- batch -----------------------------------------------------------------------------------------------------------

TOKEN = "SECRETtoken123"


def scan_address(name: str) -> str:
    return f"https://img.data.matricula-online.eu/image/{name}/?csrf={TOKEN}&ctrl=xyz"


@pytest.fixture
def scans(folder: Path, transport: FakeTransport, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A list of three scans, the second one is refused."""
    monkeypatch.setattr("rodokmen.commands.brake.SystemClock", lambda: FakeClock(START))
    file = io.BytesIO()
    Image.new("L", (2400, 1200), 128).save(file, "JPEG")
    for name, status, body in (("a", 200, file.getvalue()), ("b", 404, b"<html>"), ("c", 200, file.getvalue())):
        url = scan_address(name)
        transport.answers[url] = [Response(status=status, url=url, body=body)]
    path = folder / "kniha.txt"
    path.write_text(f"1 {scan_address('a')}\n2 {scan_address('b')}\n3 {scan_address('c')}\n")
    return path


def test_batch_saves_full_scans_and_reduced_copies(cli: Cli, folder: Path, scans: Path) -> None:
    scans.write_text(f"1 {scan_address('a')}\n3 {scan_address('c')}\n")

    result = cli(["archive", "batch", "matricula", str(scans), "--prefix", "out/kniha"])

    assert result.exit_code == 0, result.stdout
    data = json.loads(result.stdout)
    assert [frame["frame"] for frame in data["frames"]] == [1, 3]
    assert (data["failure"], data["resume"]) == (None, None)
    names = sorted(path.name for path in (folder / "out").iterdir())
    assert names == ["kniha_1.jpg", "kniha_1_s.jpg", "kniha_3.jpg", "kniha_3_s.jpg"]
    with Image.open(folder / "out" / "kniha_1.jpg") as image:
        assert image.size == (2400, 1200)


def test_expired_link_ends_the_batch_and_says_how_to_go_on(
    cli: Cli, folder: Path, scans: Path, transport: FakeTransport
) -> None:
    result = cli(["archive", "batch", "matricula", str(scans)])

    data = error(result)
    prefix = folder / "pracovni" / "archiv" / "matricula-kniha"  # named by the list: two books stay apart
    assert [frame["path"] for frame in data["frames"]] == [f"{prefix.as_posix()}_1.jpg"]
    assert (data["failure"]["frame"], data["failure"]["error"]) == (2, "link_expired")
    assert "vytáhni nové adresy z prohlížeče" in data["failure"]["message"]
    assert f"--prefix {shlex.quote(str(prefix))}" in data["resume"] and "nové adresy" in data["resume"]
    assert len(transport.sent) == 2
    assert TOKEN not in result.output

    out = cli(["--text", "archive", "batch", "matricula", str(scans)]).stdout
    assert out.startswith("Pozn.: Snímků, které už na disku byly: 1.")
    assert f"{prefix}_1.jpg" in out and "už tu byl" in out  # not downloaded again
    assert "prošlý odkaz" in out and f"--prefix {shlex.quote(str(prefix))}" in out
    assert TOKEN not in out


def test_stop_in_the_middle_of_a_batch_lists_what_was_finished(
    cli: Cli, folder: Path, scans: Path, transport: FakeTransport
) -> None:
    url = scan_address("b")
    transport.answers[url] = [Response(status=429, url=url)]

    result = cli(["archive", "batch", "matricula", str(scans), "--prefix", "kniha"])

    data = error(result, 3)
    assert [frame["frame"] for frame in data["frames"]] == [1]
    assert data["failure"]["error"] == "stopped" and "matricula-online.eu" in data["failure"]["message"]
    assert "--prefix kniha" in data["resume"] and "nové adresy" in data["resume"]
    assert len(transport.sent) == 2
    assert TOKEN not in result.output


def test_batch_under_a_stop_already_in_force(cli: Cli, scans: Path, transport: FakeTransport) -> None:
    assert cli(["brake", "stop", "img.data.matricula-online.eu", "HTTP", "403"]).exit_code == 3
    new_process()

    data = error(cli(["archive", "batch", "matricula", str(scans)]), 3)

    assert (data["frames"], data["failure"]["error"]) == ([], "stopped")
    assert transport.sent == []


@pytest.mark.parametrize("prefix", ["zdroje/kniha", "vyrezy/sub/kniha", "pracovni/../zdroje/kniha"])
def test_batch_never_overwrites_evidence(
    cli: Cli, folder: Path, scans: Path, transport: FakeTransport, prefix: str
) -> None:
    data = error(cli(["archive", "batch", "matricula", str(scans), "--prefix", prefix]))

    assert data["error"] == "usage" and "--prefix" in data["message"]
    assert transport.sent == [] and not (folder / "zdroje").exists()


def test_unwritable_target_of_a_batch(cli: Cli, folder: Path, scans: Path) -> None:
    (folder / "file").write_text("x")

    result = cli(["archive", "batch", "matricula", str(scans), "--prefix", "file/kniha"])

    data = error(result)
    assert (data["frames"], data["failure"]["frame"]) == ([], 1)
    assert "oprav příčinu a spusť znovu" in data["resume"].lower() and "nové adresy" not in data["resume"]
    assert TOKEN not in result.output


def test_network_error_in_a_batch(cli: Cli, scans: Path, transport: FakeTransport) -> None:
    transport.answers[scan_address("b")] = TimeoutError("timed out")

    result = cli(["archive", "batch", "matricula", str(scans)])

    data = error(result)
    assert [frame["frame"] for frame in data["frames"]] == [1]
    assert (data["failure"]["frame"], data["failure"]["error"]) == (2, "network")
    assert "oprav příčinu a spusť znovu" in data["resume"].lower() and "nové adresy" not in data["resume"]
    assert TOKEN not in result.output


def test_help_of_the_batch_says_where_the_error_is(cli: Cli) -> None:
    out = " ".join(cli(["archive", "batch", "--help"]).stdout.replace("│", " ").split())
    assert "failure" in out


def test_batch_of_another_portal_or_without_a_place(
    cli: Cli, scans: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, transport: FakeTransport
) -> None:
    assert error(cli(["archive", "batch", "aron", str(scans)]))["error"] == "not_supported"
    monkeypatch.chdir(tmp_path)
    data = error(cli(["archive", "batch", "matricula", str(scans)]))
    assert data["error"] == "usage" and "--prefix" in data["hint"]
    assert transport.sent == []


# --- portals ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("command", [["search", "{}", "Lhota"], ["volume", "{}", "1"], ["image", "{}", "1", "2"]])
@pytest.mark.parametrize(
    ("portal", "said"),
    [
        ("mza.cz", "MZA od 2. 11. 2026 nepovoluje"),
        ("https://www.mza.cz/actapublica/x", "MZA od 2. 11. 2026 nepovoluje"),
        ("actapublica.eu", "není web MZA"),
        ("familysearch.org", "FamilySearch"),  # no message in the rules
        ("ebadatelna", "SOA Praha"),  # as the list of sources calls it
        ("digiarchiv.plzen.eu", "Archiv města Plzně"),
        ("digibadatelna.plzen.eu", "Archiv města Plzně"),
    ],
)
def test_browser_portal_is_refused_without_a_request(
    cli: Cli, folder: Path, transport: FakeTransport, command: list[str], portal: str, said: str
) -> None:
    data = error(cli(["archive", *(part.format(portal) for part in command)]))

    assert data["error"] == "browser_only"
    assert said in data["message"] and "reference/archivy/" in data["hint"]
    assert transport.sent == []


def test_adapter_of_a_browser_portal_is_not_asked(
    cli: Cli, folder: Path, sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SampleAdapter, "site", "digi.archives.cz")

    assert error(cli(["archive", "image", "sample", "v1", "3"]))["error"] == "browser_only"
    assert sample.requests == []


def test_portal_may_be_named_by_its_site(cli: Cli, folder: Path) -> None:
    data = error(cli(["archive", "volume", "https://digi.nacr.cz/prihlasky2/", "1"]))
    assert data["error"] == "not_supported" and "prihlasky" in data["message"]


@pytest.mark.parametrize("portal", ["aaron", "example.org", "", "http://[", "localhost"])
def test_unknown_portal_lists_the_known_ones(cli: Cli, folder: Path, portal: str) -> None:
    data = error(cli(["archive", "search", portal, "x"]))
    assert data["error"] == "unknown_portal"
    assert "aron" in data["hint"] and "rodokmen archive list" in data["hint"]


def test_script_portal_without_an_adapter(cli: Cli, folder: Path) -> None:
    data = error(cli(["archive", "search", "ndk.cz", "x"]))
    assert data["error"] == "no_adapter" and "reference/archivy/" in data["hint"]


def test_geocoder_is_no_portal_and_names_its_command(cli: Cli, folder: Path) -> None:
    data = error(cli(["archive", "search", "nominatim.openstreetmap.org", "Lhota"]))
    assert data["error"] == "no_adapter" and "rodokmen place geocode" in data["hint"]


# --- snippet ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", snippet_names())
def test_snippet_as_text_is_the_code_itself(cli: Cli, name: str) -> None:
    assert cli(["--text", "archive", "snippet", name]).stdout.rstrip("\n") == snippet(name).rstrip("\n")
    assert json.loads(cli(["archive", "snippet", name]).stdout) == {"name": name, "code": snippet(name)}


@pytest.mark.parametrize(
    ("name", "called"), [("soal-addresses", True), ("ebadatelna-save", True), ("zaopava-views", False)]
)
def test_snippet_for_chrome(cli: Cli, name: str, called: bool) -> None:
    """Claude in Chrome evaluates the text itself: a bare function would come back as {}."""
    code = cli(["--text", "archive", "snippet", name, "--chrome"]).stdout.strip()
    assert code == (f"await ({snippet(name).strip()})()" if called else snippet(name).strip())


def test_unknown_snippet_lists_the_known_ones(cli: Cli) -> None:
    data = error(cli(["archive", "snippet", "x"]))
    assert data["error"] == "unknown_snippet" and snippet_names()[0] in data["hint"]


# --- the real client, brake and ARON adapter over a fake transport --------------------------------------------------


class TimedTransport(FakeTransport):
    def __init__(self, clock: FakeClock, *answers: Response) -> None:
        super().__init__({LISTVIEW: answers})
        self._clock = clock
        self.times: list[float] = []

    def send(self, req: Request) -> Response:
        self.times.append(self._clock.now())
        return super().send(req)


def page(count: int) -> Response:
    items = [{"id": "00000000-0000-4000-8000-000000000001", "name": "Kniha", "description": "matrika N, Borkovec"}]
    return Response(status=200, url=LISTVIEW, body=json.dumps({"count": count, "items": items}).encode())


REFUSED = Response(status=429, url=LISTVIEW)


def new_process() -> None:
    """What the next command does not know; the state on the disk stays."""
    brake.reset_process_state()


def aron(root: Path, clock: FakeClock, transport: FakeTransport) -> Callable[[], Output]:
    return lambda: run_archive_search(root, "aron", "Borkovec", [], clock=clock, transport=transport)


def test_two_aron_commands_keep_the_pace_of_the_rules(folder: Path) -> None:
    clock = FakeClock(START)
    transport = TimedTransport(clock, page(1))

    first = run_command(aron(folder, clock, transport), text=False)
    new_process()
    second = run_command(aron(folder, clock, transport), text=False)

    assert (first, second) == (0, 0)
    assert abs(transport.times[1] - transport.times[0] - 2) < 0.01
    logged = [line for file in (folder / "log").rglob("*.jsonl") for line in file.read_text().splitlines()]
    assert len(logged) == 2


def test_refusal_stops_the_next_command_too(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clock = FakeClock(START)
    transport = TimedTransport(clock, REFUSED)

    for _ in range(2):
        assert run_command(aron(folder, clock, transport), text=False) == 3
        data = json.loads(capsys.readouterr().out)
        assert data["error"] == "stopped" and "aron.vychodoceskearchivy.cz" in data["message"]
        new_process()

    assert len(transport.sent) == 1


def test_refusal_in_the_middle_of_a_search_is_not_a_partial_result(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = FakeClock(START)
    transport = TimedTransport(clock, page(2), REFUSED)

    assert run_command(aron(folder, clock, transport), text=False) == 3
    assert json.loads(capsys.readouterr().out)["error"] == "stopped"
    assert len(transport.sent) == 2


def test_draft_of_a_real_aron_volume_can_be_written(folder: Path, tmp_path: Path) -> None:
    volume = "00000000-0000-4000-8000-000000000002"
    url = f"{ARON}/api/aron/apu/{volume}"
    recorded = Path(__file__).parent / "archives" / "fixtures" / "aron" / "volume.json"
    transport = FakeTransport({url: Response(status=200, url=url, body=recorded.read_bytes())})

    run_archive_volume(folder, "aron", volume, clock=FakeClock(START), transport=transport)
    info = run_archive_volume(folder, "aron", volume, clock=FakeClock(START), transport=transport)

    assert len(transport.sent) == 1  # the description is downloaded once
    assert info.draft is not None and info.covers is not None
    entities = written(json.loads(info.draft.model_dump_json()))
    assert isinstance(entities[1], Source) and entities[1].covers == info.covers
    make_project(tmp_path / "accepted", *entities)


def test_stop_covers_volumes_and_images_of_the_site(folder: Path) -> None:
    clock = FakeClock(START)
    transport = TimedTransport(clock, REFUSED)
    volume = "00000000-0000-4000-8000-000000000001"
    run_command(aron(folder, clock, transport), text=False)

    commands: list[Callable[[], Output]] = [
        lambda: run_archive_volume(folder, "aron", volume, clock=clock, transport=transport),
        lambda: run_archive_image(folder, "aron", volume, 1, clock=clock, transport=transport),
    ]
    assert [run_command(command, text=False) for command in commands] == [3, 3]
    assert len(transport.sent) == 1


def test_hardly_reduced_file_is_not_said_to_be_one_to_one(
    cli: Cli, folder: Path, sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = sample.image

    def barely(ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        return evolve(real(ctx, req), reduction=1.02)

    monkeypatch.setattr(sample, "image", barely)
    note = json.loads(cli(["archive", "image", "sample", "v1", "3"]).stdout)["notes"][-1]
    assert note == "soubor je nepatrně zmenšený; na výřez do zdroje/ stáhni --level 0"


# --- a book instead of files: image book-map and columns --------------------------------------------------------------


def asked(sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch, fail_at: int | None = None) -> list[ImageRequest]:
    """The requests the adapter gets; from the frame `fail_at` on it fails."""
    real = sample.image
    requests: list[ImageRequest] = []

    def recorded(ctx: ArchiveContext, req: ImageRequest) -> ImageResult:
        requests.append(req)
        if fail_at is not None and req.frame >= fail_at:
            raise RodokmenError("no_image", "portál nevrátil obrázek.")
        return real(ctx, req)

    monkeypatch.setattr(sample, "image", recorded)
    return requests


def test_book_map_of_a_book(cli: Cli, folder: Path, sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch) -> None:
    requests = asked(sample, monkeypatch)

    result = cli(["image", "book-map", "sample", "v1", "5", "30", "--out", "pracovni/mapa.jpg"])

    assert result.exit_code == 0, result.stdout
    assert [(r.volume, r.frame, r.level, r.box) for r in requests] == [
        ("v1", frame, 2, Box(x0=0, y0=0, x1=1, y1=0.15)) for frame in (5, 15, 25)
    ]
    [sheet] = json.loads(result.stdout)["sheets"]
    assert [(f["label"], f["source"]) for f in sheet["frames"]] == [(f"sn. {n}", None) for n in (5, 15, 25)]
    assert (folder / "pracovni" / "mapa.jpg").is_file()


def test_book_map_keeps_what_came_before_a_failure(
    cli: Cli, folder: Path, sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = asked(sample, monkeypatch, fail_at=3)

    result = cli(["image", "book-map", "sample", "v1", "1", "9", "1", "--out", "m.jpg"])

    assert result.exit_code == 0, result.stdout
    data = json.loads(result.stdout)
    assert [f["label"] for f in data["sheets"][0]["frames"]] == ["sn. 1", "sn. 2"]
    assert "Snímek 3 se nepodařilo stáhnout" in data["note"] and len(requests) == 3


@pytest.mark.parametrize(
    "args",
    [
        ["book-map", "sample", "v1", "1", "61", "1", "--out", "m.jpg"],
        ["book-map", "sample", "v1", "9", "1", "--out", "m.jpg"],
        ["book-map", "sample", "v1", "1", "--out", "m.jpg"],
        ["columns", "sample", "v1", "1", "5", "--columns", "3"],
        ["columns", "sample", "v1", "1", "1", "--columns", "0.5,0.3"],
        ["columns", "sample", "v1", "1", "1", "--columns", "1.5"],
        ["columns", "sample", "v1", "1", "1", "--columns", "13"],
    ],
    ids=["too-many", "backwards", "no-end", "too-many-columns", "borders-backwards", "border-outside", "count"],
)
def test_wrong_book_range_asks_nothing(
    cli: Cli, folder: Path, sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    requests = asked(sample, monkeypatch)
    assert error(cli(["image", *args]))["error"] == "usage"
    assert requests == []


def test_sixty_frames_are_the_most(
    cli: Cli, folder: Path, sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = asked(sample, monkeypatch, fail_at=2)
    assert cli(["image", "book-map", "sample", "v1", "1", "60", "1", "--out", "m.jpg"]).exit_code == 0
    assert len(requests) == 2


def test_columns_of_a_book(cli: Cli, folder: Path, sample: SampleAdapter, monkeypatch: pytest.MonkeyPatch) -> None:
    requests = asked(sample, monkeypatch)

    result = cli(["image", "columns", "sample", "v1", "7", "8", "--columns", "0.3,0.8", "--box", "0.5,0,1,0.5"])

    assert result.exit_code == 0, result.stdout
    assert [(r.frame, r.level) for r in requests] == [(7, 0), (8, 0)]
    files = json.loads(result.stdout)["files"]
    assert [Path(f["path"]).name.split("~")[0] for f in files] == ["sample-v1-7"] * 3 + ["sample-v1-8"] * 3
    # the box is 1500 px wide and starts in the middle of a scan of 3000 px
    assert [(f["region"]["x"], f["region"]["width"]) for f in files[:3]] == [(1500, 490), (1910, 830), (2660, 340)]
    assert all(Path(f["path"]).parent == folder / "pracovni" / "sloupce" for f in files)
