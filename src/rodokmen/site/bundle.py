"""Makes a release (plan 6, task 18): both editions built aside, checked, and only then moved among the releases."""

import contextlib
import os
import re
import shutil
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from typing import Final, NamedTuple

from pydantic import TypeAdapter

from rodokmen.errors import RodokmenError
from rodokmen.locks import lock, unlock
from rodokmen.project import Project
from rodokmen.site.astro import LANDSCAPE, build_editions
from rodokmen.site.build import Builds
from rodokmen.site.confidential import ConfidentialPart
from rodokmen.site.gate import check_release
from rodokmen.site.leaks import withheld_names
from rodokmen.site.model import Edition, SiteProblem
from rodokmen.site.personal import AccountPerson
from rodokmen.site.release import (
    ACCOUNTS,
    CONFIDENTIAL,
    CONFIDENTIAL_FILES,
    KEPT,
    MEDIA_NAME,
    PERSONAL,
    WEB_FOLDER,
    ReleaseDir,
    edition_paths,
    is_release_id,
    manifest_name,
    media_folder,
    point_to,
    shown_media,
)

type Check = Callable[[ReleaseDir], tuple[SiteProblem, ...]]
_LOCK: Final = "build.lock"
_HELD: Final = set[Path]()  # folders this process has locked
_UNFINISHED: Final = re.compile(rf"\.(?:{MEDIA_NAME.pattern})\.[0-9a-f]{{32}}\.tmp")  # left by `media._write`


class Unfit(Exception):
    """Findings that stop the release."""

    def __init__(self, problems: tuple[SiteProblem, ...], review: tuple[SiteProblem, ...] = ()) -> None:
        super().__init__("; ".join(f"{p.entity}: {p.message}" for p in problems))
        self.problems = problems
        self.review = review


class EditionContent(NamedTuple):
    data: str  # JSON of `SiteData`
    personal: Mapping[str, str]  # JSON of the personal files by `os-…` and `vychozi`


class Content(NamedTuple):
    editions: Mapping[Edition, EditionContent]
    accounts: str  # osoby.json
    media: frozenset[str]  # names of the files prepared in `media_folder`
    confidential: ConfidentialPart | None = None


class Bundled(NamedTuple):
    release: ReleaseDir
    review: tuple[SiteProblem, ...]  # what the check let through, for somebody to look at


_FINDER_TRIES: Final = 3


def bundle(project: Project, builds: Builds) -> Bundled:
    """The release of what was composed; `Unfit` when there is anything to stop it, before the build or after it."""
    if builds.problems:
        raise Unfit(builds.problems)
    editions = {
        e: EditionContent(b.data.model_dump_json(), {who: p.model_dump_json() for who, p in b.personal.items()})
        for e, b in builds.editions.items()
        if b.data is not None
    }
    full = builds.editions[Edition.VSE]
    accounts = TypeAdapter(tuple[AccountPerson, ...]).dump_json(full.accounts).decode()

    review: list[SiteProblem] = []

    def check(made: ReleaseDir) -> tuple[SiteProblem, ...]:
        excused = {edition: b.excused for edition, b in builds.editions.items()}
        namesakes = builds.editions[Edition.PREHLED].namesakes
        verdict = check_release(made, project, builds.watch, builds.exceptions, excused, namesakes)
        for _ in range(_FINDER_TRIES):
            if not verdict.problems or not drop_finder_files(made.path):
                break  # what was found is not of Finder
            verdict = check_release(made, project, builds.watch, builds.exceptions, excused, namesakes)
        review.extend(verdict.review)
        if verdict.problems:
            raise Unfit(verdict.problems, verdict.review)
        return ()

    for name in withheld_names(project):  # shown once and withheld since; an older release loses the picture
        (media_folder(project.root) / name).unlink(missing_ok=True)
    content = Content(editions, accounts, full.media, builds.confidential)
    made = make_release(project.root, builds.release, content, check)
    return Bundled(made, tuple(review))


