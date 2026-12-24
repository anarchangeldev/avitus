"""The whole website over the real data: one build for the module. Only numbers, never a name in an output."""

import json
import re
import shutil
import time
from collections.abc import Generator, Iterable
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from rodokmen.commands.web_run import run_web_data
from rodokmen.project import Project
from rodokmen.site.build import Builds, build_both
from rodokmen.site.bundle import Unfit, bundle
from rodokmen.site.model import Edition, SiteData
from rodokmen.site.release import ReleaseDir
from tests.project import open_store
from tests.real.conftest import copied
from tests.real.settled import settle
from tests.site.web_tools import installed

RELEASE = "20261222T181800Z"
TODAY = date(2026, 12, 22)
_ROUNDS = 5  # what one finding hides may uncover another

pytestmark = pytest.mark.web


class Made(NamedTuple):
    project: Project
    builds: Builds
    release: ReleaseDir

    def data(self, edition: Edition) -> SiteData:
        data = self.builds.editions[edition].data
        assert data is not None
        return data


def _counted(problems: Iterable[Any]) -> str:
    return ", ".join(sorted({f"{p.rule} {p.entity} {p.field}" for p in problems}))


@pytest.fixture(scope="module")
def made(real_project: Project, tmp_path_factory: pytest.TempPathFactory) -> Generator[Made]:
    target = tmp_path_factory.mktemp("real-site") / "project"
    try:
        project = copied(real_project.root, target)
        installed(project.root)
        builds = build_both(project, RELEASE, TODAY)
        for _ in range(_ROUNDS):
            if not builds.problems:
                break
            settle(project, builds)
            builds = build_both(project, RELEASE, TODAY)
        assert not builds.problems, _counted(builds.problems)
        try:
            release, _ = bundle(project, builds)
        except Unfit as unfit:
            pytest.fail(f"kontrola vydání: {_counted(unfit.problems)}", pytrace=False)
        yield Made(project, builds, release)
    finally:
        shutil.rmtree(target, ignore_errors=True)


def _entities(project: Project, kind: str) -> list[dict[str, Any]]:
    """As they are on the disk, past the code that composes the website."""
    with open_store(project) as store:
        paths = store.conn.execute("select path from entity where kind = ?", (kind,)).fetchall()
    return [json.loads((project.root / str(row[0])).read_text(encoding="utf-8")) for row in paths]


def _number(project: Project, sql: str, *args: object) -> int:
    with open_store(project) as store:
        return int(store.conn.execute(sql, args).fetchone()[0])


def _pages(release: ReleaseDir, edition: Edition, folder: str) -> set[str]:
    return {p.parent.name for p in release.edition(edition).glob(f"{folder}/*/index.html")}


def test_web_data_is_quick(real_project: Project) -> None:
    start = time.perf_counter()
    assert run_web_data(real_project.root).pages
    assert time.perf_counter() - start < 60


def test_every_person_has_a_page(made: Made) -> None:
    all_persons = {p["id"] for p in _entities(made.project, "person")}
    assert _pages(made.release, Edition.VSE, "osoba") == all_persons
    dead = all_persons - made.builds.watch.private
    assert _pages(made.release, Edition.PREHLED, "osoba") == dead
    assert 0 < len(dead) < len(all_persons)


def test_every_family_has_a_page(made: Made) -> None:
    couples = [c for c in _entities(made.project, "couple") if c.get("certainty") != "disproved"]
    private = made.builds.watch.private
    assert _pages(made.release, Edition.VSE, "rodina") == {c["id"] for c in couples}
    assert _pages(made.release, Edition.PREHLED, "rodina") == {
        c["id"] for c in couples if any(p not in private for p in c["partners"])
    }


def test_ancestors_of_the_root(made: Made) -> None:
    root = made.project.config.root_person
    ancestors = _number(
        made.project,
        """with recursive up(id) as (
             select ? union select pc.parent from parent_child pc join up on up.id = pc.child
             where pc.kind = 'biological' and pc.preferred = 1 and pc.certainty != 'disproved')
           select count(*) from up""",
        root,
    )
    for edition in Edition:
        slots = made.data(edition).ancestors
        assert len({s.number for s in slots}) == len(slots) >= ancestors
    assert len({s.person.id for s in made.data(Edition.VSE).ancestors}) == ancestors


def test_records_with_a_picture(made: Made) -> None:
    published = {m["id"] for m in _entities(made.project, "media") if m.get("publish")}
    tree = {"family_tree_person", "family_tree_family"}
    records = [r for r in _entities(made.project, "record") if r["kind"] not in tree]
    shown = {r.id: set(r.media) for r in research.records} if (research := made.data(Edition.VSE).research) else {}
    assert shown.keys() == {r["id"] for r in records} == _pages(made.release, Edition.VSE, "zapis")
    wanted = {r["id"]: found for r in records if (found := published & set(r.get("media", ())))}
    assert wanted and {id: media for id, media in shown.items() if media} == wanted
    for id in wanted:
        page = made.release.edition(Edition.VSE) / "zapis" / id / "index.html"
        assert "/media/" in page.read_text(encoding="utf-8")


def test_overview_has_no_picture_nor_research(made: Made) -> None:
    folder = made.release.edition(Edition.PREHLED)
    assert not [p for p in ("vyzkum", "zapis", "pomozte", "media") if (folder / p).exists()]
    pages = [p.read_text(encoding="utf-8") for p in folder.rglob("*.html")]
    assert not [p for p in pages if re.search(r"/media/|(?<![\w-])ci-\d", p)]
    assert Path(folder / "pagefind").is_dir()
