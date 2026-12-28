"""Puts the website on the server (plan 6, task 20): build and check, upload, switch, verify, and only then write
into the book of releases what has been published.

The project is locked for the whole way, so that no build takes the release or its pictures away, and the server from
the first upload to the last cleaning, so that no other deployment does."""

import contextlib
from collections.abc import Callable
from typing import NamedTuple

from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.site.bundle import locked_web
from rodokmen.site.interrupts import Interrupted, Interrupts, signals_raised
from rodokmen.site.model import Edition
from rodokmen.site.release import WEB_FOLDER, ReleaseDir, edition_paths
from rodokmen.site.server import Runner, Server


class Made(NamedTuple):
    """A release that passed the check."""

    release: ReleaseDir
    news: int
    publish: Callable[[], None]
    """Writes what the release has into the book, once it is out."""
    withheld: frozenset[str] = frozenset()  # names of pictures that must not stay on the server


class DeployOutput(Output):
    release: str
    url: str
    uploaded: int  # files of the release; pictures that were there already are counted too
    news: int
    dry_run: bool = False
    removed: tuple[str, ...] = ()  # old releases
    warning: str | None = None

    def as_text(self) -> str:
        if self.dry_run:
            return f"Vydání {self.release} je v pořádku, nahrálo by se {self.uploaded} souborů na {self.url}."
        lines = [f"Web {self.url} má vydání {self.release} ({self.uploaded} souborů, novinek {self.news})."]
        lines.append("Do gitu patří i kniha vydání data/site_releases.json, podle ní příště vzniknou novinky.")
        if self.removed:
            lines.append(f"Smazaná stará vydání: {', '.join(self.removed)}")
        if self.warning:
            lines.append(self.warning)
        return "\n".join(lines)


def deploy(project: Project, *, runner: Runner, dry_run: bool, make: Callable[[Project], Made]) -> DeployOutput:
    """`make` builds and checks the release; with `dry_run` that is all that happens."""
    config = project.config.site.deploy if project.config.site is not None else None
    if config is None:
        raise RodokmenError(
            "missing_deploy", "V nastavení chybí, kam web nasadit.",
            'přidej do rodokmen.toml: [site.deploy], host = "root@server", url = "https://…"',
        )  # fmt: skip
    server = Server(config, runner)
    try:
        with signals_raised() as interrupts, locked_web(project.root / WEB_FOLDER):
            if not dry_run:
                server.check()
            made = make(project)
            release = made.release
            out = DeployOutput(
                release=release.id, url=str(config.url), uploaded=_count(release), news=made.news, dry_run=dry_run
            )  # fmt: skip
            return out if dry_run else _locked(server, made, out, interrupts)
    except Interrupted as exc:
        raise RodokmenError(
            "deploy_interrupted", f"Nasazení přerušil signál {exc}.",
            "pusť rodokmen web deploy znovu; co je venku, ukáže web",
        ) from exc  # fmt: skip


def _locked(server: Server, made: Made, out: DeployOutput, interrupts: Interrupts) -> DeployOutput:
    """`_put_out` while no other deployment may touch the server."""
    try:
        server.lock()  # inside: a signal may come when the lock is there and nobody here knows it yet
        out = _put_out(server, made, out, interrupts)
    finally:
        interrupts.quiet()
        left = server.unlock()
    if left is None:
        return out
    return evolve(out, warning=" ".join(filter(None, (out.warning, left))))


def _put_out(server: Server, made: Made, out: DeployOutput, interrupts: Interrupts) -> DeployOutput:
    release = made.release
    server.send_media(release)
    before = server.current()
    server.send_release(release, before)
    try:
        server.switch(f"releases/{release.id}")
        server.check_closed(release)
    except BaseException as exc:  # also Ctrl+C: nobody has seen yet that the new one is closed
        interrupts.quiet()
        _take_back(server, before, exc)
        with contextlib.suppress(RodokmenError):  # else failed releases would push the good ones out of the last three
            server.discard(release)
        raise
    try:
        made.publish()
    except (RodokmenError, OSError) as exc:
        return evolve(out, warning=f"Web je venku, ale kniha vydání se nezapsala, novinky se posunou: {exc}")
    try:
        return evolve(out, removed=server.clean(made.withheld))
    except RodokmenError as exc:  # the website is out all the same
        return evolve(out, warning=f"Stará vydání se nepodařilo uklidit: {exc.message}")


def _take_back(server: Server, before: str | None, why: BaseException) -> None:
    try:
        server.back_to(before)
    except BaseException as exc:  # whatever stopped it, an unverified release may be out
        raise RodokmenError(
            "deploy_stuck",
            f"Nasazení selhalo ({_said(why)}) a vrátit předchozí vydání se nepodařilo: {_said(exc)}",
            f"na webu může být neověřené vydání; na serveru hned nasměruj current na {before or 'nic (smaž ho)'}",
        ) from why


def _said(exc: BaseException) -> str:
    if isinstance(exc, RodokmenError):
        return exc.message
    return "přerušeno z klávesnice" if isinstance(exc, KeyboardInterrupt) else str(exc) or type(exc).__name__


def _count(release: ReleaseDir) -> int:
    folders = (*(release.edition(e) for e in Edition), release.confidential)
    return sum(len(edition_paths(folder)) for folder in folders) + len(release.prepared)
