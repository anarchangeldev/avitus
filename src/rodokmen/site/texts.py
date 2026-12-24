"""Free texts of the database as the website shows them, and the search in them for living people.

`to_html` and `to_inline` are the only places that make HTML; `plain` is for a text that goes out as it is. Each of
them searches the text (plan 6, decisions 5 and 6): what is found is a `SiteProblem`, which stops the release.
"""

import re
from collections.abc import Callable, Iterable
from html import escape, unescape
from typing import Final

from rodokmen.exchange.export.places import bounds_of, name_at
from rodokmen.labels import label
from rodokmen.model.base import evolve
from rodokmen.model.conclusions import AttributeFact, EventFact
from rodokmen.model.dates import GenDate, known_bounds
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import (
    ID_CLASSES,
    ArticleId,
    EntityId,
    PersonId,
    PlaceId,
    RecordId,
    RelationshipId,
    SourceId,
    SurnameId,
)
from rodokmen.model.kinds import kinds_for_prefix
from rodokmen.model.sources import Source
from rodokmen.model.text import replace_marks
from rodokmen.model.values import PlaceRef
from rodokmen.rules.living_names import Hit, LoneKind
from rodokmen.site.context import SiteContext, date_key, date_text
from rodokmen.site.exceptions import EXCEPTIONS_FILE, ExceptionRule, exception_block
from rodokmen.site.model import ANONYMOUS, Html, MediaView

ARCHIVE: Final = "archiv výzkumu"  # instead of a path on the disk

_BLOCKS: Final = re.compile(r"\n[^\S\n]*\n\s*")
_ITEM: Final = re.compile(r"[-–•] +")
_INLINE: Final = re.compile(
    r"\[(?P<label>[^\[\]\n]+)\]\((?P<url>https://[^\s()<>\"\ue000\ue001]+)\)"  # a mark there would be a link in a link
    r"|\*\*(?P<strong>(?=\S).+?(?<=\S))\*\*"
    r"|\*(?P<em>(?=[^\s*])[^*\n]*(?<=\S))\*"
)
_EMPTY_BRACKETS: Final = re.compile(r"[ \t]*\([ \t,;]*\)")  # what is left of „({os-0012:roky})“
_SLOT: Final = re.compile("\ue000(\\d+)\ue001")  # a mark while the text around it is being formatted
_BARE_ID: Final = re.compile(r"\b(?P<prefix>[a-z]{2})-[0-9]{4,}\b")
_PATH: Final = re.compile(
    r"(?<![\w/.:-])(?:(?:~|/Users|/home|/private|/tmp)/"
    r"|(?:vyzkum|dokumenty|soukrome|pracovni|vyrezy|zdroje|data|db|docs|tools|log)/(?=\w))[\w./-]*[\w/-]"
)
_OVERVIEW_PREFIXES: Final = frozenset(
    cls.prefix for cls in (PersonId, RelationshipId, SurnameId, ArticleId)
)  # the overview does not even mention the IDs of anything else

type _Mark = Callable[[EntityId, str | None, str | None], tuple[Html, str]]  # as HTML, and inside a link


def to_html(ctx: SiteContext, text: str | None, *, entity: str, field: str, recorded: GenDate | None = None,
            about: Iterable[PersonId] = ()) -> Html:  # fmt: skip
    """Paragraphs and lists. `recorded` is the date of the record the text is a transcript of; `about` are people the
    page names next to the text."""
    return _render(ctx, text, entity, field, recorded, about, inline=False)


def to_inline(ctx: SiteContext, text: str | None, *, entity: str, field: str, recorded: GenDate | None = None,
              about: Iterable[PersonId] = ()) -> Html:  # fmt: skip
    """A title or a short text: without paragraphs."""
    return _render(ctx, text, entity, field, recorded, about, inline=True)


def plain(ctx: SiteContext, text: str | None, *, entity: str, field: str, recorded: GenDate | None = None) -> str:
    """A text that is no HTML and has no marks, e.g. a title from an archive."""
    if not text:
        return ""
    check(ctx, text, entity=entity, field=field, recorded=recorded)
    return _PATH.sub(ARCHIVE, text)


