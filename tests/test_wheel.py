"""What the built package carries besides the code."""

import subprocess
import zipfile
from pathlib import Path

import pytest

from rodokmen.commands.skill import packaged_files

REPOSITORY = Path(__file__).parents[1]
LICENCES = (
    "LICENSE", "LICENSES/MIT-rodokmen-skill.txt", "LICENSES/Apache-2.0-topola.txt", "NOTICE.md",
    "src/rodokmen/webapp/src/fonts/LICENSE-literata.txt", "src/rodokmen/webapp/src/fonts/LICENSE-source-sans-3.txt",
)  # fmt: skip


@pytest.fixture(scope="module")
def names(tmp_path_factory: pytest.TempPathFactory) -> set[str]:
    out = tmp_path_factory.mktemp("wheel")
    done = subprocess.run(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(out)],
        cwd=REPOSITORY, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0 and "offline" in done.stderr.lower():
        pytest.skip("uv nemá uv_build v mezipaměti")
    assert done.returncode == 0, done.stderr
    [wheel] = out.glob("*.whl")
    return set(zipfile.ZipFile(wheel).namelist())


def test_the_wheel_has_the_skill(names: set[str]) -> None:
    assert {f"rodokmen/skill/{name}" for name in packaged_files()} <= names


def test_the_wheel_has_the_licences(names: set[str]) -> None:
    kept = {name.partition(".dist-info/licenses/")[2] for name in names}
    assert set(LICENCES) <= kept


def test_licence_names_the_author() -> None:
    text = (REPOSITORY / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("# PolyForm Noncommercial License 1.0.0\n")
    assert text.endswith("\nRequired Notice: Copyright Lukáš Petráček (https://www.anarchangel.cz)\n")


def test_the_template_of_the_website_has_no_landscape_of_a_family(names: set[str]) -> None:
    relief = "rodokmen/webapp/src/relief/"
    assert {n.removeprefix(relief) for n in names if n.startswith(relief)} - {""} == {"base.json"}
