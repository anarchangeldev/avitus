"""Deployment to a server that is a folder: the commands are carried out in it by this file, nothing leaves here."""

import re
import shlex
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from rodokmen.commands import web_run
from rodokmen.commands.web_run import WebOutput, run_web_build, run_web_deploy
from rodokmen.errors import RodokmenError
from rodokmen.locks import lock
from rodokmen.model.base import evolve
from rodokmen.model.config import DeployConfig
from rodokmen.model.family import Note
from rodokmen.project import Project
from rodokmen.site.build import Builds
from rodokmen.site.deploy import DeployOutput, Made, deploy
from rodokmen.site.model import Edition
from rodokmen.site.release import WEB_FOLDER, media_folder
from rodokmen.storage.lists import read_ledger
from tests.site.deployment import (
    OLD,
    OLD_PICTURES,
    URL,
    Deployment,
    During,
    FailsOnce,
    Folder,
    OldRsync,
    deploy_by,
)
from tests.site.project import note, site_project
from tests.site.sample import sample_config
from tests.site.tiny_release import PICTURE, put
from tests.site.web_tools import installed


@pytest.fixture
def deployment(tmp_path: Path) -> Deployment:
    (tmp_path / "p").mkdir()
    return Deployment(tmp_path, "/var/lib/rodokmen-web")


def test_release_is_uploaded_and_switched(deployment: Deployment) -> None:
    out = deployment.run()
    server, release = deployment.server, deployment.release
    assert (server.current, deployment.published) == (release.id, 1)
    there = server.root / "releases" / release.id
    assert sorted(p.name for p in there.iterdir()) == sorted(p.name for p in release.path.iterdir())
    assert (server.root / "media" / PICTURE).is_file()
    assert (out.release, out.url, out.news, out.warning) == (release.id, URL, 2, None)
    assert out.uploaded == sum(1 for e in Edition for p in release.edition(e).rglob("*") if p.is_file()) + 1
    private = ("osobni", "soubory-prehled.txt", "soubory-vse.txt")
    assert {server.owners[n] for n in private} == {"root:rodokmen"}
    assert {server.modes[n] for n in private} == {"u=rwX,g=rX,o="}
    assert {server.owners[n] for n in ("prehled", "vse")} == {"root:root"}
    assert {server.modes[n] for n in ("prehled", "vse", "media")} == {"u=rwX,go=rX"}
    assert server.modes[f"{release.id}.tmp"] == "0755"  # else nginx could not get in, and the check would not notice


def test_closed_website_is_checked_without_a_login(deployment: Deployment) -> None:
    deployment.run()
    asked = [c for c in deployment.server.calls if c[0] == "curl"]
    addresses = {c[-1].removeprefix(URL) for c in asked}
    assert {"/", "/index.html", f"/media/{PICTURE}", "/osobni/osoby.json"} <= addresses
    assert not [c for c in asked if "--location" in c or "-L" in c]


@pytest.mark.parametrize(
    "step",
    ["rsync -rt", "files-from", ".tmp/", "chown", "ln -sT", "mkdir -m", "mv -T -- /var/lib/rodokmen-web/releases",
     "ln -sfn", "current.new /var/lib/rodokmen-web/current", "readlink", "curl"],
)  # fmt: skip
def test_failure_at_any_step_keeps_the_old_release(step: str, deployment: Deployment) -> None:
    server = deployment.server
    once = FailsOnce(server, step)
    with pytest.raises(RodokmenError, match="spojení spadlo"):
        deploy(deployment.project, runner=once, dry_run=False, make=lambda _: Made(deployment.release, 0, _never))
    assert once.failed
    assert server.current == OLD[-1]
    assert (server.root / "current" / "vse" / "index.html").is_file()
    assert all((server.root / "media" / p).is_file() for p in OLD_PICTURES)


def test_release_that_cannot_be_taken_back_is_said_aloud(deployment: Deployment) -> None:
    """The connection is lost right after the switch."""
    deployment.server.open = ("/index.html",)
    switch = "mv -T -- /var/lib/rodokmen-web/current.new"
    with pytest.raises(RodokmenError, match="401") as caught:
        deploy(
            deployment.project, runner=FailsOnce(deployment.server, switch, after=1), dry_run=False,
            make=lambda _: Made(deployment.release, 0, _never),
        )  # fmt: skip
    assert caught.value.code == "deploy_stuck" and OLD[-1] in (caught.value.hint or "")


def _never() -> None:
    raise AssertionError("the book of releases must not change")


@pytest.mark.parametrize("address", ["/index.html", f"/media/{PICTURE}", "/osobni/osoby.json"])
def test_open_page_rolls_back(address: str, deployment: Deployment) -> None:
    deployment.server.open = (address,)
    with pytest.raises(RodokmenError, match=re.escape(address)) as caught:
        deployment.run()
    assert caught.value.code == "deploy_open"
    assert (deployment.server.current, deployment.published) == (OLD[-1], 0)
    assert sorted(p.name for p in (deployment.server.root / "releases").iterdir()) == list(OLD)


