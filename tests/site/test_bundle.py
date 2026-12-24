"""A release made of the sample data by the real build."""

import json
import os
import shutil
from collections.abc import Generator
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.model.common import MediaFile
from rodokmen.rules.living_names import NameWatch
from rodokmen.site import astro
from rodokmen.site.bundle import Check, Content, EditionContent, Unfit, make_release
from rodokmen.site.gate import check_release
from rodokmen.site.media import prepare_media
from rodokmen.site.model import Edition, SiteProblem
from rodokmen.site.release import WEB_FOLDER, ReleaseDir, current, edition_paths, media_folder
from tests.project import make_project, open_store
from tests.site.sample import sample_config, sample_entities, sample_files, sample_site
from tests.site.web_tools import ACCOUNTS, installed

RELEASE = sample_site(Edition.VSE).release


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[Path, Content, Check]]:
    """A project with the packages installed, what to build in it, and the check."""
    root = tmp_path_factory.mktemp("bundle")
    entities = sample_entities()
    project = make_project(root, *entities, config=sample_config())
    for name, data in sample_files().items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    installed(root)
    prepare_media(project, [e for e in entities if isinstance(e, MediaFile)], media_folder(root))
    with open_store(project) as store:
        watch = NameWatch.of(store, project.config)
    editions: dict[Edition, EditionContent] = {}
    for edition in Edition:
        personal = json.dumps({"format": 1, "release": RELEASE, "relations": {}, "ancestors": [], "questions": []})
        names = ("vychozi", *(p.id for p in ACCOUNTS))
        editions[edition] = EditionContent(sample_site(edition).model_dump_json(), dict.fromkeys(names, personal))
    accounts = json.dumps([{"id": p.id, "name": p.name, "relation": None} for p in ACCOUNTS])
    media = frozenset(p.name for p in media_folder(root).iterdir())
    yield root, Content(editions, accounts, media), lambda r: check_release(r, project, watch).problems
    shutil.rmtree(root)


def pages(release: ReleaseDir) -> dict[str, bytes]:
    return {
        f"{edition.value}{path}": (release.edition(edition) / path[1:]).read_bytes()
        for edition in Edition
        for path in edition_paths(release.edition(edition))
        if path.endswith(".html")
    }


@pytest.mark.web
def test_build_is_repeatable(made: tuple[Path, Content, Check]) -> None:
    """The whole website of the sample also passes the check."""
    root, content, check = made
    first = make_release(root, RELEASE, content, check)
    assert first == current(root)
    assert sorted(p.name for p in first.path.iterdir()) == [
        "osobni", "prehled", "soubory-prehled.txt", "soubory-vse.txt", "vse",
    ]  # fmt: skip
    assert "/index.html" in (first.path / "soubory-vse.txt").read_text(encoding="utf-8").splitlines()
    before = pages(first)
    assert not [name for name, data in before.items() if str(root).encode() in data]
    assert not (root / WEB_FOLDER / "site" / "node_modules" / ".cache").exists()  # the data of the living were in it
    shutil.rmtree(first.path)
    assert pages(make_release(root, RELEASE, content, check)) == before
    with pytest.raises(RodokmenError, match=RELEASE):
        make_release(root, RELEASE, content, check)


@pytest.mark.web
def test_landscape_goes_out_and_is_checked_as_the_rest(made: tuple[Path, Content, Check]) -> None:
    root, content, check = made
    folder = root / astro.LANDSCAPE
    folder.mkdir()
    file = folder / "near-50.00-15.00.json"
    living = json.loads(content.accounts)[0]
    try:
        file.write_text('{"cells": 1}', encoding="utf-8")
        shutil.rmtree(root / WEB_FOLDER / "releases" / RELEASE, ignore_errors=True)
        release = make_release(root, RELEASE, content, check)
        for edition in Edition:
            assert len(list(release.edition(edition).glob("_astro/near-50.00-15.00.*.json"))) == 1
        shutil.rmtree(release.path)
        file.write_text(json.dumps({"id": living["id"], "name": living["name"]}), encoding="utf-8")
        with pytest.raises(Unfit) as caught:
            make_release(root, RELEASE, content, check)
        assert any("_astro/near-50.00-15.00." in p.entity for p in caught.value.problems)
    finally:
        shutil.rmtree(folder)


@pytest.mark.web
@pytest.mark.usefixtures("shared_build")
def test_problem_leaves_no_release_behind(made: tuple[Path, Content, Check]) -> None:
    root, content, _ = made
    before = sorted((root / WEB_FOLDER / "releases").glob("*")), os.path.realpath(root / WEB_FOLDER / "current")
    problem = SiteProblem(rule="x", entity="x", field="", message="nález", hint="")
    with pytest.raises(Unfit) as caught:
        make_release(root, "20270101T000000Z", content, lambda _: (problem,))
    assert caught.value.problems == (problem,)
    assert (sorted((root / WEB_FOLDER / "releases").glob("*")),
            os.path.realpath(root / WEB_FOLDER / "current")) == before  # fmt: skip
    assert not (root / WEB_FOLDER / "build").exists()