def place(ctx: SiteContext, ref: PlaceRef | None, *, entity: str, field: str = "place") -> str:
    return plain(ctx, ctx.place_text(ref), entity=entity, field=field)


def check(ctx: SiteContext, text: str, *, entity: str, field: str, recorded: GenDate | None = None,
          about: Iterable[PersonId] = ()) -> None:  # fmt: skip
    """Search a text that goes out; each finding once, however many pages the text is on."""
    if not text or (entity, field, text) in ctx.checked:
        return
    ctx.checked.add((entity, field, text))
    _check_ids(ctx, text, entity, field)
    if recorded is not None and is_old(ctx, recorded) and not ctx.watch.has_recent_year(text):
        ctx.excused.add((entity, field, text))
        return  # nobody who is living can be in it

    def excused(rule: ExceptionRule) -> bool:
        return ctx.exceptions.allows(entity, field, rule.value, text)

    def hint(rule: ExceptionRule) -> str:
        return (
            f"dej místo jména značku {{os-…}}, nebo přidej do {EXCEPTIONS_FILE} výjimku s důvodem:\n"
            + exception_block(entity, field, rule.value, text)
        )

    is_namesake = excused(ExceptionRule.NAMESAKE)  # then the details are not of the living person either
    if not ctx.full:
        _check_lone_names(ctx, text, entity, field)
        hits = _named(ctx, text)
        sure = sorted({h.person for h in hits if not h.namesake})
        if sure:
            ctx.problem(
                "living_name",
                entity,
                field,
                f"Text jmenuje žijící osobu mimo značku ({', '.join(sure)}).",
                "dej místo jména značku {os-…}, nebo ho z textu vypusť",
            )
            return
        if hits and not is_namesake:
            people = ", ".join(sorted({h.person for h in hits}))
            message = f"Jméno v textu má zemřelý i žijící ({people})."
            ctx.problem(ExceptionRule.NAMESAKE.value, entity, field, message, hint(ExceptionRule.NAMESAKE))
            return
        if hits:
            ctx.excused.add((entity, field, text))
            ctx.namesakes.add((entity, field, text))
    _check_own_texts(ctx, text, entity, field)
    found = ctx.watch.details(text)
    found = ctx.watch.details(text, ctx.claims(text)) if found else found
    details = {h.person for h in found if not (h.namesake and is_namesake)}
    beside = {p for p in about if ctx.is_living(p)}
    if beside and ctx.watch.tells_outside_marks(text):
        details |= beside  # „Narodila se 1983?“ and under it „Týká se: Eva Nováková“
    if details and not excused(ExceptionRule.DETAIL):
        message = f"U žijící osoby ({', '.join(sorted(details))}) je v textu rok, den, e-mail nebo telefon."
        ctx.problem(ExceptionRule.DETAIL.value, entity, field, message, hint(ExceptionRule.DETAIL))
        return
    if found or details:
        ctx.excused.add((entity, field, text))
    _review_living(ctx, text, entity, field)


def _named(ctx: SiteContext, text: str) -> tuple[Hit, ...]:
    """The living in `text`, without the names that are of somebody born long ago."""
    hits = ctx.watch.find(text)
    return ctx.watch.find(text, ctx.claims(text)) if hits else hits


def _check_lone_names(ctx: SiteContext, text: str, entity: str, field: str, *, of_the_dead: bool = False) -> None:
    """`of_the_dead`: the text stands for somebody dead, so only what cannot be their name counts."""
    pieces = ctx.watch.alone(text)
    if relatives := [x.text for x in pieces if x.kind is LoneKind.RELATIVE]:
        ctx.problem(
            "given_name",
            entity,
            field,
            f"Křestní jméno po slově příbuzenství má jen žijící: {', '.join(relatives)}.",
            "vypusť jméno, nebo dej místo něj značku {os-…}",
        )
    if of_the_dead:
        return
    given = [x.text for x in pieces if x.kind in (LoneKind.GIVEN, LoneKind.SURNAME)]
    unknown = [x.text for x in pieces if x.kind is LoneKind.UNKNOWN]
    for what, names in (("Samotné jméno", given), ("Neznámé slovo u příjmení žijících", unknown)):
        if names:
            ctx.to_review(
                "lone_name",
                entity,
                field,
                f"{what}: {', '.join(names)}.",
                "přečti si text: je-li to žijící, vypusť jméno, nebo dej místo něj značku {os-…}",
            )


