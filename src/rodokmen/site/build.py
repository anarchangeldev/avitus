"""Composes both editions of the website from the database (plan 6, task 18): the data, the personal files, and what
stops the release. No Node here."""

from collections.abc import Iterable, Iterator, Mapping
from datetime import date
from pathlib import Path
from typing import NamedTuple

from pydantic import ValidationError

from rodokmen.model.common import MediaFile
from rodokmen.model.ids import MediaId
from rodokmen.model.lists import Ledger
from rodokmen.project import Project
from rodokmen.rules.living_names import NameWatch
from rodokmen.site.confidential import ConfidentialPart, confidential_part
from rodokmen.site.context import SiteContext
from rodokmen.site.exceptions import Exceptions
from rodokmen.site.families import ancestor_slots, family_pages, line_pages
from rodokmen.site.home import articles, site_info, stats
from rodokmen.site.media import MediaProblems, prepare_media
from rodokmen.site.model import Edition, Html, MediaView, PersonPage, Research, SiteData, SiteInfo, SiteProblem
from rodokmen.site.news import news, release_keys
from rodokmen.site.no_longer_living import no_longer_living, problems_of, review_of
from rodokmen.site.people import person_pages
from rodokmen.site.personal import AccountPerson, PersonalFile, account_persons, personal_files
from rodokmen.site.places import map_events, map_places
from rodokmen.site.release import media_folder
from rodokmen.site.research import questions, research
from rodokmen.site.texts import captioned, excused_html, namesakes_html
from rodokmen.site.times import milestones
from rodokmen.site.tree import tree
from rodokmen.storage.lists import read_ledger
from rodokmen.storage.store import Store


class SiteBuild(NamedTuple):
    data: SiteData | None  # None when a problem did not let it be made
    personal: dict[str, PersonalFile]
    problems: tuple[SiteProblem, ...]
    review: tuple[SiteProblem, ...]  # to be read by somebody; stops nothing
    accounts: tuple[AccountPerson, ...]
    keys: tuple[str, ...]  # for the book of releases
    excused: tuple[Html, ...]  # texts the check of the release lets through
    namesakes: tuple[Html, ...]  # of them those where somebody confirmed that the name is of a dead namesake
    media: frozenset[str]  # names of the files in `media_folder`


class Builds(NamedTuple):
    """Both editions over one state of the database."""

    release: str
    today: date
    editions: Mapping[Edition, SiteBuild]
    watch: NameWatch
    exceptions: Exceptions
    confidential: ConfidentialPart | None = None  # None when the project does not want it
    late: tuple[SiteProblem, ...] = ()  # of those who stopped being living since the last release
    late_review: tuple[SiteProblem, ...] = ()

    @property
    def problems(self) -> tuple[SiteProblem, ...]:
        """Each once: most of them are in both editions."""
        apart = self.confidential.problems if self.confidential is not None else ()
        return tuple(dict.fromkeys((*(p for b in self.editions.values() for p in b.problems), *apart, *self.late)))

    @property
    def review(self) -> tuple[SiteProblem, ...]:
        apart = self.confidential.review if self.confidential is not None else ()
        return tuple(dict.fromkeys((*(p for b in self.editions.values() for p in b.review), *apart, *self.late_review)))


def build_site(project: Project, edition: Edition, release: str, today: date) -> SiteBuild:
    return _build_all(project, release, today, (edition,)).editions[edition]


def build_both(project: Project, release: str, today: date) -> Builds:
    return _build_all(project, release, today, tuple(Edition))


def _build_all(project: Project, release: str, today: date, editions: Iterable[Edition]) -> Builds:
    ledger = read_ledger(project.root)
    with Store.open(project) as store, store.read():
        contexts = {e: SiteContext(store, project, e, today) for e in editions}
        made = {e: _build(ctx, ledger, release) for e, ctx in contexts.items()}
        apart = None
        late, late_review = (), ()
        full = contexts.get(Edition.VSE)
        if full is not None:
            found = no_longer_living(full, ledger)
            late, late_review = problems_of(full, found), review_of(full, found)
        if full is not None and project.config.site is not None and project.config.site.confidential:
            apart = confidential_part(SiteContext(store, project, Edition.VSE, today, confidential=True), full)
    ctx = next(iter(contexts.values()))
    return Builds(release, today, made, ctx.watch, ctx.exceptions, apart, late, late_review)


