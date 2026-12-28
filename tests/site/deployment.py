"""The server in a folder and a deployment to it."""

import os
import re
import shlex
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path

from rodokmen.model.base import evolve
from rodokmen.model.config import DeployConfig, SiteConfig
from rodokmen.project import Project
from rodokmen.site.deploy import DeployOutput, Made, deploy
from rodokmen.site.release import ReleaseDir
from rodokmen.site.server import CommandFailed, Runner
from tests.project import make_project
from tests.site.tiny_release import tiny_release

URL = "https://rodokmen.example"
OLD = ("20260101T000000Z", "20260201T000000Z", "20260301T000000Z")
OLD_PICTURES = ("1" * 64 + ".webp", "2" * 64 + ".webp", "3" * 64 + ".pdf")


class Folder:
    """The server. `fails` is a word of the command that must fail, `open` the addresses anybody may see."""

    def __init__(self, folder: Path, path: str) -> None:
        self.folder = folder
        self.root = folder / path.lstrip("/")
        self.calls: list[list[str]] = []
        self.owners: dict[str, str] = {}
        self.modes: dict[str, str] = {}
        self.fails: str | None = None
        self.open: tuple[str, ...] = ()
        self.group = True
        self.version = "rsync  version 3.4.1  protocol version 32"
        for name in ("releases", "media"):
            (self.root / name).mkdir(parents=True)

    def local(self, path: str) -> Path:
        assert path.startswith("/"), path
        return self.folder / path.lstrip("/")

    def run(self, args: Sequence[str]) -> str:
        self.calls.append(list(args))
        if self.fails is not None and self.fails in " ".join(args):
            raise CommandFailed(args, 255, "spojení spadlo")
        match args[0]:
            case "ssh":
                assert list(args[1:4]) == ["-o", "BatchMode=yes", "root@server"] and len(args) == 5
                return self.remote(shlex.split(args[4]))
            case "rsync":
                return self.rsync(list(args[1:]))
            case "curl":
                return "200" if args[-1].removeprefix(URL) in self.open else "401"
            case _:
                raise AssertionError(args)

    def rsync(self, args: list[str]) -> str:
        if args == ["--version"]:
            return self.version
        *_, source, target = args
        host, _, path = target.partition(":")
        assert host == "root@server"
        out = self.local(path)
        assert out.is_dir()
        names = next(
            (Path(a.partition("=")[2]).read_text().split() for a in args if a.startswith("--files-from")), None
        )
        if "--delete" in args:
            shutil.rmtree(out)
        if names is None:
            shutil.copytree(source, out, dirs_exist_ok=True)
        for name in names or ():
            if not (out / name).exists():
                shutil.copy(Path(source) / name, out / name)
        return ""

    def remote(self, args: list[str]) -> str:
        options = [a for a in args[1:] if a.startswith("-") and a != "--"]
        rest = [a for a in args[1:] if not a.startswith("-")]
        match args[0]:
            case "true":
                pass
            case "test":
                there = self.local(rest[0])
                if not (there.is_dir() if "-d" in options else there.exists()):
                    raise CommandFailed(args, 1, "")
            case "getent":
                if not self.group:
                    raise CommandFailed(args, 2, "")
            case "rm":
                for path in map(self.local, rest):
                    shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink(missing_ok=True)
            case "mkdir":
                if self.local(rest[-1]).exists():
                    raise CommandFailed(args, 1, "File exists")
                self.local(rest[-1]).mkdir()
            case "chown" | "chmod":
                kept = self.owners if args[0] == "chown" else self.modes
                kept.update({Path(path).name: rest[0] for path in rest[1:]})
                assert all(self.local(p).exists() for p in rest[1:])
            case "mv":
                assert "-T" in options
                if self.local(rest[1]).is_symlink():
                    self.local(rest[1]).unlink()  # Windows renames over none
                self.local(rest[0]).rename(self.local(rest[1]))
            case "readlink":
                if not self.local(rest[0]).is_symlink():
                    raise CommandFailed(args, 1, "")
                return f"{self.local(rest[0]).readlink().as_posix()}\n"
            case "ln":
                if "-sT" in options and os.path.lexists(self.local(rest[1])):
                    raise CommandFailed(args, 1, "File exists")
                self.local(rest[1]).unlink(missing_ok=True)
                self.link(self.local(rest[1]), rest[0])
            case "ls":
                if not self.local(rest[0]).is_dir():
                    raise CommandFailed(args, 2, "")
                return "".join(f"{p.name}\n" for p in sorted(self.local(rest[0]).iterdir()))
            case "grep":
                files = [f for path in rest[1:] for f in self.local(path).rglob("*") if f.is_file()]
                found = [m[0] for f in files for m in re.finditer(rest[0], f.read_text("utf-8", "replace"))]
                if not found:
                    raise CommandFailed(args, 1, "")
                return "\n".join(found)
            case _:
                raise AssertionError(args)
        return ""

    def link(self, link: Path, target: str) -> None:
        """Windows has links of two kinds, and in them its own separators."""
        link.symlink_to(Path(target), target_is_directory=(link.parent / target).is_dir())

    @property
    def current(self) -> str:
        return (self.root / "current").readlink().name


