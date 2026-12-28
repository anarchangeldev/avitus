"""The website's folder on the server, changed over ssh and rsync (plan 6, task 20; interface 1).

A release is uploaded beside the others and only a finished one is made current, in one step; whatever fails before
that leaves the old website as it was, and what fails right after it is taken back. One deployment at a time does that:
`deploy.lock` is a link that leads nowhere and says who took it and when. It appears with that in one step, so a
deployment can always tell its own lock from another one. Commands are lists of arguments: what goes through a remote
shell is quoted here and nowhere else."""

import getpass
import platform
import re
import secrets
import shlex
import subprocess
import tempfile
from collections.abc import Collection, Iterable, Iterator, Sequence
from datetime import UTC, datetime
from itertools import batched
from pathlib import PurePosixPath
from typing import Final, Protocol
from urllib.parse import quote

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.model.config import DeployConfig
from rodokmen.site.model import Edition
from rodokmen.site.release import (
    ACCOUNTS,
    CONFIDENTIAL,
    CONFIDENTIAL_FILES,
    KEPT,
    MEDIA_NAME,
    PERSONAL,
    ReleaseDir,
    edition_paths,
    is_release_id,
    manifest_name,
)
from rodokmen.system import SYSTEM

GROUP: Final = "rodokmen"  # of the login service, which alone reads the personal files and the confidential part
SAMPLE: Final = 20
_SSH: Final = ("ssh", "-o", "BatchMode=yes")
_TIMEOUT_S: Final = 1800
_TAIL: Final = 800
_SAFE: Final = re.compile(r"[A-Za-z0-9_./-]+")
_PUBLIC: Final = "u=rwX,go=rX"
_PRIVATE: Final = "u=rwX,g=rX,o="
_AS_PUBLIC: Final = "--chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r"
_AS_ROOT: Final = "--chmod=Du=rwx,Dgo=,Fu=rw,Fgo="
_TAKEN: Final = "%Y%m%dT%H%M%SZ"


class CommandFailed(RodokmenError):
    def __init__(self, args: Sequence[str], status: int, said: str) -> None:
        super().__init__("command_failed", f"{args[0]} skončil s chybou {status}: {said[-_TAIL:].strip()}")
        self.status = status


class Runner(Protocol):
    def run(self, args: Sequence[str]) -> str:
        """The output of a command on this computer; `CommandFailed` when it fails."""
        ...


class Commands:
    """The real one."""

    def run(self, args: Sequence[str]) -> str:
        try:
            done = subprocess.run(
                args, capture_output=True, encoding="utf-8", errors="replace", timeout=_TIMEOUT_S, check=False,
                # else Ctrl+C would end also the ssh that is taking the release back
                start_new_session=True, creationflags=SYSTEM.new_group,
            )  # fmt: skip
        except FileNotFoundError as exc:
            raise RodokmenError("command_missing", f"Na tomhle počítači chybí {args[0]}.", "nainstaluj ho") from exc
        except subprocess.TimeoutExpired as exc:
            raise CommandFailed(args, 124, f"nedoběhl ani za {_TIMEOUT_S} s") from exc
        if done.returncode != 0:
            raise CommandFailed(args, done.returncode, done.stderr or done.stdout)
        return done.stdout


