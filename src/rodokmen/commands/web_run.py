"""What the commands of `rodokmen web` do (plan 6, tasks 18–20); `commands.web` loads it only when one is run."""

from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from rodokmen import clock
from rodokmen.commands.check import BUDGET, VIOLATIONS_EXIT, run_check_integrity
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.output import Output
from rodokmen.project import Project, load_project
from rodokmen.queries.views import DEFAULT_LIMIT, Clipped, clip
from rodokmen.site.build import Builds, build_both
from rodokmen.site.bundle import Unfit, bundle, locked_web
from rodokmen.site.context import SiteContext
from rodokmen.site.contributions import ContributionsOutput, import_contributions
from rodokmen.site.deploy import DeployOutput, Made, deploy
from rodokmen.site.leaks import withheld_names
from rodokmen.site.model import Edition, SiteProblem
from rodokmen.site.news import advance
from rodokmen.site.no_longer_living import after_release, no_longer_living
from rodokmen.site.preview import DEFAULT_PORT, Site, Viewer, serve
from rodokmen.site.release import WEB_FOLDER, ReleaseDir, current, opened, release_id
from rodokmen.site.server import Runner
from rodokmen.storage.lists import read_ledger, write_ledger
from rodokmen.storage.store import Store


class WebOutput(Output):
    release: str | None = None  # None: nothing was built
    path: str | None = None
    pages: dict[str, int]  # persons by the edition
    problems: dict[str, int]  # by rule; any of them stops the release
    items: Clipped[SiteProblem]
    review: Clipped[SiteProblem]  # to be read by somebody; stops nothing

    def status_code(self) -> int:
        return VIOLATIONS_EXIT if self.problems else 0

    def as_text(self) -> str:
        lines = [f"Vydání {self.release}: {self.path}"] if self.release else []
        if self.problems:
            counts = ", ".join(f"{rule} {n}×" for rule, n in self.problems.items())
            lines += [f"Web tak nejde vydat. Nálezy: {counts}", *map(_line, self.items.items)]
        else:
            lines.append(f"Žádný nález. Osob: {', '.join(f'{e} {n}' for e, n in self.pages.items())}.")
        if self.items.more:
            lines.append(f"… a další nálezy: {self.items.more} (--detail)")
        if self.review.items or self.review.more:
            lines += ["K přečtení, vydání to nebrání:", *map(_line, self.review.items)]
        if self.review.more:
            lines.append(f"… a další k přečtení: {self.review.more} (--detail)")
        return "\n".join(lines)


class PreviewOutput(Output):
    url: str
    release: str
    path: str  # of the release
    web: str  # the folder laid out as on the server, for the real login service
    level: Edition
    person: str | None

    def as_text(self) -> str:
        return f"Náhled vydání {self.release} ({self.level.value}): {self.url}\nUkončíš ho Ctrl+C."


def _line(found: SiteProblem) -> str:
    where = " ".join(x for x in (found.entity, found.field) if x)
    return f"- {found.rule} {where}: {found.message}" + (f" → {found.hint}" if found.hint else "")


def run_web_data(start: Path, *, detail: bool = False) -> WebOutput:
    return found_output(compose_now(load_project(start)), detail=detail)


def run_web_build(start: Path, *, detail: bool = False) -> WebOutput:
    project = load_project(start)
    with locked_web(project.root / WEB_FOLDER):  # composing makes the pictures that a deployment would remove
        builds = compose_now(project)
        try:
            release, review = bundle(project, builds)
        except Unfit as unfit:
            return found_output(builds, unfit.problems, review=unfit.review, detail=detail)
    return found_output(builds, release=release, review=review, detail=detail)