def test_first_release_that_is_open_leaves_none(deployment: Deployment) -> None:
    (deployment.server.root / "current").unlink()
    deployment.server.open = ("/index.html",)
    with pytest.raises(RodokmenError):
        deployment.run()
    assert not (deployment.server.root / "current").is_symlink()


def test_keeps_three_releases(deployment: Deployment) -> None:
    (deployment.server.root / "releases" / "20260215T000000Z.tmp").mkdir()  # of a deployment that did not finish
    (deployment.server.root / "releases" / "moje").mkdir()
    out = deployment.run()
    assert out.removed == (OLD[0],)
    names = sorted(p.name for p in (deployment.server.root / "releases").iterdir())
    assert names == sorted([*OLD[1:], deployment.release.id, "moje"])


def test_picture_of_a_kept_release_stays(deployment: Deployment) -> None:
    (deployment.server.root / "media" / "poznamka.txt").write_text("x")
    deployment.run()
    names = {p.name for p in (deployment.server.root / "media").iterdir()}
    assert names == {*OLD_PICTURES[1:], PICTURE, "poznamka.txt"}


def _with_confidential(deployment: Deployment) -> str:
    """The new release has the confidential part, and so have the old ones; the address of its file."""
    picture = "/duverne/soubory/" + "b" * 64 + ".webp"
    folder = deployment.release.confidential
    for name in ("index.html", "osoba/os-0001/index.html", picture.removeprefix("/duverne/")):
        put(folder / name, "x")
    for old in OLD:
        put(deployment.server.root / "releases" / old / "duverne" / "index.html", "x")
    return picture


def test_confidential_part_is_only_for_the_service_and_only_in_the_running_release(deployment: Deployment) -> None:
    picture, server = _with_confidential(deployment), deployment.server
    out = deployment.run()
    assert out.warning is None
    assert (server.owners["duverne"], server.modes["duverne"]) == ("root:rodokmen", "u=rwX,g=rX,o=")
    assert [p.parent.name for p in server.root.glob("releases/*/duverne")] == [deployment.release.id]
    asked = {c[-1].removeprefix(URL) for c in server.calls if c[0] == "curl"}
    assert {"/duverne/", "/duverne/osoba/os-0001/", picture} <= asked


@pytest.mark.parametrize("which", [0, 1, 2])
def test_open_confidential_part_rolls_back(which: int, deployment: Deployment) -> None:
    picture = _with_confidential(deployment)
    deployment.server.open = (("/duverne/", "/duverne/osoba/os-0001/", picture)[which],)
    with pytest.raises(RodokmenError, match="401") as caught:
        deployment.run()
    assert caught.value.code == "deploy_open" and deployment.server.current == OLD[-1]
    assert not (deployment.server.root / "releases" / deployment.release.id).exists()
    assert (deployment.server.root / "releases" / OLD[-1] / "duverne").is_dir()  # it is the running one again


def test_release_without_the_confidential_part_takes_it_off_the_server(deployment: Deployment) -> None:
    _with_confidential(deployment)
    shutil.rmtree(deployment.release.confidential)
    deployment.run()
    assert not list(deployment.server.root.glob("releases/*/duverne"))


def test_picture_withheld_since_does_not_stay_on_the_server(deployment: Deployment) -> None:
    withheld = frozenset({OLD_PICTURES[2], "f" * 64 + ".webp"})
    deploy(
        deployment.project, runner=deployment.server, dry_run=False,
        make=lambda _: Made(deployment.release, 0, lambda: None, withheld),
    )  # fmt: skip
    names = {p.name for p in (deployment.server.root / "media").iterdir()}
    assert names == {OLD_PICTURES[1], PICTURE}


def test_failed_cleaning_is_only_a_warning(deployment: Deployment) -> None:
    deployment.server.fails = "ls -1 -- /var/lib/rodokmen-web/media"
    out = deployment.run()
    assert "uklidit" in (out.warning or "") and deployment.server.current == deployment.release.id
    assert deployment.published == 1


def test_book_that_cannot_be_written_is_only_a_warning(deployment: Deployment) -> None:
    def full() -> None:
        raise OSError("disk je plný")

    out = deploy(
        deployment.project, runner=deployment.server, dry_run=False, make=lambda _: Made(deployment.release, 0, full)
    )
    assert "disk je plný" in (out.warning or "") and deployment.server.current == deployment.release.id


def test_dry_run_calls_nothing(deployment: Deployment) -> None:
    out = deployment.run(dry_run=True)
    assert out.dry_run and out.release == deployment.release.id
    assert (deployment.server.calls, deployment.published) == ([], 0)


def test_without_deploy_settings(deployment: Deployment) -> None:
    project = Project(root=deployment.project.root, config=evolve(deployment.project.config, site=None))
    with pytest.raises(RodokmenError) as caught:
        deploy(project, runner=deployment.server, dry_run=True, make=lambda _: Made(deployment.release, 0, _never))
    assert caught.value.code == "missing_deploy" and "[site.deploy]" in (caught.value.hint or "")


