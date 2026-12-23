"""Builds of the website in tests without the network: the packages installed next to the template are cloned."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rodokmen.site import astro
from rodokmen.site.model import Edition
from rodokmen.site.release import WEB_FOLDER
from tests.site.sample import sample_site

ACCOUNTS = tuple(p for p in sample_site(Edition.VSE).persons if p.living)


def installed(root: Path) -> None:
    """The project has the packages as after `npm ci`."""
    packages = astro.TEMPLATE / "node_modules"
    if shutil.which("npm") is None or not packages.is_dir():
        pytest.skip("the website needs Node and `npm ci` in src/rodokmen/webapp")
    site = root / WEB_FOLDER / "site"
    astro.copy_template(site)
    clone = ["cp", "-c", "-R"] if sys.platform == "darwin" else ["cp", "-R", "--reflink=auto"]
    subprocess.run([*clone, str(packages), str(site)], check=True)
    shutil.rmtree(site / "node_modules" / ".cache", ignore_errors=True)
    (site / "node_modules" / astro.INSTALLED).write_text(astro.locked(site), encoding="utf-8")
