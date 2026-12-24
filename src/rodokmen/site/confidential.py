"""The confidential part of the website: a page for everybody living and for the dead with something confidential.

It is a small website of its own, plain HTML without scripts, that only the login service hands out. The data of the
two editions know nothing of it: it is composed apart, from a `SiteContext` that hides only `privacy`, and what those
editions already show is taken from a second one. An edition cannot let out what it never had.
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from html import escape
from pathlib import PurePosixPath
from typing import Final, NamedTuple

from rodokmen.labels import czech
from rodokmen.model.common import MediaFile
from rodokmen.model.conclusions import Couple
from rodokmen.model.enums import Certainty, MediaKind, Restriction
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import MediaId, PersonId, RecordId
from rodokmen.model.sources import Record
from rodokmen.queries.facts import name_text
from rodokmen.rules.name_forms import fold
from rodokmen.site.context import SiteContext, date_text
from rodokmen.site.fact_rows import fact_rows
from rodokmen.site.media import MediaProblems, prepare_media
from rodokmen.site.model import FactRow, Html, MediaView, OtherValue, SiteProblem
from rodokmen.site.release import CONFIDENTIAL, CONFIDENTIAL_FILES, confidential_folder
from rodokmen.site.texts import captioned, to_html, to_inline

ADDRESS: Final = f"/{CONFIDENTIAL}/"
FILES: Final = f"{ADDRESS}{CONFIDENTIAL_FILES}/"
_STYLE: Final = "/ucet-web/styl.css"  # of the server's own pages: the policy there allows no style in the page
_LINK: Final = re.compile(r'<a href="(?P<to>[^"]*)">(?P<text>.*?)</a>')
_RECORD: Final = re.compile(r"/zapis/(ci-\d+)/")


class ConfidentialPart(NamedTuple):
    pages: Mapping[str, str]  # HTML by the path in the folder
    files: frozenset[str]  # names of the files in `confidential_folder`
    problems: tuple[SiteProblem, ...]  # any of them stops the release
    review: tuple[SiteProblem, ...]


class _Row(NamedTuple):
    label: str
    said: tuple[Html, ...]  # the best value first


class _Card(NamedTuple):
    person: PersonId
    rows: tuple[_Row, ...]
    notes: tuple[Note, ...]
    files: tuple[MediaId, ...]

    @property
    def has_something(self) -> bool:
        return bool(self.rows or self.notes or self.files)


def confidential_part(ctx: SiteContext, full: SiteContext) -> ConfidentialPart:
    """`ctx` is made with `confidential`, `full` is the full edition over the same state of the database."""
    assert ctx.confidential and full.full and not full.confidential
    cards = [card for id in ctx.persons if (card := _card(ctx, full, id)) is not None]
    stories = [(a, files) for a in ctx.articles.values() if (files := ctx.media(copies_of(ctx, a)))]
    copies = [id for _, files in stories for id in files]
    shown = dict.fromkeys((*(id for card in cards for id in card.files), *copies))
    views: dict[MediaId, MediaView] = {}
    problems: tuple[SiteProblem, ...] = ()
    try:
        files = [ctx.store.get_as(MediaFile, id) for id in shown]
        made = prepare_media(ctx.project, files, confidential_folder(ctx.project.root), confidential=FILES)
        views = {view.id: view for view in captioned(ctx, made)}
    except MediaProblems as exc:
        problems = exc.problems
    pages = {f"osoba/{card.person}/index.html": _person_page(ctx, full, card, views) for card in cards}
    return ConfidentialPart(
        pages={"index.html": _list_page(ctx, cards, _stories(ctx, stories, views)), **pages},
        files=frozenset(PurePosixPath(u).name for v in views.values() for u in (v.url, v.thumb) if u is not None),
        problems=problems,
        review=tuple(_unused(ctx, full, cards, copies)),
    )


# ---------------------------------------------------------------- what is confidential


def _card(ctx: SiteContext, full: SiteContext, person: PersonId) -> _Card | None:
    """Everything about somebody living; of the dead only what the full edition leaves out."""
    living = ctx.is_living(person)
    open_facts = {f.id for f in full.facts(person)}
    facts = [f for f in ctx.facts(person) if living or f.id not in open_facts]
    rows = [_row(row) for row in fact_rows(ctx, person, facts)]
    if living:
        rows += [row for couple in ctx.couples if person in couple.partners for row in _weddings(ctx, couple, person)]
    open_notes = {n.id for n in full.notes}
    notes = tuple(n for n in ctx.notes if person in n.about and (living or n.id not in open_notes))
    card = _Card(person, tuple(rows), notes, _files(ctx, full, person))
    return card if living or card.has_something else None


def _files(ctx: SiteContext, full: SiteContext, person: PersonId) -> tuple[MediaId, ...]:
    """At the person and in their records; what the full edition shows is not here once more."""
    records = (ctx.records.get(p.record) for p in ctx.personas_of.get(person, ()))
    ids = [*ctx.persons[person].media, *(id for r in records if r is not None for id in r.media)]
    return tuple(dict.fromkeys(id for id in ctx.media(ids) if id not in full.published))


def copies_of(ctx: SiteContext, article: Article) -> tuple[MediaId, ...]:
    """The confidential documents in the records a story cites: what somebody else wrote, in case it vanishes."""
    records = (ctx.store.get_as(Record, id) for id in article.sources if isinstance(id, RecordId))
    files = (ctx.store.get_as(MediaFile, id) for r in records if r.id not in ctx.restricted.records for id in r.media)
    return tuple(dict.fromkeys(
        f.id for f in files
        if f.publish and f.kind is MediaKind.DOCUMENT and f.restriction is Restriction.CONFIDENTIAL
    ))  # fmt: skip


def _unused(
    ctx: SiteContext, full: SiteContext, cards: Sequence[_Card], copies: Iterable[MediaId]
) -> Iterator[SiteProblem]:
    shown = {str(id) for card in cards for id in (*card.files, *(n.id for n in card.notes))}
    shown |= {str(id) for id in copies}
    open_ones = {str(id) for id in (*full.published, *(n.id for n in full.notes))}
    for id in (*ctx.published, *(n.id for n in ctx.notes)):
        if str(id) not in shown and str(id) not in open_ones:
            yield SiteProblem(
                rule="confidential_unused", entity=id, field="",
                message="Důvěrný soubor či poznámka není u žádné osoby ani příběhu, takže ani v důvěrné části nebude.",
                hint="přidej ho k osobě",
            )  # fmt: skip


# ---------------------------------------------------------------- facts


def _row(row: FactRow) -> _Row:
    return _Row(row.label, tuple(map(_said, (row, *row.others))))


def _said(value: FactRow | OtherValue) -> Html:
    said = "; ".join(x for x in (_plain(", ".join(x for x in (value.date, value.place) if x)), value.text) if x)
    sources = dict.fromkeys(f"{s.label}: {s.detail}" if s.detail else s.label for s in value.sources)
    from_where = f' <span class="vedlejsi">({_plain("; ".join(sources))})</span>' if sources else ""
    return f"{said or 'bez údajů'}{from_where}"


def _weddings(ctx: SiteContext, couple: Couple, person: PersonId) -> Iterator[_Row]:
    other = next((p for p in couple.partners if p != person), None)
    partner = ctx.name(other) if other is not None else name_text(couple.partner_name) if couple.partner_name else ""
    for event in couple.events:
        if event.certainty is Certainty.DISPROVED:
            continue
        text = to_inline(ctx, event.description, entity=couple.id, field="events.description")
        when = ", ".join(x for x in (partner, date_text(event.date), ctx.place_text(event.place)) if x)
        yield _Row(czech(event.kind).capitalize(), ("; ".join(x for x in (_plain(when), text) if x),))


# ---------------------------------------------------------------- pages


def _stories(
    ctx: SiteContext, stories: Sequence[tuple[Article, tuple[MediaId, ...]]], views: Mapping[MediaId, MediaView]
) -> Html:
    told = "".join(
        f'<p>K příběhu <a href="/pribehy/#{a.id}">{_plain(a.title)}</a>:</p>'
        + "".join(_figure(views[id]) for id in files if id in views)
        for a, files in stories
    )
    why = "<p>Cizí texty, ze kterých příběhy čerpají, uložené pro případ, že z webu zmizí. Jen pro nás.</p>"
    return f"<h2>Kopie článků</h2>{why}{told}" if told else ""


def _list_page(ctx: SiteContext, cards: Sequence[_Card], stories: Html) -> Html:
    def people(title: str, found: Iterable[_Card]) -> Html:
        rows = "".join(
            f'<li><a href="{_address(c.person)}">{_plain(ctx.name(c.person))}</a> '
            f'<span class="vedlejsi">{_plain(_how_much(ctx, c))}</span></li>'
            for c in sorted(found, key=lambda c: fold(ctx.name(c.person)))
        )
        return f"<h2>{title}</h2><ul>{rows}</ul>" if rows else ""

    living = [c for c in cards if ctx.is_living(c.person)]
    return _page("Důvěrné", (
        "<p>Podrobnosti, které na rodinném webu nejsou. Vidí je jen ten, komu to správce povolil. "
        "Prosím, neposílej je dál.</p>"
        + stories
        + people("Žijící", (c for c in living if c.has_something))
        + people("Zemřelí", (c for c in cards if c not in living))
        + people("Žijící, o kterých tu zatím nic není", (c for c in living if not c.has_something))
    ))  # fmt: skip


def _how_much(ctx: SiteContext, card: _Card) -> str:
    counts = (("údaje", len(card.rows)), ("poznámky", len(card.notes)), ("soubory", len(card.files)))
    said = ", ".join(f"{what}: {n}" for what, n in counts if n)
    return " · ".join(x for x in (ctx.years(card.person), said) if x)


def _person_page(ctx: SiteContext, full: SiteContext, card: _Card, views: Mapping[MediaId, MediaView]) -> Html:
    rows = "".join(f"<dt>{_plain(r.label)}</dt>" + "".join(f"<dd>{said}</dd>" for said in r.said) for r in card.rows)
    notes = "".join(
        f'<div class="karta">{to_html(ctx, n.text, entity=n.id, field="text")}</div>' for n in card.notes
    )  # fmt: skip
    files = "".join(_figure(views[id]) for id in card.files if id in views)
    years = ctx.years(card.person)
    parts = (
        f"<p>{_plain(years)}</p>" if years else "",
        f"<h2>Údaje</h2><dl>{rows}</dl>" if rows else "",
        f"<h2>Poznámky</h2>{notes}" if notes else "",
        f"<h2>Fotky a dokumenty</h2>{files}" if files else "",
        "" if rows or notes or files else "<p>Zatím tu nic není.</p>",
        f'<p><a href="/osoba/{card.person}/">Karta na rodinném webu</a></p>',
    )
    return _page(ctx.name(card.person), _links_inside(full, "".join(parts)))


def _figure(view: MediaView) -> Html:
    caption = _plain(view.caption) or "bez popisku"
    if view.thumb is None:
        return f'<p><a href="{view.url}">{caption}</a> <span class="vedlejsi">(PDF ke stažení)</span></p>'
    picture = f'<img src="{view.thumb}" width="100%" alt="{escape(view.caption)}">'
    return f'<figure class="karta"><a href="{view.url}">{picture}</a><figcaption>{caption}</figcaption></figure>'


def _page(title: str, main: Html) -> Html:
    return (
        '<!doctype html>\n<html lang="cs"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex, nofollow">'
        f'<title>{_plain(title)}</title><link rel="stylesheet" href="{_STYLE}"></head><body>'
        f'<header class="hlavicka"><a class="znacka" href="/">Rodinný web</a><a href="{ADDRESS}">Důvěrné</a></header>'
        f'<main class="siroka duverne"><h1>{_plain(title)}</h1>{main}</main></body></html>\n'
    )


def _links_inside(full: SiteContext, html: Html) -> Html:
    """Nothing here leads out of the website: the address of a link stays as a text. A record the full edition does not
    show has no page."""

    def link(m: re.Match[str]) -> str:
        to, text = m["to"], m["text"]
        if not to.startswith("/"):
            return f"{text} ({to})"
        record = _RECORD.fullmatch(to)
        return text if record is not None and not full.has_record_page(RecordId(record[1])) else m[0]

    return _LINK.sub(link, html)


def _address(person: PersonId) -> str:
    return f"{ADDRESS}osoba/{person}/"


def _plain(text: str) -> Html:
    return escape(text, quote=False)