@pytest.mark.web
def test_failed_build_shows_why_and_leaves_nothing(made: tuple[Path, Content, Check]) -> None:
    root, content, check = made
    broken = content._replace(editions={**content.editions, Edition.VSE: EditionContent('{"edition": "vse"}', {})})
    with pytest.raises(RodokmenError, match="Sestavení vydání vse selhalo"):
        make_release(root, "20270101T000000Z", broken, check)
    assert not (root / WEB_FOLDER / "releases" / "20270101T000000Z").exists()


def script(folder: Path, name: str, body: str) -> None:
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    (folder / name).chmod(0o755)


@pytest.mark.parametrize("node", [None, "echo v20.11.1", "echo v22.17.9", "exit 1"])
def test_missing_or_old_node_is_explained(node: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools = tmp_path / "bin"
    script(tools, "npm", "exit 1")
    if node is not None:
        script(tools, "node", node)
    monkeypatch.setenv("PATH", str(tools))
    with pytest.raises(RodokmenError, match=r"Web potřebuje Node 22\.18 nebo novější"):
        astro.check_node()


@pytest.mark.parametrize("version", ["v22.18.0", "v26.3.0"])
def test_new_node_is_enough(version: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script(tmp_path / "bin", "npm", "exit 0")
    script(tmp_path / "bin", "node", f"echo {version}")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    astro.check_node()


def test_packages_are_installed_only_when_the_lock_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    site = tmp_path / "web" / "site"
    (site / "old").mkdir(parents=True)
    script(tmp_path / "bin", "npm", 'mkdir -p node_modules; echo "$@" >> node_modules/runs')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/bin:/usr/bin")
    for _ in range(2):
        astro.copy_template(site)
        astro.install(site)
    runs = site / "node_modules" / "runs"
    assert not (site / "old").exists() and (site / "astro.config.mjs").is_file()
    assert len(runs.read_text().splitlines()) == 1 and runs.read_text().startswith("ci ")
    (site / "package-lock.json").write_text("{}", encoding="utf-8")
    astro.install(site)
    assert len(runs.read_text().splitlines()) == 2


def test_landscape_of_the_project_joins_the_base(tmp_path: Path) -> None:
    site, folder = tmp_path / "site", tmp_path / "krajina"
    relief = site / "src" / "relief"
    astro.copy_template(site)
    astro.add_landscape(site, folder)  # a project need not have it
    assert [p.name for p in relief.iterdir()] == ["base.json"]
    folder.mkdir()
    names = ("mid-50.00-15.00.json", "near--33.90--70.50.json", "towns.json")
    for name in (*names, ".DS_Store"):
        (folder / name).write_text("{}", encoding="utf-8")
    astro.add_landscape(site, folder)
    assert {p.name for p in relief.iterdir()} == {"base.json", *names}
    astro.copy_template(site)  # what the project no longer has goes away
    assert [p.name for p in relief.iterdir()] == ["base.json"]


@pytest.mark.parametrize("name", ["base.json", "poznamky.txt"])
def test_landscape_with_a_strange_file_is_refused(name: str, tmp_path: Path) -> None:
    astro.copy_template(tmp_path / "site")
    (tmp_path / "krajina").mkdir()
    (tmp_path / "krajina" / name).write_text("{}", encoding="utf-8")
    with pytest.raises(RodokmenError, match=name):
        astro.add_landscape(tmp_path / "site", tmp_path / "krajina")


def test_failed_installation_is_explained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script(tmp_path / "bin", "npm", "echo getaddrinfo ENOTFOUND registry; exit 1")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/bin:/usr/bin")
    astro.copy_template(tmp_path / "web" / "site")
    with pytest.raises(RodokmenError, match="ENOTFOUND") as caught:
        astro.install(tmp_path / "web" / "site")
    assert "internetu" in (caught.value.hint or "")
    assert not (tmp_path / "web" / "site" / "node_modules" / astro.INSTALLED).exists()


@pytest.mark.web
@pytest.mark.usefixtures("shared_build")
def test_pictures_no_kept_release_shows_are_removed(made: tuple[Path, Content, Check]) -> None:
    root, content, _ = made
    folder = media_folder(root)
    held, stale = "1" * 64 + ".webp", "f" * 64 + "-900.webp"
    other = root / WEB_FOLDER / "releases" / "20280101T000000Z" / "vse"
    other.mkdir(parents=True)
    (other / "index.html").write_text(f'<img src="/media/{held}">', encoding="utf-8")
    for name in (held, stale, f".{stale}.{'0' * 32}.tmp", "poznamka.txt"):
        (folder / name).write_bytes(b"x")
    try:
        make_release(root, "20270201T000000Z", content, lambda _: ())  # the data say another release
        assert {p.name for p in folder.iterdir()} == {*content.media, held, "poznamka.txt"}
    finally:
        shutil.rmtree(other.parent)
        (folder / held).unlink(missing_ok=True)
        (folder / "poznamka.txt").unlink(missing_ok=True)