def _review_living(ctx: SiteContext, text: str, entity: str, field: str) -> None:
    """Nothing recognizes „je lékařka“; in the overview such a sentence is about „žijící osoba“."""
    people = {p for p in ctx.named_in(text) if ctx.is_living(p)}
    people |= {h.person for h in _named(ctx, text) if not h.namesake}
    if people:
        ctx.to_review(
            "living_text",
            entity,
            field,
            f"Text mluví o žijící osobě ({', '.join(sorted(people))}).",
            "přečti si ho: o žijících smí být na webu jen jméno a příbuzenství",
        )


def _check_own_texts(ctx: SiteContext, text: str, entity: str, field: str) -> None:
    """The text a mark shows is not searched with the text around it: „{os-0004|děda Evy Novákové}“."""

    def look(id: EntityId, own: str | None, form: str | None) -> str:
        now = ctx.now(id)
        if own is not None and not any(isinstance(p, PersonId) and ctx.is_living(p) for p in now):
            if not ctx.full:
                _check_lone_names(ctx, own, entity, field, of_the_dead=isinstance(id, PersonId))
            hits = _named(ctx, own)
            if not isinstance(id, PersonId) or any(not h.namesake for h in hits):  # else the mark says who it is
                check(ctx, own, entity=entity, field=field)
        return " "

    replace_marks(text, look)


def is_old(ctx: SiteContext, recorded: GenDate) -> bool:
    bounds = known_bounds(recorded)
    return bounds is not None and bounds.latest is not None and bounds.latest.year < ctx.config.privacy_born_from


def _check_ids(ctx: SiteContext, text: str, entity: str, field: str) -> None:
    """An ID written without a mark, of something this edition does not have."""
    for m in _BARE_ID.finditer(replace_marks(text, lambda _id, _own, _form: " ")):
        if m["prefix"] not in ID_CLASSES:
            continue
        foreign = m["prefix"] == PersonId.prefix and not ctx.has_card(PersonId(m[0]))
        if foreign or (not ctx.full and m["prefix"] not in _OVERVIEW_PREFIXES):
            hint = "napiš ho jako značku {…}, nebo ho z textu vypusť"
            ctx.problem("bare_id", entity, field, f"V textu je ID {m[0]}, které ve vydání nemá stránku.", hint)


# ---------------------------------------------------------------- HTML


def _render(ctx: SiteContext, text: str | None, entity: str, field: str, recorded: GenDate | None,
            about: Iterable[PersonId], *, inline: bool) -> Html:  # fmt: skip
    if not text:
        return ""
    key = (entity, field, text, inline)
    if key not in ctx.rendered:
        check(ctx, text, entity=entity, field=field, recorded=recorded, about=about)
        if _gives_dates(text):  # „{os-0012:roky}“ is of somebody dead, whoever else the sentence names
            ctx.excused.add((entity, field, text))
        ctx.rendered[key] = _format(_PATH.sub(ARCHIVE, _only_text(text)), _marks(ctx, entity, field), inline=inline)
    return ctx.rendered[key]


def _gives_dates(text: str) -> bool:
    forms: list[str] = []

    def look(_id: EntityId, _own: str | None, form: str | None) -> str:
        if form is not None:
            forms.append(form)
        return ""

    replace_marks(text, look)
    return bool(forms)


def _only_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\ue000", "").replace("\ue001", "")