class Server:
    def __init__(self, config: DeployConfig, runner: Runner) -> None:
        self._config = config
        self._runner = runner
        self._root = PurePosixPath(config.path)
        self._releases = self._root / "releases"
        self._media = self._root / "media"
        self._current = self._root / "current"
        self._lock = self._root / "deploy.lock"
        who = re.sub(r"[^A-Za-z0-9@.-]", "-", f"{getpass.getuser()}@{platform.node()}")
        self._mine = f"{who}_{clock.now().astimezone(UTC).strftime(_TAKEN)}_{secrets.token_hex(4)}"

    def _on(self, *args: str | PurePosixPath) -> str:
        """On the server. ssh hands one string to a shell there, so every argument is quoted."""
        return self._runner.run([*_SSH, self._config.host, shlex.join(map(str, args))])

    # ------------------------------------------------------------ before anything is sent

    def check(self) -> None:
        """The folders and the group are there: they are made with the server, not here."""
        try:
            self._on("true")
        except CommandFailed as exc:
            raise RodokmenError(
                "server_unreachable", f"Na server {self._config.host} se nejde přihlásit: {exc.message}",
                "zkontroluj [site.deploy] host a zkus ssh ručně",
            ) from exc  # fmt: skip
        for folder in (self._root, self._releases, self._media):
            self._wants(f"složka {folder}", "test", "-d", folder)
        self._wants(f"skupina {GROUP}", "getent", "group", GROUP)

    def _wants(self, what: str, *args: str | PurePosixPath) -> None:
        try:
            self._on(*args)
        except CommandFailed as exc:
            raise RodokmenError(
                "missing_target", f"Na serveru chybí {what}. Nic se nenahrálo.",
                "nejdřív nasaď server s novým webem (nix-config), ten ji založí, a pak pusť rodokmen web deploy znovu",
            ) from exc  # fmt: skip

    # ------------------------------------------------------------ one deployment at a time

    def lock(self) -> None:
        """`deploy_locked` when somebody has it; a lock left behind is released only by hand. The caller calls
        `unlock` also when this fails."""
        try:
            self._on("ln", "-sT", "--", self._mine, self._lock)
        except CommandFailed as exc:
            try:
                taken = self._lock_owner()
            except CommandFailed:
                raise exc from None
            if taken is None or taken == self._mine:  # no lock, or ours and only the answer got lost
                raise
            raise RodokmenError(
                "deploy_locked", f"Na serveru už probíhá jiné nasazení, zámek vzal {_holder(taken)}.",
                f"počkej, až skončí. Když už neběží (spadlo), uvolni zámek: {self._release_by_hand()}",
            ) from exc  # fmt: skip

    def _lock_owner(self) -> str | None:
        """None when there is no lock; what is no link of ours is a lock of nobody known."""
        try:
            return self._on("readlink", "--", self._lock).strip()
        except CommandFailed as exc:
            if exc.status != 1:
                raise
        try:
            self._on("test", "-e", self._lock)
        except CommandFailed as exc:
            if exc.status != 1:
                raise
            return None
        return ""

    def unlock(self) -> str | None:
        """Only our own lock. A warning when it stayed; the deployment has ended one way or the other."""
        try:
            taken = self._lock_owner()
            if taken == self._mine:
                self._on("rm", "-r", "--", self._lock)
        except RodokmenError as exc:
            return f"Zámek nasazení na serveru zůstal ({exc.message}), uvolni ho: {self._release_by_hand()}"
        return None

    def _release_by_hand(self) -> str:
        return shlex.join(["ssh", self._config.host, shlex.join(["rm", "-r", "--", str(self._lock)])])

    # ------------------------------------------------------------ upload

    def send_media(self, release: ReleaseDir) -> None:
        """Only what is not there yet: a name says what is in the file."""
        if not release.prepared:
            return
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt") as names:
            names.writelines(f"{name}\n" for name in sorted(release.prepared))
            names.flush()
            self._rsync(
                _AS_PUBLIC, ["--ignore-existing", f"--files-from={names.name}", f"{release.media}/"], self._media
            )
        self._on("chmod", "-R", _PUBLIC, self._media)

    def send_release(self, release: ReleaseDir, running: str | None) -> None:
        """Only what differs from the `running` one (what `current` says), and goes on where a failed upload ended.
        Nobody but root can look into it before the rights are set."""
        aside = self._releases / f"{release.id}.tmp"
        self._open_aside(aside)
        # a copy, not --link-dest: the rights set below would change also in the running release
        live = PurePosixPath(running or "").name
        known = [f"--copy-dest=../{live}"] if is_release_id(live) else []
        # by content: every build writes all files anew
        self._rsync(_AS_ROOT, ["--checksum", "--delete", *known, f"{release.path}/"], aside)
        public = [aside / e.value for e in Edition]
        private = [aside / PERSONAL, *(aside / manifest_name(e) for e in Edition)]
        if release.confidential.is_dir():
            private.append(aside / CONFIDENTIAL)
        self._on("chown", "-R", "root:root", "--", *public)
        self._on("chown", "-R", f"root:{GROUP}", "--", *private)
        self._on("chmod", "-R", _PUBLIC, "--", *public)
        self._on("chmod", "-R", _PRIVATE, "--", *private)
        self._on("chmod", "0755", "--", aside)
        self._on("mv", "-T", "--", aside, self._releases / release.id)

    def _open_aside(self, aside: PurePosixPath) -> None:
        names = self._on("ls", "-1", "--", self._releases).split()
        left = [n for n in names if n.endswith(".tmp") and is_release_id(n.removesuffix(".tmp"))]
        if not left:
            self._on("mkdir", "-m", "0700", "--", aside)
            return
        last = aside if aside.name in left else self._releases / max(left)
        self._on("chmod", "0700", "--", last)  # it may have failed after the rights were set
        if last != aside:
            self._on("mv", "-T", "--", last, aside)

    def _rsync(self, mode: str, args: list[str], target: PurePosixPath) -> None:
        remote = f"{target}/"
        if not _SAFE.fullmatch(remote) and not self._quotes_itself():
            remote = shlex.quote(remote)
        self._runner.run(["rsync", "-rt", mode, "-e", shlex.join(_SSH), *args, f"{self._config.host}:{remote}"])

    def _quotes_itself(self) -> bool:
        """rsync protects the remote path from the shell since 3.2.4; the older one and the one of macOS do not."""
        version = re.search(r"^rsync\s+version (\d+)\.(\d+)\.(\d+)", self._runner.run(["rsync", "--version"]), re.M)
        return version is not None and tuple(map(int, version.groups())) >= (3, 2, 4)

    # ------------------------------------------------------------ the switch

    def current(self) -> str | None:
        """What `current` points to; None before the first release."""
        try:
            return self._on("readlink", "--", self._current).strip() or None
        except CommandFailed as exc:
            if exc.status == 1:
                return None
            raise

    def switch(self, target: str) -> None:
        aside = self._root / "current.new"
        self._on("ln", "-sfn", "--", target, aside)
        self._on("mv", "-T", "--", aside, self._current)

    def back_to(self, before: str | None) -> None:
        if before is None:
            self._on("rm", "-f", "--", self._current)
        else:
            self.switch(before)

    def discard(self, release: ReleaseDir) -> None:
        """A release that must not be used, after `back_to`."""
        self._on("rm", "-rf", "--", self._releases / release.id)

    def check_closed(self, release: ReleaseDir) -> None:
        """Nobody gets in without a login: a sample of addresses, a picture and the names of the living."""
        open_ones = [f"{address} ({status})" for address in _sample(release)
                     if (status := self._status(address)) != "401"]  # fmt: skip
        if open_ones:
            raise RodokmenError(
                "deploy_open", f"Web bez přihlášení neodpověděl 401 na: {', '.join(open_ones[:5])}.",
                "zkontroluj přihlašování na serveru; dokud to neopravíš, web nenasazuj",
            )  # fmt: skip

    def _status(self, address: str) -> str:
        url = f"{str(self._config.url).rstrip('/')}{quote(address)}"
        ask = ["curl", "-q", "--silent", "--show-error", "--max-time", "20", "--output", "/dev/null"]
        return self._runner.run([*ask, "--write-out", "%{http_code}", "--", url]).strip()

    # ------------------------------------------------------------ what is no longer needed

    def clean(self, withheld: Collection[str] = ()) -> tuple[str, ...]:
        """Leave the last releases and their pictures; returns the releases removed. The confidential part stays only
        in the running one, and pictures of `withheld` files, shown once, in none."""
        names = self._on("ls", "-1", "--", self._releases).split()
        running = PurePosixPath(self.current() or "").name
        if older := [n for n in names if n != running and is_release_id(n.removesuffix(".tmp"))]:
            self._on("rm", "-rf", "--", *(self._releases / n / CONFIDENTIAL for n in older))
        there = self._on("ls", "-1", "--", self._media).split()
        self._forget(n for n in there if n in withheld)
        kept = {*sorted(filter(is_release_id, names), reverse=True)[:KEPT], running}
        gone = [n for n in names if n not in kept and is_release_id(n.removesuffix(".tmp"))]
        if gone:
            self._on("rm", "-rf", "--", *(self._releases / n for n in gone))
        self._clean_media([self._releases / n / Edition.VSE.value for n in names if n in kept])
        return tuple(n for n in gone if is_release_id(n))

    def _clean_media(self, editions: list[PurePosixPath]) -> None:
        shown = f"/media/{MEDIA_NAME.pattern}".replace("(?:", "(")  # POSIX
        try:
            found = self._on("grep", "-rhoE", "--", shown, *editions)
        except CommandFailed as exc:
            if exc.status == 1:
                return  # no picture in any release: rather leave them than delete all
            raise
        used = {line.rpartition("/")[2] for line in found.splitlines()}
        there = self._on("ls", "-1", "--", self._media).split()
        self._forget(n for n in there if MEDIA_NAME.fullmatch(n) and n not in used)

    def _forget(self, pictures: Iterable[str]) -> None:
        for names in batched(pictures, 200, strict=False):
            self._on("rm", "-f", "--", *(self._media / n for n in names))


