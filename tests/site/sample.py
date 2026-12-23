"""The sample family for the tests of the website: `sample_entities()` with `sample_config()` as a project
(`make_project`), `sample_files()` for its media, and `sample_site(edition)` as the finished data.

`uv run python -m tests.site.sample` writes `tests/data/site/{prehled,vse}.json`, which the web app is tried over.
"""

from pathlib import Path

from rodokmen.site.model import Edition
from tests.site.entities import sample_config, sample_entities, sample_files
from tests.site.site_data import sample_site

__all__ = ["FIXTURES", "sample_config", "sample_entities", "sample_files", "sample_json", "sample_site"]

FIXTURES = Path(__file__).parents[1] / "data" / "site"


def sample_json(edition: Edition) -> str:
    return sample_site(edition).model_dump_json(indent=1) + "\n"


if __name__ == "__main__":
    for e in Edition:
        (FIXTURES / f"{e.value}.json").write_text(sample_json(e), encoding="utf-8")