def run_web_deploy(start: Path, runner: Runner, *, dry_run: bool, detail: bool = False) -> DeployOutput | WebOutput:
    composed: list[Builds] = []

    def make(project: Project) -> Made:
        if not run_check_integrity(project.root).ok:
            raise RodokmenError("integrity", "Databáze porušuje integritu, web z ní nevznikne.",
                                "rodokmen check --integrity")  # fmt: skip
        builds = compose_now(project)
        composed.append(builds)
        release, _ = bundle(project, builds)
        full = builds.editions[Edition.VSE]
        assert full.data is not None

        def publish() -> None:
            ledger = advance(read_ledger(project.root), full.keys, builds.today)
            write_ledger(project.root, after_release(ledger, builds.watch.private))

        return Made(release, sum(n.date == builds.today for n in full.data.news), publish, withheld_names(project))

    try:
        return deploy(load_project(start), runner=runner, dry_run=dry_run, make=make)
    except Unfit as unfit:
        return found_output(composed[0], unfit.problems, review=unfit.review, detail=detail)


def run_web_contributions(start: Path, folder: Path | None = None) -> ContributionsOutput:
    if folder is not None and not (folder / "prispevky.jsonl").is_file():
        raise RodokmenError("no_contributions", f"Ve složce {folder} není prispevky.jsonl.", "zkontroluj cestu")
    return import_contributions(load_project(start), folder)


class AllowOutput(Output):
    allowed: tuple[str, ...]
    waiting: int  # items nobody decided on yet

    def as_text(self) -> str:
        left = f"Ještě čeká: {self.waiting} (rodokmen web data)." if self.waiting else "Nic dalšího nečeká."
        return f"Příští vydání uvolní: {', '.join(self.allowed)}. {left}"


def run_web_allow(start: Path, items: Sequence[str]) -> AllowOutput:
    """Write into the book of releases that these items of somebody who died may go out."""
    project = load_project(start)
    ledger = read_ledger(project.root)
    with Store.open(project) as store, store.read():
        ctx = SiteContext(store, project, Edition.VSE, clock.now().date())
        waiting = {item.id for item in no_longer_living(ctx, ledger).waiting}
    if unknown := [id for id in items if id not in waiting]:
        raise RodokmenError("not_waiting", f"Na rozhodnutí nečeká: {', '.join(unknown)}.", "rodokmen web data")
    chosen = tuple(dict.fromkeys(items))
    write_ledger(project.root, evolve(ledger, allowed=(*ledger.allowed, *chosen)))
    return AllowOutput(allowed=chosen, waiting=len(waiting) - len(chosen))


def compose_now(project: Project) -> Builds:
    now = clock.now()
    return build_both(project, release_id(now), now.date())


def found_output(
    builds: Builds,
    problems: Sequence[SiteProblem] | None = None,
    *,
    release: ReleaseDir | None = None,
    review: Sequence[SiteProblem] = (),
    detail: bool,
) -> WebOutput:
    """With the longest lists that keep `BUDGET`; everything with `detail`. `review` is of the finished release."""
    to_read = (*review, *builds.review)
    found = builds.problems if problems is None else tuple(problems)

    def output(limit: int | None) -> WebOutput:
        return WebOutput(
            release=release.id if release is not None else None,
            path=str(release.path) if release is not None else None,
            pages={e.value: len(b.data.persons) for e, b in builds.editions.items() if b.data is not None},
            problems=dict(Counter(p.rule for p in found)),
            items=clip(found, limit),
            review=clip(to_read, limit),
        )

    if detail:
        return output(None)
    outputs = [output(limit) for limit in range(DEFAULT_LIMIT, -1, -1)]
    fits = (o for o in outputs if max(len(o.model_dump_json()), len(o.as_text())) + 1 <= BUDGET)
    return next(fits, outputs[-1])


def open_preview(
    start: Path,
    level: Edition,
    person: str | None,
    port: int | None,
    *,
    folder: Path | None,
    admin: bool,
    service: bool,
    confidential: bool = False,
) -> tuple[PreviewOutput, Callable[[], None]]:  # fmt: skip
    """What to say, and what then serves until Ctrl+C."""
    release = opened(folder.resolve()) if folder is not None else current(load_project(start).root)
    server = serve(
        Site(release, Viewer(level, person, admin, confidential), service=service),
        DEFAULT_PORT if port is None else port,
    )
    shown = PreviewOutput(
        url=f"http://localhost:{server.server_port}/", release=release.id, path=str(release.path),
        web=str(release.path.parent.parent), level=level, person=person,
    )  # fmt: skip

    def wait() -> None:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()

    return shown, wait
