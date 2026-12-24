"""The confidential part: what is in it, that the editions never get it, and that its check finds what must not be
there."""

import re
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import AttributeValue, EventValue, Person
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import FactKind, Restriction
from rodokmen.model.family import Note
from rodokmen.model.ids import NoteId, PersonId, RecordId
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Record
from rodokmen.project import Project
from rodokmen.rules.living_names import NameWatch
from rodokmen.site.build import Builds, build_both
from rodokmen.site.bundle import bundle
from rodokmen.site.confidential import ConfidentialPart
from rodokmen.site.gate import check_release
from rodokmen.site.gate_people import people_of
from rodokmen.site.leaks import withheld_names
from rodokmen.site.media import prepare_media
from rodokmen.site.model import Edition
from rodokmen.site.release import ReleaseDir, confidential_folder, media_folder
from tests.factories import fact
from tests.project import open_store
from tests.site.project import TODAY, sampled, site_project
from tests.site.sample import sample_config
from tests.site.tiny_release import RELEASE, put, tiny_release

PROOF = (EvidenceRef(record=RecordId("ci-000004")),)
LIVING, DEAD = "os-0020", "os-0004"
SECRET, NOWHERE = Restriction.CONFIDENTIAL, Restriction.PRIVACY
WANTED = evolve(sample_config(), site=evolve(sample_config().site, confidential=True))  # type: ignore[type-var]


def event(id: str, person: str, day: str, kind: FactKind = FactKind.BIRTH, **changes: object) -> Entity:
    return evolve(fact(kind, id, person, value=EventValue(date=parse_cs(day)), evidence=PROOF), **changes)


def job(id: str, person: str, text: str, **changes: object) -> Entity:
    return evolve(fact(FactKind.OCCUPATION, id, person, value=AttributeValue(text=text), evidence=PROOF), **changes)


def note(id: str, text: str, *about: str, **changes: object) -> Note:
    return evolve(sampled(Note, NoteId("po-0001"), text=text, about=about), id=NoteId(id), **changes)


PICTURE = sampled(MediaFile, "so-000005", publish=True, restriction=SECRET, caption="Zahrada za plotem")
CHANGED: tuple[Entity, ...] = (
    event("tv-000901", LIVING, "6. 10. 1985"),
    job("tv-000902", LIVING, "včelařka <b>"),
    job("tv-000903", LIVING, "nikomu neříkat", restriction=NOWHERE),
    job("tv-000904", DEAD, "tajný pašerák", restriction=SECRET),
    note("po-0901", f"Ráda zpívá, viz [sbor](https://sbor.example.org/) a {{{DEAD}}}.", LIVING),
    note("po-0902", "Byl dlouho zavřený ve vězení v Lhotce.", DEAD, restriction=SECRET),
    note("po-0903", "O tom se u nás doma nikdy nemluví.", DEAD, restriction=NOWHERE),
    PICTURE,
    evolve(sampled(Person, LIVING), media=("so-000005",)),
)

COPY = sampled(MediaFile, "so-000004", restriction=SECRET, caption="Novinový článek o mlýnu")
COPIED: tuple[Entity, ...] = (
    COPY,
    sampled(Record, "ci-000008", media=("so-000004",)),
)  # the story of the mill cites it


def built(folder: Path, *changed: Entity) -> tuple[Project, Builds]:
    project = site_project(folder / "p", *changed, config=WANTED)
    return project, build_both(project, RELEASE, date(2026, 12, 22))


def part_of(builds: Builds) -> ConfidentialPart:
    assert builds.confidential is not None
    return builds.confidential


@pytest.fixture(scope="module")
def whole(tmp_path_factory: pytest.TempPathFactory) -> tuple[Project, Builds]:
    return built(tmp_path_factory.mktemp("confidential"), *CHANGED)


def page(builds: Builds, person: str) -> str:
    return part_of(builds).pages[f"osoba/{person}/index.html"]


def test_project_has_to_want_it(tmp_path: Path) -> None:
    assert build_both(site_project(tmp_path / "p"), RELEASE, TODAY).confidential is None