def _holder(taken: str) -> str:
    who, _, when = taken.rpartition("_")[0].rpartition("_")
    try:
        at = clock.local(datetime.strptime(when, _TAKEN).replace(tzinfo=UTC))
    except ValueError:
        return "neznámo kdo a kdy"
    return f"{who} {at.day}. {at.month}. {at.year} v {at:%H:%M}"


def _sample(release: ReleaseDir) -> Iterator[str]:
    addresses = (release.path / manifest_name(Edition.VSE)).read_text(encoding="utf-8").splitlines()
    yield "/"
    yield from _spread(addresses, SAMPLE)
    yield from (f"/media/{name}" for name in sorted(release.prepared)[:1])
    yield f"/{PERSONAL}/{ACCOUNTS}"
    if release.confidential.is_dir():
        pages = [p.removesuffix("index.html") for p in edition_paths(release.confidential)]
        yield f"/{CONFIDENTIAL}/"
        for folder in ("/osoba/", f"/{CONFIDENTIAL_FILES}/"):
            yield from (f"/{CONFIDENTIAL}{p}" for p in _spread([p for p in pages if p.startswith(folder)], SAMPLE // 4))


def _spread(items: Sequence[str], count: int) -> Iterable[str]:
    """`count` of them, evenly."""
    step = max(1, len(items) / count)
    return dict.fromkeys(items[int(i * step)] for i in range(min(count, len(items))))