def _format(text: str, mark: _Mark, *, inline: bool) -> Html:
    values: list[tuple[Html, str]] = []
    emptied = False

    def hold(id: EntityId, own: str | None, form: str | None) -> str:
        nonlocal emptied
        value = mark(id, own, form)
        if not value[0]:
            emptied = True
            return ""
        values.append(value)
        return f"\ue000{len(values) - 1}\ue001"

    held = replace_marks(text, hold)
    if emptied:
        held = _EMPTY_BRACKETS.sub("", held)
    blocks = [held.strip()] if inline else [b for b in _BLOCKS.split(held.strip("\n")) if b.strip()]
    out = "".join(map(_inline if inline else _block, blocks))
    return _SLOT.sub(lambda m: values[int(m[1])][0], _links_without_links(out, values))


def _links_without_links(html: Html, values: list[tuple[Html, str]]) -> Html:
    """A person named inside a link stays a word: a link must not hold another one."""
    inside = re.compile(r'(<a href="[^"]*">)(.*?)(</a>)')
    return inside.sub(lambda m: m[1] + _SLOT.sub(lambda s: values[int(s[1])][1], m[2]) + m[3], html)


def _block(block: str) -> Html:
    """A paragraph, then the list that may follow it. A line that starts no item goes on with the one before."""
    lines: list[str] = []
    items: list[list[str]] = []
    for line in block.split("\n"):
        if item := _ITEM.match(line):
            items.append([line[item.end() :]])
        else:
            (items[-1] if items else lines).append(line)
    paragraph = f"<p>{_lines(lines)}</p>" if any(x.strip() for x in lines) else ""
    return paragraph + (f"<ul>{''.join(f'<li>{_lines(i)}</li>' for i in items)}</ul>" if items else "")


def _lines(lines: list[str]) -> Html:
    """One text; two spaces at the end of a line break it, as in Markdown."""
    text = re.sub(r"(?<! ) ?\n *", " ", "\n".join(lines).strip())
    return re.sub(r" +\n *", "<br>", _inline(text))


def _inline(text: str) -> Html:
    out: list[str] = []
    at = 0
    for m in _INLINE.finditer(text):
        out.append(escape(text[at : m.start()], quote=False))
        if m["url"] is not None:
            out.append(f'<a href="{escape(m["url"])}">{escape(m["label"], quote=False)}</a>')
        else:
            tag = "strong" if m["strong"] is not None else "em"
            out.append(f"<{tag}>{_inline(m[tag])}</{tag}>")
        at = m.end()
    return "".join(out) + escape(text[at:], quote=False)


# ---------------------------------------------------------------- marks


def _marks(ctx: SiteContext, entity: str, field: str) -> _Mark:
    def mark(id: EntityId, own: str | None, form: str | None) -> tuple[Html, str]:
        now = ctx.now(id)
        if not now:
            ctx.problem("dead_mark", entity, field, f"Značka míří na {id}, které neexistuje.", "oprav značku")
            return "", ""
        living = next((p for p in now if isinstance(p, PersonId) and ctx.is_living(p)), None)
        if living is not None:
            if form is not None:
                return "", ""
            return _link(_href(ctx, living), ctx.name(living)) if ctx.full else (ANONYMOUS, ANONYMOUS)
        target = now[0]
        if form is not None:
            value = _form(ctx, target, form) if isinstance(target, PersonId) else ""
            return escape(value, quote=False), escape(value, quote=False)
        # one ID split into more leads nowhere: nobody knows which of them is meant
        return _link(_href(ctx, target) if len(now) == 1 else None, own or _name(ctx, target))

    return mark


def _link(href: str | None, name: str) -> tuple[Html, str]:
    text = escape(name, quote=False)
    return (f'<a href="{href}">{text}</a>' if href is not None else text), text


def _href(ctx: SiteContext, id: EntityId) -> str | None:
    """The page of the entity, or its place on one, when this edition has it (`href` in webapp/src/lib/format.ts)."""
    match id:
        case PersonId() if ctx.has_card(id):
            return f"/osoba/{id}/"
        case RelationshipId() if id in ctx.family_ids:
            return f"/rodina/{id}/"
        case SurnameId() if id in ctx.line_heads.values():
            return f"/rod/{id}/"
        case ArticleId() if id in ctx.articles:
            return f"/pribehy/#{id}"
        case RecordId() if ctx.has_record_page(id):
            return f"/zapis/{id}/"
        case _:
            return None