def make_release(root: Path, release: str, content: Content, check: Check) -> ReleaseDir:
    """The release `release` among the finished ones. Findings of `check` raise `Unfit` and leave nothing there."""
    web = root / WEB_FOLDER
    target = web / "releases" / release
    if target.exists():
        raise RodokmenError("release_exists", f"Vydání {release} už existuje.", "pusť příkaz za chvíli znovu")
    with locked_web(web):
        aside = web / "build"
        shutil.rmtree(aside, ignore_errors=True)
        try:
            made = _compose(web, aside / release, content, root / LANDSCAPE)
            if problems := check(made):
                raise Unfit(problems)
            target.parent.mkdir(exist_ok=True)
            os.rename(made.path, target)
            point_to(web, release)
            _forget_old(target.parent)
            _forget_media(web)
            _forget_confidential(web, content.confidential)
        finally:
            shutil.rmtree(aside, ignore_errors=True)  # the data of the living are in it too
            shutil.rmtree(web / "dist", ignore_errors=True)
            shutil.rmtree(web / "site" / "node_modules" / ".cache", ignore_errors=True)  # and in what Astro keeps
    return made._replace(path=target)


def _forget_old(releases: Path) -> None:
    """As on the server, only the last ones stay, and only the last one with the confidential part."""
    made = sorted((p for p in releases.iterdir() if is_release_id(p.name)), reverse=True)
    for old in made[1:KEPT]:
        shutil.rmtree(old / CONFIDENTIAL, ignore_errors=True)
    for old in made[KEPT:]:
        shutil.rmtree(old, ignore_errors=True)


def _forget_media(web: Path) -> None:
    """Pictures that no release kept here shows; what this program did not make stays."""
    releases = (p for p in (web / "releases").iterdir() if is_release_id(p.name))
    used = {name for release in releases for name in shown_media(release / Edition.VSE.value)}
    for file in (web / "media").glob("*"):
        made = MEDIA_NAME.fullmatch(file.name) or _UNFINISHED.fullmatch(file.name)
        if made and file.name not in used:
            with contextlib.suppress(OSError):  # the release is made all the same
                file.unlink()


def _forget_confidential(web: Path, part: ConfidentialPart | None) -> None:
    """Prepared pictures that the last release does not have."""
    for file in (web / CONFIDENTIAL).glob("*"):
        if part is None or file.name not in part.files:
            with contextlib.suppress(OSError):
                file.unlink()


def drop_finder_files(folder: Path) -> bool:
    """Whether there were any. An open window of Finder leaves `.DS_Store` in any folder at any time, also while the
    release is being checked, and the check refuses a file it does not know."""
    seen = list(folder.rglob(".DS_Store"))
    for file in seen:
        file.unlink(missing_ok=True)
    return bool(seen)


def _compose(web: Path, folder: Path, content: Content, landscape: Path) -> ReleaseDir:
    folder.mkdir(parents=True)
    data: dict[Edition, Path] = {}
    for edition, of in content.editions.items():
        data[edition] = folder.parent / f"{edition.value}.json"
        data[edition].write_text(of.data, encoding="utf-8", newline="\n")
    for edition, built in build_editions(web, data, landscape).items():
        drop_finder_files(built)
        shutil.move(built, folder / edition.value)
        personal = folder / PERSONAL / edition.value
        personal.mkdir(parents=True)
        for name, text in content.editions[edition].personal.items():
            (personal / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
        paths = "".join(f"{p}\n" for p in edition_paths(folder / edition.value))
        (folder / manifest_name(edition)).write_text(paths, encoding="utf-8", newline="\n")
    (folder / PERSONAL / ACCOUNTS).write_text(content.accounts, encoding="utf-8", newline="\n")
    made = ReleaseDir(folder, web / "media", content.media)
    if content.confidential is not None:
        _compose_confidential(made.confidential, content.confidential, web / CONFIDENTIAL)
    return made


def _compose_confidential(folder: Path, part: ConfidentialPart, prepared: Path) -> None:
    for name, page in part.pages.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(page, encoding="utf-8", newline="\n")
    (folder / CONFIDENTIAL_FILES).mkdir()
    for name in part.files:
        shutil.copyfile(prepared / name, folder / CONFIDENTIAL_FILES / name)


@contextlib.contextmanager
def locked_web(web: Path) -> Generator[None]:
    """Nobody else builds or deploys meanwhile. A deployment holds it around its build, so one process may take it
    again."""
    web.mkdir(parents=True, exist_ok=True)
    held = web.resolve()
    if held in _HELD:
        yield
        return
    with (web / _LOCK).open("a") as file:
        try:
            lock(file.fileno(), timeout_s=0)
        except BlockingIOError:
            raise RodokmenError(
                "build_running", "Web právě sestavuje nebo nasazuje jiný proces.", "počkej, až skončí, a zkus to znovu"
            ) from None
        _HELD.add(held)
        try:
            yield
        finally:
            _HELD.discard(held)
            unlock(file.fileno())
