"""The sample family as a `SiteContext`: what the parts of the export are tried over."""

import contextlib
from collections.abc import Generator, Iterable
from datetime import date
from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.config import ProjectConfig
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import ArticleId, NoteId
from rodokmen.model.kinds import Entity, entity_key, kind_of
from rodokmen.project import Project
from rodokmen.site.context import SiteContext
from rodokmen.site.model import Edition
from tests.project import make_project, open_store
from tests.site.sample import sample_config, sample_entities, sample_files

TODAY = date(2026, 12, 22)


def site_project(folder: Path, *changed: Entity, config: ProjectConfig | None = None) -> Project:
    """The sample as a project with the files of its pictures; `changed` as in `site_context`."""
    folder.mkdir(exist_ok=True)
    project = make_project(folder, *_with(changed), config=config or sample_config())
    for name, data in sample_files().items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return project


def _with(changed: Iterable[Entity]) -> list[Entity]:
    entities = {(kind_of(e), entity_key(e)): e for e in sample_entities()}
    return list((entities | {(kind_of(e), entity_key(e)): e for e in changed}).values())


@contextlib.contextmanager
def site_context(
    tmp_path: Path, edition: Edition, *changed: Entity, config: ProjectConfig | None = None, exceptions: str = ""
) -> Generator[SiteContext]:
    """`changed` entities take the place of those of the sample with the same ID, others are added."""
    folder = tmp_path / edition.value
    folder.mkdir()
    project = make_project(folder, *_with(changed), config=config or sample_config())
    if exceptions:
        (folder / "web_exceptions.toml").write_text(exceptions, encoding="utf-8")
    with open_store(project) as store:
        yield SiteContext(store, project, edition, TODAY)


def sampled[E: Entity](cls: type[E], id: str, **changes: object) -> E:
    """An entity of the sample, changed."""
    found = next(e for e in sample_entities() if isinstance(e, cls) and entity_key(e) == id)
    return evolve(found, **changes)


def note(text: str) -> Note:
    """The public note about os-0008."""
    return sampled(Note, NoteId("po-0001"), text=text)


def article(text: str) -> Article:
    return sampled(Article, ArticleId("za-0001"), text=text)
