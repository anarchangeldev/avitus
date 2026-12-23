"""A copy of the real data in which nothing stops the website: what a person has yet to mend in the texts
is hidden or excused, so that the rest of the website can be tried."""

import os
import subprocess
from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import SiteTextKey
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import parse_id
from rodokmen.project import Project
from rodokmen.site.build import Builds
from rodokmen.site.exceptions import EXCEPTIONS_FILE
from rodokmen.site.model import SiteProblem
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.media_file import media_facts
from tests.project import open_store

# where the pictures are when the project itself does not have them; read once, `HOME` is redirected in tests
_NAMED = os.environ.get("RODOKMEN_REAL_PICTURES")
_PICTURES = Path(_NAMED).expanduser().absolute() if _NAMED else None


def settle(project: Project, builds: Builds) -> None:
    """Texts with a finding are hidden, or excused where the check allows it; files missing in the copy are fetched."""
    blocks: list[str] = []
    with open_store(project) as store, store.transaction() as tx:
        for problem in builds.problems:
            if problem.rule == "media_missing":
                _fetch(project, tx, problem)
            elif problem.entity == SiteTextKey.INTRO.value:
                _without_intro(store, tx)
            elif isinstance(found := tx.get(parse_id(problem.entity)), Article | Note):
                tx.put(evolve(found, public=False))
            elif "[[exception]]" in problem.hint:
                blocks.append(problem.hint.partition("\n")[2].replace('reason = ""', 'reason = "zkouška"'))
            else:
                raise AssertionError(f"nejde skrýt: {problem.rule} {problem.entity} {problem.field}")
    with (project.root / EXCEPTIONS_FILE).open("a", encoding="utf-8") as f:
        f.write("".join(f"{b}\n" for b in dict.fromkeys(blocks)))


def _fetch(project: Project, tx: Transaction, problem: SiteProblem) -> None:
    file = tx.get(parse_id(problem.entity))
    assert isinstance(file, MediaFile)
    target = project.root / file.path
    if _PICTURES is not None and (source := _PICTURES / file.path).is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cp", str(source), str(target)], check=True)
        if media_facts(project.root, Path(file.path)).sha256 == file.sha256:
            return
    tx.put(evolve(file, publish=False))


def _without_intro(store: Store, tx: Transaction) -> None:
    intro = store.site_text(SiteTextKey.INTRO)
    assert intro is not None
    tx.put(evolve(intro, paragraphs=()))