def _build(ctx: SiteContext, ledger: Ledger, release: str) -> SiteBuild:
    parts = _Parts(site_info(ctx, ctx.published), person_pages(ctx), research(ctx))
    views, problems = _pictures(ctx, parts)
    views = captioned(ctx, views)
    _review_nameless(ctx)
    data = None
    try:
        data = _compose(ctx, ledger, release, views, parts)  # also without the pictures: it finds the other problems
    except ValidationError as exc:
        problems = problems or tuple(_refused(ctx.edition, str(e["msg"])) for e in exc.errors())
    names = (Path(url).name for m in views for url in (m.url, m.thumb) if url is not None)
    return SiteBuild(
        data=None if problems else data,
        personal=personal_files(ctx, release),
        problems=(*ctx.problems, *problems),
        review=tuple(ctx.review),
        accounts=account_persons(ctx),
        keys=release_keys(ctx),
        excused=excused_html(ctx),
        namesakes=namesakes_html(ctx),
        media=frozenset(names),
    )


def _review_nameless(ctx: SiteContext) -> None:
    """Whom no search of the texts can find: only a piece of their name is known, or nothing."""
    if ctx.watch.nameless:
        ctx.to_review(
            "nameless", "person", "name",
            f"Žijící bez celého jména, v textech je nejde spolehlivě hledat: {', '.join(ctx.watch.nameless)}.",
            "doplň jim jméno, nebo pohlídej, ať je žádný text neprozradí",
        )  # fmt: skip


class _Parts(NamedTuple):
    """Those that say which pictures are needed."""

    site: SiteInfo
    persons: tuple[PersonPage, ...]
    research: Research | None

    def media(self) -> Iterator[MediaId]:
        """In the order of the pages: a back stands after its front."""
        for person in self.persons:
            yield from person.media
        for record in self.research.records if self.research is not None else ():
            yield from record.media
        if self.site.intro_image is not None:
            yield self.site.intro_image


def _compose(
    ctx: SiteContext, ledger: Ledger, release: str, media: tuple[MediaView, ...], parts: _Parts
) -> SiteData:  # fmt: skip
    """The validator of `SiteData` raises when the edition says too much; findings in texts are in `ctx.problems`."""
    places = map_places(ctx)
    return SiteData(
        format=1,
        edition=ctx.edition,
        release=release,
        built=ctx.today,
        site=parts.site,
        persons=parts.persons,
        families=family_pages(ctx),
        lines=line_pages(ctx),
        ancestors=ancestor_slots(ctx, ctx.root),
        tree=tree(ctx),
        places=places,
        events=map_events(ctx, places),
        articles=articles(ctx),
        news=news(ctx, ledger),
        stats=stats(ctx),
        history=milestones(ctx.calendar),
        media=media,
        questions=questions(ctx),
        research=parts.research,
    )


def _refused(edition: Edition, message: str) -> SiteProblem:
    return SiteProblem(
        rule="edition", entity=edition.value, field="", message=message,
        hint="tohle data opravit neumí, je to chyba skládání webu: nahlas ji",
    )  # fmt: skip


# ---------------------------------------------------------------- pictures


def _pictures(ctx: SiteContext, parts: _Parts) -> tuple[tuple[MediaView, ...], tuple[SiteProblem, ...]]:
    """The files the pages show, prepared for them. One no page shows does not go out."""
    if not ctx.full:
        return (), ()
    shown = tuple(parts.media())
    for id in ctx.published:
        if ctx.is_elsewhere(ctx.store.get_as(MediaFile, id)):
            ctx.to_review(
                "media_elsewhere", id, "path",
                "Snímek je jen na jiném disku, takže na webu nebude.",
                "stav web na počítači, kde snímek je, nebo ho znovu ulož z odkazu v origin",
            )  # fmt: skip
        elif id not in shown:
            ctx.to_review(
                "media_unused", id, "publish",
                "Soubor je k zveřejnění, ale není u žádné osoby ani zápisu, takže na webu nebude.",
                "přidej ho k osobě nebo zápisu, nebo mu vypni publish",
            )  # fmt: skip
    try:
        files = [ctx.store.get_as(MediaFile, id) for id in shown]
        return prepare_media(ctx.project, files, media_folder(ctx.project.root)), ()
    except MediaProblems as exc:
        return (), exc.problems