class FailsOnce:
    """Only one command fails (after `after` such that did not): the way back uses the same ones."""

    def __init__(self, server: Folder, words: str, after: int = 0) -> None:
        self.server = server
        self.words = words
        self.left = after
        self.failed = False

    def run(self, args: Sequence[str]) -> str:
        if not self.failed and self.words in " ".join(args):
            self.left -= 1
            if self.left < 0:
                self.failed = True
                raise CommandFailed(args, 255, "spojení spadlo")
        return self.server.run(args)


class OldRsync:
    """It leaves the remote path to the shell there."""

    def __init__(self, server: Folder) -> None:
        self.server = server
        server.version = "openrsync: protocol version 29\nrsync version 2.6.9 compatible"

    def run(self, args: Sequence[str]) -> str:
        if args[0] == "rsync" and args[1] != "--version":
            host, _, target = args[-1].partition(":")
            [plain] = shlex.split(target)
            args = [*args[:-1], f"{host}:{plain}"]
        return self.server.run(args)


class Deployment:
    def __init__(self, tmp_path: Path, path: str) -> None:
        config = SiteConfig(title="Test", deploy=DeployConfig(host="root@server", path=path, url=URL))
        self.project = make_project(tmp_path / "p")
        self.project = Project(root=self.project.root, config=evolve(self.project.config, site=config.model_dump()))
        self.release: ReleaseDir = tiny_release(tmp_path / "web")
        self.server = Folder(tmp_path / "server", path)
        self.published = 0
        for id, picture in zip(OLD, OLD_PICTURES, strict=True):
            page = self.server.root / "releases" / id / "vse" / "index.html"
            page.parent.mkdir(parents=True)
            page.write_text(f'<img src="/media/{picture}">')
            (self.server.root / "media" / picture).write_text(picture)
        self.server.link(self.server.root / "current", f"releases/{OLD[-1]}")

    def run(self, *, dry_run: bool = False) -> DeployOutput:
        def publish() -> None:
            self.published += 1

        return deploy(self.project, runner=self.server, dry_run=dry_run, make=lambda _: Made(self.release, 2, publish))


class During:
    """Does `what` once, before the first command with `words`."""

    def __init__(self, server: Folder, words: str, what: Callable[[], None]) -> None:
        self.server = server
        self.words = words
        self.what = what
        self.done = False

    def run(self, args: Sequence[str]) -> str:
        if not self.done and self.words in " ".join(args):
            self.done = True
            self.what()
        return self.server.run(args)


def deploy_by(deployment: Deployment, runner: Runner) -> DeployOutput:
    return deploy(
        deployment.project, runner=runner, dry_run=False, make=lambda _: Made(deployment.release, 0, lambda: None)
    )


def lock_of(deployment: Deployment) -> Path:
    return deployment.server.root / "deploy.lock"


def is_locked(deployment: Deployment) -> bool:
    return os.path.lexists(lock_of(deployment))  # the link leads nowhere