def test_everybody_living_has_a_page_and_of_the_dead_who_has_a_secret(whole: tuple[Project, Builds]) -> None:
    project, builds = whole
    people = {name.split("/")[1] for name in part_of(builds).pages if name != "index.html"}
    # os-0008 is in the record that proves the secret of os-0004, so the full edition lost its picture
    assert people == {*people_of(project, TODAY).private, DEAD, "os-0008"}
    listed = part_of(builds).pages["index.html"]
    assert all(f'href="/duverne/osoba/{id}/"' in listed for id in people)


def test_who_has_nothing_yet_is_listed_last(tmp_path: Path) -> None:
    nobody = evolve(sampled(Person, LIVING), id=PersonId("os-0901"))
    listed = part_of(built(tmp_path, *CHANGED, nobody)[1]).pages["index.html"]
    known, _, empty = listed.partition("zatím nic není")
    assert f"/{LIVING}/" in known and f"/{DEAD}/" in known
    assert "/os-0901/" in empty and "/os-0901/" not in known


def test_picture_shown_once_is_known_under_its_old_name(tmp_path: Path) -> None:
    """The name is not the hash of the file when the picture is turned or cut; it has to be found all the same."""
    shown = sampled(MediaFile, "so-000001", publish=True)
    before = site_project(tmp_path / "before", shown)
    prepare_media(before, [shown], tmp_path / "out")
    names = {p.name for p in (tmp_path / "out").iterdir()}
    after = site_project(tmp_path / "after", evolve(shown, restriction=SECRET))
    assert names and names <= withheld_names(after)
    assert not names & withheld_names(before)


def test_page_of_the_living_says_what_the_card_does_not(whole: tuple[Project, Builds]) -> None:
    said = page(whole[1], LIVING)
    assert "6. 10. 1985" in said and "Ráda zpívá" in said and "Zahrada za plotem" in said
    assert "včelařka &lt;b&gt;" in said
    assert f'<a href="/osoba/{DEAD}/">' in said


def test_wedding_of_the_living_is_there(whole: tuple[Project, Builds]) -> None:
    assert "14. 6. 2008" in page(whole[1], "os-0001") and "14. 6. 2008" in page(whole[1], "os-0023")


def test_page_of_the_dead_has_only_what_is_confidential(whole: tuple[Project, Builds]) -> None:
    said = page(whole[1], DEAD)
    assert "tajný pašerák" in said and "Byl dlouho zavřený ve vězení" in said
    assert "truhlář" not in said and "20. 5. 1920" not in said


def test_privacy_is_nowhere_and_no_link_leads_out(whole: tuple[Project, Builds]) -> None:
    said = "".join(part_of(whole[1]).pages.values())
    assert "nikomu neříkat" not in said and "nikdy nemluví" not in said
    assert 'href="http' not in said and "sbor (https://sbor.example.org/)" in said
    assert "<script" not in said and "style=" not in said and "zatím nevíme" not in said


def test_files_are_apart_from_the_shared_pictures(whole: tuple[Project, Builds]) -> None:
    project, builds = whole
    files = part_of(builds).files
    assert files and {p.name for p in confidential_folder(project.root).iterdir()} == files
    assert files.isdisjoint(p.name for p in media_folder(project.root).iterdir())
    assert all(f"/duverne/soubory/{name}" in page(builds, LIVING) for name in files)


def test_editions_are_the_same_as_without_it(whole: tuple[Project, Builds], tmp_path: Path) -> None:
    alone = build_both(site_project(tmp_path / "p", *CHANGED), RELEASE, date(2026, 12, 22))
    for edition in Edition:
        assert whole[1].editions[edition].data == alone.editions[edition].data
        assert whole[1].editions[edition].personal == alone.editions[edition].personal
        assert whole[1].editions[edition].media == alone.editions[edition].media


@pytest.mark.parametrize("restriction", [None, NOWHERE])
def test_other_files_are_not_in_it(restriction: Restriction | None, tmp_path: Path) -> None:
    _, builds = built(tmp_path, *CHANGED, evolve(PICTURE, restriction=restriction))
    assert part_of(builds).files == frozenset()


def test_unpublished_file_waits(tmp_path: Path) -> None:
    _, builds = built(tmp_path, *CHANGED, evolve(PICTURE, publish=False))
    assert part_of(builds).files == frozenset() and "Zahrada" not in page(builds, LIVING)


def test_file_of_nobody_is_said(tmp_path: Path) -> None:
    _, builds = built(tmp_path, PICTURE)
    assert ("confidential_unused", "so-000005") in {(p.rule, p.entity) for p in builds.review}