def _no_folder(s: Folder) -> None:
    shutil.rmtree(s.root / "media")


def _no_group(s: Folder) -> None:
    s.group = False


@pytest.mark.parametrize(("spoil", "missing"), [(_no_folder, "/var/lib/rodokmen-web/media"), (_no_group, "rodokmen")])
def test_unprepared_server_is_explained_before_anything_is_sent(spoil: Callable[[Folder], None], missing: str,
                                                                deployment: Deployment) -> None:  # fmt: skip
    spoil(deployment.server)
    with pytest.raises(RodokmenError, match=missing) as caught:
        deployment.run()
    assert caught.value.code == "missing_target"
    assert not [c for c in deployment.server.calls if c[0] == "rsync"]


@pytest.mark.parametrize("old", [False, True])
def test_host_and_path_are_never_a_shell_string(old: bool, tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    path = "/srv/muj web; rm -rf $HOME"
    deployment = Deployment(tmp_path, path)
    server = deployment.server
    runner = OldRsync(server) if old else server
    deploy(deployment.project, runner=runner, dry_run=False, make=lambda _: Made(deployment.release, 0, lambda: None))
    assert server.current == deployment.release.id
    for call in server.calls:
        if call[0] == "ssh":
            assert not [w for w in shlex.split(call[4]) if "muj" in w and not w.startswith(path)]


def _free(root: Path) -> bool:
    with (root / WEB_FOLDER / "build.lock").open("a") as file:
        try:
            lock(file.fileno(), timeout_s=0)
        except BlockingIOError:
            return False
    return True


def test_no_build_can_start_until_the_deployment_ends(deployment: Deployment) -> None:
    root = deployment.project.root
    seen: list[bool] = []

    def look() -> None:
        seen.append(_free(root))

    deploy_by(deployment, During(deployment.server, "files-from", look))
    assert seen == [False] and _free(root)


def _sample(tmp_path: Path, *changed: Note) -> tuple[Path, Folder]:
    config = sample_config()
    assert config.site is not None
    deploy = DeployConfig(host="root@server", url=URL)
    site_project(tmp_path / "p", *changed, config=evolve(config, site=evolve(config.site, deploy=deploy)))
    return tmp_path / "p", Folder(tmp_path / "server", deploy.path)


@pytest.mark.web
@pytest.mark.usefixtures("shared_build")
def test_whole_way_with_an_open_website_writes_no_book(tmp_path: Path) -> None:
    root, server = _sample(tmp_path)
    server.open = ("/osobni/osoby.json",)
    with pytest.raises(RodokmenError, match="401"):
        run_web_deploy(root, server, dry_run=False)
    assert not (root / "data" / "site_releases.json").exists()


@pytest.mark.web
@pytest.mark.usefixtures("shared_build")
def test_whole_way_of_a_dry_run_leaves_the_server_alone(tmp_path: Path) -> None:
    root, server = _sample(tmp_path)
    out = run_web_deploy(root, server, dry_run=True)
    assert isinstance(out, DeployOutput) and server.calls == []
    assert not (root / "data" / "site_releases.json").exists()


@pytest.mark.web
def test_whole_way_writes_the_book_only_after_the_switch(tmp_path: Path) -> None:
    """From the database to the server."""
    root, server = _sample(tmp_path)
    installed(root)
    out = run_web_deploy(root, server, dry_run=False)
    assert isinstance(out, DeployOutput) and server.current == out.release
    ledger = read_ledger(root)
    assert ledger.baseline is not None and "os-0004" in ledger.seen
    assert {p.name for p in (server.root / "media").iterdir()} == {p.name for p in media_folder(root).iterdir()}
    assert read_ledger(root).living  # so that a death does not let anything out next time


def _dry_run(root: Path) -> object:
    return run_web_deploy(root, _Never(), dry_run=True)


@pytest.mark.parametrize("command", [run_web_build, _dry_run])
def test_pictures_are_prepared_only_under_the_build_lock(
    command: Callable[[Path], object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _ = _sample(tmp_path)
    seen: list[bool] = []

    def compose(_: Project) -> Builds:
        seen.append(_free(root))
        raise RodokmenError("stop", "dál už ne")

    monkeypatch.setattr(web_run, "compose_now", compose)
    with pytest.raises(RodokmenError, match="dál už ne"):
        command(root)
    assert seen == [False] and _free(root)


class _Never:
    def run(self, args: Sequence[str]) -> str:
        raise AssertionError(args)


def test_finding_sends_nothing(tmp_path: Path) -> None:
    root, server = _sample(tmp_path, note("Eva Nováková, 1983"))
    out = run_web_deploy(root, server, dry_run=False)
    assert isinstance(out, WebOutput) and out.status_code() == 3
    assert not [c for c in server.calls if c[0] != "ssh"]
