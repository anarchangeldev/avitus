"""What an upload sends: only the files that differ from the release running on the server, and after a failure only
the rest. The rsync is a real one, each that this computer has; only the way to the server is a folder."""

import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from rodokmen.site.model import Edition
from tests.site.deployment import OLD, Deployment, FailsOnce, Folder, OldRsync, deploy_by

BIG = 3_000_000
RSYNCS = sorted({os.path.realpath(p) for f in ("/usr/bin", *os.get_exec_path())
                 if os.access(p := os.path.join(f, "rsync"), os.X_OK)})  # fmt: skip


class RealRsync:
    """`sent` are the bytes each upload took."""

    def __init__(self, server: Folder, program: str, folder: Path) -> None:
        self.server = server
        self.program = program
        self.sent: list[int] = []
        self.shell = folder / "to-server"
        # the options and the host go first: `root@server` from the rsync of macOS, `-l root server` from the other one
        self.shell.write_text(
            f'#!/bin/sh\nwhile [ $# -gt 0 ] && [ "$1" != "{program}" ]; do shift; done\nexec sh -c "$*"\n'
        )
        self.shell.chmod(0o755)

    def run(self, args: Sequence[str]) -> str:
        if args[0] != "rsync":
            return self.server.run(args)
        if args[1:] == ["--version"]:
            return subprocess.run([self.program, "--version"], capture_output=True, text=True, check=True).stdout
        at = args.index("-e")
        host, _, path = args[-1].partition(":")
        there = [f"--rsync-path={self.program}", "--stats"]
        self.server.calls.append(list(args))
        said = subprocess.run(
            [self.program, *there, *args[1:at], "-e", f"{self.shell} -o BatchMode=yes", *args[at + 2 : -1],
             f"{host}:{self.server.folder}{path}"],
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        found = re.search(r"^Total (?:bytes )?sent: ([\d,.]+)", said, re.M)
        assert found, said
        self.sent.append(int(re.sub(r"\D", "", found[1])))
        return said


@pytest.fixture
def deployment(tmp_path: Path) -> Deployment:
    (tmp_path / "p").mkdir()
    return Deployment(tmp_path, "/var/lib/rodokmen-web")


@pytest.fixture(params=RSYNCS or [pytest.param("", marks=pytest.mark.skip(reason="bez rsync"))])
def rsync(request: pytest.FixtureRequest, deployment: Deployment, tmp_path: Path) -> RealRsync:
    (deployment.release.edition(Edition.VSE) / "velky.js").write_bytes(os.urandom(BIG))
    return RealRsync(deployment.server, request.param, tmp_path)


def _files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def _running(deployment: Deployment) -> Path:
    """The release runs already, only its files are older."""
    live = deployment.server.root / "releases" / OLD[-1]
    shutil.rmtree(live)
    shutil.copytree(deployment.release.path, live)
    for file in live.rglob("*"):
        os.utime(file, (1_600_000_000, 1_600_000_000))
    return live


def test_only_what_differs_from_the_running_release_is_sent(deployment: Deployment, rsync: RealRsync) -> None:
    live = _running(deployment)
    page = live / "vse" / "index.html"
    now = deployment.release.path / "vse" / "index.html"
    page.write_text(now.read_text()[:-1] + "x")  # of the same size and time: only the content tells
    os.utime(page, (now.stat().st_mtime, now.stat().st_mtime))
    before = _files(live)

    deploy_by(deployment, rsync)

    new = deployment.server.root / "releases" / deployment.release.id
    assert _files(new) == _files(deployment.release.path)
    assert rsync.sent[-1] < BIG / 10
    assert _files(live) == before
    shared = {p.stat().st_ino for p in live.rglob("*")} & {p.stat().st_ino for p in new.rglob("*")}
    assert not shared  # or the rights set on the new release would change also in the running one


def test_an_upload_that_broke_is_continued(deployment: Deployment, rsync: RealRsync) -> None:
    left = deployment.server.root / "releases" / "20260215T000000Z.tmp"  # of an earlier build
    shutil.copytree(deployment.release.path, left)
    (left / "vse" / "zrusena.html").write_text("ta už na webu není")
    (left / "vse" / "index.html").unlink()

    deploy_by(deployment, rsync)

    assert _files(deployment.server.root / "releases" / deployment.release.id) == _files(deployment.release.path)
    assert rsync.sent[-1] < BIG / 10
    assert not left.exists()


def test_what_is_continued_is_closed_until_it_is_whole(deployment: Deployment) -> None:
    """It may have failed when its rights were already set for everybody."""
    aside = f"/{deployment.release.id}.tmp"
    with pytest.raises(Exception, match="spojení spadlo"):
        deploy_by(deployment, FailsOnce(deployment.server, "mv -T -- /var/lib/rodokmen-web/releases"))
    assert deployment.server.modes[aside[1:]] == "0755"
    deployment.server.calls.clear()

    deploy_by(deployment, deployment.server)

    calls = [" ".join(c) for c in deployment.server.calls]
    closed = next(i for i, c in enumerate(calls) if "chmod 0700" in c and aside in c)
    assert closed < next(i for i, c in enumerate(calls) if c.startswith("rsync -rt") and aside in c)


def test_the_first_release_has_nothing_to_compare_with(deployment: Deployment) -> None:
    (deployment.server.root / "current").unlink()
    deploy_by(deployment, OldRsync(deployment.server))
    assert not [a for c in deployment.server.calls for a in c if a.startswith("--copy-dest")]