def _name(ctx: SiteContext, id: EntityId) -> str:
    """Of what a mark without its own text names; the title of a record or a source may name anybody."""
    match id:
        case PersonId():
            return ctx.name(id)
        case PlaceId():
            return ctx.place(id).current_name
        case SurnameId():
            return ctx.surnames[id].name
        case ArticleId() if id in ctx.articles:
            return ctx.articles[id].title
        case RecordId() if ctx.has_record_page(id) and not ctx.is_private_record(id) and ctx.records[id].title:
            return plain(ctx, ctx.records[id].title, entity=id, field="title")
        case SourceId() if ctx.full:
            return plain(ctx, ctx.store.get_as(Source, id).title, entity=id, field="title")
        case _:
            return label(kinds_for_prefix(id.prefix)[0])


def _form(ctx: SiteContext, id: PersonId, form: str) -> str:
    """`roky` „1840–1901“, `rok_narozeni`, `narozeni` and `umrti` (the date and place), `hodnost` (the last one)."""
    match form:
        case "roky":
            return ctx.years(id)
        case "rok_narozeni":
            fact = ctx.fact(id, FactKind.BIRTH)
            date = fact.value.date if isinstance(fact, EventFact) else None
            return str(date.start.year) if date is not None and date.start is not None else ""
        case "narozeni" | "umrti":
            fact = ctx.fact(id, FactKind.BIRTH if form == "narozeni" else FactKind.DEATH)
            return _when_where(ctx, fact) if isinstance(fact, EventFact) else ""
        case _:
            ranks = [f for f in ctx.facts(id) if isinstance(f, AttributeFact) and f.kind is FactKind.RANK]
            dated = [f for f in ranks if f.value.date is not None and f.value.date.start is not None]
            last = max(dated, key=lambda f: date_key(f.value.date)) if dated else next(iter(ranks), None)
            return last.value.text or "" if last is not None else ""


def _when_where(ctx: SiteContext, fact: EventFact) -> str:
    ref = fact.value.place
    where = ctx.place_name(ref)
    if ref is not None and ref.place is not None:
        where = name_at(ctx.place(ref.place), bounds_of(fact.value.date))
    return " ".join(x for x in (date_text(fact.value.date), where) if x)


def captioned(ctx: SiteContext, media: Iterable[MediaView]) -> tuple[MediaView, ...]:
    """The pictures of this edition with their captions as the website shows them; they are made elsewhere
    (`site.media`)."""
    return tuple(evolve(picture, caption=_caption(ctx, picture)) for picture in media)


def _caption(ctx: SiteContext, picture: MediaView) -> str:
    """It is also the `alt` of the picture, so a mark is only the name it stands for."""
    text, entity, field = picture.caption, picture.id, "caption"
    check(ctx, text, entity=entity, field=field, about=ctx.living_in_pictures.get(entity, ()))
    if _gives_dates(text):
        ctx.excused.add((entity, field, text))
    mark = _marks(ctx, entity, field)
    shown = replace_marks(_PATH.sub(ARCHIVE, _only_text(text)), lambda id, own, form: unescape(mark(id, own, form)[1]))
    shown = _EMPTY_BRACKETS.sub("", shown).strip() if shown != text else text
    ctx.rendered[entity, field, text, True] = escape(shown, quote=False)
    return shown


def excused_html(ctx: SiteContext) -> tuple[Html, ...]:
    """The texts with a name or a detail let through by an exception, their age or a mark with dates, as they are on the
    pages."""
    return _on_pages(ctx, ctx.excused)


def namesakes_html(ctx: SiteContext) -> tuple[Html, ...]:
    """The texts somebody read and wrote an exception for: the name in them is of a dead namesake."""
    return _on_pages(ctx, ctx.namesakes)


def _on_pages(ctx: SiteContext, texts: set[tuple[str, str, str]]) -> tuple[Html, ...]:
    formatted = (html for (*key, _), html in ctx.rendered.items() if tuple(key) in texts)
    return (*formatted, *(escape(_PATH.sub(ARCHIVE, text), quote=False) for _, _, text in texts))
