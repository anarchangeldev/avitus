"""The generated files follow the model and the sample."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import rodokmen
from rodokmen.site.model import Edition, SiteData, json_schema
from tests.site.sample import FIXTURES, sample_json

WEBAPP = Path(rodokmen.__file__).parent / "webapp"


@pytest.mark.parametrize("edition", Edition)
def test_fixtures_match_the_sample(edition: Edition) -> None:
    text = (FIXTURES / f"{edition.value}.json").read_text(encoding="utf-8")
    assert text == sample_json(edition), "spusť uv run python -m tests.site.sample"
    assert SiteData.model_validate_json(text).edition is edition


def test_schema_requires_every_field_of_the_file() -> None:
    models = [d for d in json_schema()["$defs"].values() if d.get("type") == "object"]
    assert len(models) > 30
    assert all(set(m["required"]) == set(m["properties"]) for m in models)


def test_module_prints_the_schema() -> None:
    out = subprocess.run([sys.executable, "-m", "rodokmen.site.model"], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == json_schema() and out.stderr == ""


def test_typescript_types_are_current() -> None:
    node = shutil.which("node")
    if node is None or not (WEBAPP / "node_modules" / "json-schema-to-typescript").is_dir():
        pytest.skip("bez Node nebo bez npm ci")
    env = os.environ | {"PYTHON": sys.executable}
    out = subprocess.run([node, "scripts/types.mjs", "--check"], cwd=WEBAPP, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