def test_birth_kept_from_everybody_is_not_told_by_the_baptism(tmp_path: Path) -> None:
    hidden = event("tv-000901", LIVING, "6. 10. 1985", restriction=NOWHERE)
    baptism = event("tv-000905", LIVING, "9. 10. 1985", FactKind.BAPTISM)
    said = page(built(tmp_path, hidden, baptism)[1], LIVING)
    assert "1985" not in said


# ---------------------------------------------------------------- copies of articles


def copy_names(builds: Builds) -> set[str]:
    return {name for name in part_of(builds).files if name.endswith(".pdf")}


def test_copy_of_an_article_is_listed_with_its_story(tmp_path: Path) -> None:
    _, builds = built(tmp_path, *COPIED)
    listed = part_of(builds).pages["index.html"]
    [name] = copy_names(builds)
    copies = listed.partition("Kopie článků")[2].partition("Žijící")[0]
    assert '<a href="/pribehy/#za-0001">Mlýn u potoka</a>' in copies
    assert f'<a href="/duverne/soubory/{name}">Novinový článek o mlýnu</a>' in copies
    assert "confidential_unused" not in {p.rule for p in builds.review}


def test_editions_have_no_copy_only_the_full_one_knows_of_it(tmp_path: Path) -> None:
    project, builds = built(tmp_path, *COPIED)
    [name] = copy_names(builds)
    assert not (media_folder(project.root) / name).exists()
    for edition, made in builds.editions.items():
        assert made.data is not None
        said = made.data.model_dump_json()
        assert name not in made.media and name not in said and "Novinový článek" not in said and "so-000004" not in said
        assert [a.id for a in made.data.articles if a.copies] == (["za-0001"] if edition is Edition.VSE else [])


@pytest.mark.parametrize("change", [{"restriction": NOWHERE}, {"restriction": None}, {"publish": False}])
def test_only_a_confidential_published_file_is_a_copy(change: dict[str, object], tmp_path: Path) -> None:
    _, builds = built(tmp_path, evolve(COPY, **change), COPIED[1])
    assert "Kopie článků" not in part_of(builds).pages["index.html"]
    full = builds.editions[Edition.VSE].data
    assert full is not None and not any(a.copies for a in full.articles)


# ---------------------------------------------------------------- the check


@pytest.fixture
def made(whole: tuple[Project, Builds], tmp_path: Path) -> ReleaseDir:
    """A small release with the confidential part as it is composed."""
    project, builds = whole
    release = tiny_release(tmp_path)
    for name, text in part_of(builds).pages.items():
        put(release.confidential / name, text)
    for name in part_of(builds).files:
        put(release.confidential / "soubory" / name, (confidential_folder(project.root) / name).read_bytes())
    return release


def found(project: Project, release: ReleaseDir) -> set[tuple[str, str]]:
    with open_store(project) as store:
        watch = NameWatch.of(store, project.config)
    problems = check_release(release, project, watch).problems
    return {(p.rule, p.entity) for p in problems if "duverne" in f"{p.entity} {p.field} {p.message}"}


