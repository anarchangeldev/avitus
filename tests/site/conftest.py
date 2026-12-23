import os
import shutil
import subprocess
from pathlib import Path

import pytest

import rodokmen

WEBAPP = Path(rodokmen.__file__).parent / "webapp"
SAMPLES = Path(__file__).parents[1] / "data" / "site"


@pytest.fixture(scope="session")
def built_site(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Both editions of the sample website, built at once from the one template; the value is the `dist` folder."""
    npm = shutil.which("npm")
    if npm is None or not (WEBAPP / "node_modules").is_dir():
        pytest.skip("the website needs Node and `npm ci` in src/rodokmen/webapp")
    base = tmp_path_factory.mktemp("web")
    builds: dict[str, tuple[subprocess.Popen[bytes], Path]] = {}
    for edition in ("prehled", "vse"):
        env = os.environ | {
            "HOME": str(base),
            "ASTRO_TELEMETRY_DISABLED": "1",
            "RODOKMEN_SITE_DATA": str(SAMPLES / f"{edition}.json"),
            "RODOKMEN_SITE_DIST": str(base / edition),
        }
        log = base / f"{edition}.log"
        with log.open("wb") as out:
            process = subprocess.Popen([npm, "run", "build"], cwd=WEBAPP, env=env, stdout=out, stderr=subprocess.STDOUT)
        builds[edition] = (process, log)
    for edition, (process, log) in builds.items():
        assert process.wait(timeout=300) == 0, f"build of {edition} failed:\n{log.read_text()[-3000:]}"
    return {edition: base / edition for edition in builds}