def broken_links(problems: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """The tiny release does not have the pages of all the relatives."""
    return {p for p in problems if p[0] == "confidential_link"}


def test_composed_part_passes(whole: tuple[Project, Builds], made: ReleaseDir) -> None:
    problems = found(whole[0], made)
    assert problems == broken_links(problems)


PAGE = f"osoba/{LIVING}/index.html"


def _add(text: str) -> Callable[[ReleaseDir], None]:
    return lambda r: put(r.confidential / PAGE, (r.confidential / PAGE).read_text(encoding="utf-8") + text)


def _file(name: str, data: bytes = b"x") -> Callable[[ReleaseDir], None]:
    return lambda r: put(r.confidential / name, data)


SPOILT: dict[str, tuple[Callable[[ReleaseDir], None], str]] = {
    "privacy_fact": (_add("<p>nikomu neříkat</p>"), "secret_leaked"),
    "privacy_note": (_add("<p>O tom se u nás doma nikdy nemluví.</p>"), "secret_leaked"),
    "script": (_add("<script>1</script>"), "confidential_page"),
    "handler": (_add('<p onclick="x()">a</p>'), "confidential_page"),
    "style": (_add('<p style="x">a</p>'), "confidential_page"),
    "link_out": (_add('<a href="https://example.org/">a</a>'), "confidential_link"),
    "link_out_without_scheme": (_add('<a href="//example.org/">a</a>'), "confidential_link"),
    "link_up": (_add('<a href="/duverne/../osobni/">a</a>'), "confidential_link"),
    "shared_picture": (_add(f'<img src="/media/{"a" * 64}.webp">'), "confidential_link"),
    "missing_file": (_add(f'<img src="/duverne/soubory/{"b" * 64}.webp">'), "missing_media"),
    "file_nobody_shows": (_file(f"soubory/{'c' * 64}.pdf", b"%PDF-1"), "missing_media"),
    "strange_file": (_file("data.json"), "unknown_file"),
    "not_a_picture": (_file(f"soubory/{'c' * 64}.webp"), "unreadable"),
    "page_of_the_living_missing": (lambda r: (r.confidential / PAGE).unlink(), "layout"),
}


@pytest.mark.parametrize("name", SPOILT)
def test_check_finds(name: str, whole: tuple[Project, Builds], made: ReleaseDir) -> None:
    before = found(whole[0], made)
    spoil, rule = SPOILT[name]
    spoil(made)
    new = found(whole[0], made) - before
    assert rule in {r for r, _ in new} or (rule, f"duverne/{PAGE}") in found(whole[0], made)


def test_folder_nobody_asked_for_stops_the_release(tmp_path: Path) -> None:
    release = tiny_release(tmp_path)
    put(release.confidential / "index.html", "")
    assert ("layout", "duverne") in found(site_project(tmp_path / "p"), release)


def test_missing_folder_stops_the_release(tmp_path: Path) -> None:
    assert ("layout", "duverne") in found(site_project(tmp_path / "p", config=WANTED), tiny_release(tmp_path))


SLIPPED = {
    "page": ("vse/x.html", "<p>tajný pašerák</p><p>Byl dlouho zavřený ve vězení v Lhotce.</p>"),
    "overview": ("prehled/x.html", "<p>Byl dlouho zavřený ve vězení v Lhotce.</p>"),
    "personal": ("osobni/vse/vychozi.json", '{"x": "Byl dlouho zavřený ve vězení v Lhotce."}'),
    "caption": ("vse/x.html", '<img alt="Zahrada za plotem">'),
}


@pytest.mark.parametrize("name", SLIPPED)
def test_what_is_confidential_still_stops_the_editions(
    name: str, whole: tuple[Project, Builds], tmp_path: Path
) -> None:
    release = tiny_release(tmp_path)
    file, text = SLIPPED[name]
    put(release.path / file, text)
    with open_store(whole[0]) as store:
        watch = NameWatch.of(store, whole[0].config)
    assert "secret_leaked" in {p.rule for p in check_release(release, whole[0], watch).problems}


# ---------------------------------------------------------------- the release


@pytest.mark.web
def test_release_has_the_folder_only_in_the_last_one(tmp_path: Path) -> None:
    """From the database to the finished release, checked, twice; then a file is withheld from everybody."""
    from tests.site.web_tools import installed

    project, builds = built(tmp_path, *CHANGED, *COPIED)
    installed(project.root)
    first = bundle(project, builds).release
    assert {p.name for p in (first.confidential / "soubory").iterdir()} == part_of(builds).files
    assert "data-confidential hidden" in (first.path / "vse" / PAGE).read_text(encoding="utf-8")
    [copy] = copy_names(builds)
    outside = [p for p in first.path.rglob("*") if p.is_file() and not p.is_relative_to(first.confidential)]
    assert outside and copy not in {p.name for p in outside} | {p.name for p in first.media.iterdir()}
    assert not [p for p in outside if copy.encode() in (data := p.read_bytes()) or COPY.sha256.encode() in data]
    stories = {e: (first.path / e / "pribehy/index.html").read_text(encoding="utf-8") for e in ("vse", "prehled")}
    assert re.search(r'<a[^>]*href="/duverne/"[^>]*data-confidential[^>]*hidden[^>]*>Kopie článků</a>', stories["vse"])
    assert "/duverne/" not in stories["prehled"]
    second = bundle(project, build_both(project, "20261223T181800Z", date(2026, 12, 23))).release
    assert second.confidential.is_dir() and not first.confidential.exists() and first.path.is_dir()
