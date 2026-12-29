"""A research report as professionals hand it to a client: what was asked, what is known and from where, why, what was
gone through (also in vain) and what remains. It only puts together what the database says."""

import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from enum import StrEnum
from html import escape

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import AttributeFact, Couple, EventFact, NameFact, ParentChild
from rodokmen.model.dates import YearRange
from rodokmen.model.enums import Certainty, FactKind, LeadState, PathState, ReasoningState
from rodokmen.model.ids import (
    EntityId,
    FactId,
    LeadId,
    PersonId,
    PlaceId,
    ReasoningId,
    RecordId,
    RelationshipId,
    SearchId,
    SourceId,
)
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import Coverage, Lead, Reasoning, Search
from rodokmen.model.sources import Record, Source
from rodokmen.model.text import mark_targets, replace_marks
from rodokmen.model.values import PlaceRef
from rodokmen.project import Project
from rodokmen.queries.citation import cite, source_text
from rodokmen.queries.facts import AnyFact, conflicts, display_name, life_years
from rodokmen.queries.lineage import numbered_ancestors, preferred_parents
from rodokmen.queries.person import marriage_of
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import fact_line, when_where
from rodokmen.rules.integrity import id_key
from rodokmen.rules.living_names import NameWatch
from rodokmen.rules.privacy import LivingLimits, is_withheld, limits_of, named_partner_may_live
from rodokmen.rules.warnings.base import each
from rodokmen.storage.store import Store

_LIVING = "žijící osoba"
_LEFT_OUT = "(vynecháno, text mluví o někom, kdo může žít)"
_BARE_IDS = re.compile(r"\s*\([a-z]{2}-\d{4,}(?:, [a-z]{2}-\d{4,})*\)")  # „Jan Novák (os-0001)“ means nothing outside
_OPEN = (LeadState.NEW, LeadState.IN_PROGRESS)


class BlockKind(StrEnum):
    TITLE = "title"
    SECTION = "section"
    PART = "part"
    TEXT = "text"
    ITEMS = "items"
    NUMBERED = "numbered"


class Block(Frozen):
    kind: BlockKind
    lines: tuple[str, ...]


class Report(Frozen):
    title: str
    blocks: tuple[Block, ...]
    searches: int
    citations: int
    left_out: int  # texts and weddings of somebody who may be living

    def as_markdown(self) -> str:
        marks = {BlockKind.TITLE: "# ", BlockKind.SECTION: "## ", BlockKind.PART: "### ", BlockKind.TEXT: ""}
        parts: list[str] = []
        for block in self.blocks:
            if block.kind is BlockKind.ITEMS:
                parts.append("\n".join(f"- {line}" for line in block.lines))
            elif block.kind is BlockKind.NUMBERED:
                parts.append("\n".join(f"{n}. {line}" for n, line in enumerate(block.lines, start=1)))
            else:
                parts += [f"{marks[block.kind]}{line}" for line in block.lines]
        return "\n\n".join(parts) + "\n"

    def as_html(self) -> str:
        tags = {BlockKind.TITLE: "h1", BlockKind.SECTION: "h2", BlockKind.PART: "h3", BlockKind.TEXT: "p"}
        body: list[str] = []
        for block in self.blocks:
            if block.kind in (BlockKind.ITEMS, BlockKind.NUMBERED):
                tag = "ul" if block.kind is BlockKind.ITEMS else "ol"
                items = "".join(f"<li>{escape(line)}</li>\n" for line in block.lines)
                body.append(f"<{tag}>\n{items}</{tag}>")
            else:
                tag = tags[block.kind]
                body += [f"<{tag}>{escape(line)}</{tag}>" for line in block.lines]
        return _PAGE.format(title=escape(self.title), body="\n".join(body))


_PAGE = """<!DOCTYPE html>
<html lang="cs">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body {{ font: 1.05rem/1.55 Georgia, serif; max-width: 46rem; margin: 2.5rem auto; padding: 0 1rem; color: #222; }}
h1, h2, h3 {{ line-height: 1.25; break-after: avoid; }}
h2 {{ margin-top: 2rem; border-bottom: 1px solid #bbb; }}
li {{ margin: .35rem 0; overflow-wrap: anywhere; }}
@media print {{ body {{ margin: 0; max-width: none; font-size: 11pt; }} }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def report(store: Store, project: Project, about: PersonId | SearchId, *, branch: bool, living: bool) -> Report:
    """About a person, with `branch` about all their known ancestors too, or about one search."""
    writer = _Writer(store, NameWatch.of(store, project.config), limits_of(project.config), living=living)
    if isinstance(about, SearchId):
        if branch:
            raise RodokmenError("usage", "--branch patří k osobě, ne k hledání.")
        return writer.of_search(store.get_as(Search, about))
    people = [p for p, _ in numbered_ancestors(store, about)] if branch else [about]
    if writer.hidden(about):
        raise RodokmenError(
            "living", f"{about} může žít, zpráva o živém člověku nevznikne sama.", "s jeho souhlasem přidej --living"
        )
    return writer.of_people(about, [p for p in people if not writer.hidden(p)], branch=branch)


class _Writer:
    def __init__(self, store: Store, watch: NameWatch, limits: LivingLimits, *, living: bool) -> None:
        self._store = store
        self._watch = watch
        self._limits = limits
        self._living = living
        self._cited: dict[RecordId, int] = {}  # the numbers of the sources, in the order they are first used
        self._left_out = 0
        self._parents_of = preferred_parents(store)
        self._blocks: list[Block] = []

    def hidden(self, person: PersonId) -> bool:
        return not self._living and person in self._watch.private

    def of_people(self, who: PersonId, people: Sequence[PersonId], *, branch: bool) -> Report:
        searches = _searches(self._store, people)
        title = f"Zpráva o výzkumu: {self._name(who)}" + (" a předci" if branch else "")
        self._start(title, [s.goal for s in searches])
        self._section("Co je zjištěné")
        for person in people:
            self._add(BlockKind.PART, [self._name(person)])
            self._items(self._known(person), "O téhle osobě zatím není zapsaný žádný údaj.")
        self._items_of("Jak se k tomu došlo", self._reasons(people))
        self._items_of("Rozpory", [line for p in people for line in self._conflicts(p)])
        self._gone_through(searches)
        self._items_of("Co zbývá", self._next(people))
        return self._finish(title, searches)

    def of_search(self, search: Search) -> Report:
        title = f"Zpráva o hledání: {self._text(search.goal)}"
        self._start(title, [search.scope or search.goal])
        self._gone_through([search])
        records = [self._store.get_as(Record, r) for r in search.records]
        self._items_of("Nalezené zápisy", [f"{self._text(r.summary)} {self._cite(r.id)}".strip() for r in records])
        return self._finish(title, [search])

    # ------------------------------------------------------------ parts

    def _start(self, title: str, goals: Iterable[str]) -> None:
        self._add(BlockKind.TITLE, [title])
        self._section("Zadání")
        self._items(dict.fromkeys(self._text(g) for g in goals), "Žádné hledání k tomu není zapsané.")

    def _known(self, person: PersonId) -> list[str]:
        lines: list[str] = []
        for fact in sorted(self._facts(person), key=_when):
            if fact.kind is not FactKind.NAME:  # the heading says it
                line = fact_line(self._store, fact)
                text = f"{label(line.kind).capitalize()}: {self._checked(line.text)} ({label(line.certainty)})"
                lines.append(f"{text}{self._evidence(fact.evidence)}")
        return [*lines, *self._parents(person), *self._weddings(person)]

    def _facts(self, person: PersonId) -> list[AnyFact]:
        """Those that hold; what is confidential stays out even with `--living`."""
        rows = self._store.conn.execute("select distinct id from fact where person = ?", (person,)).fetchall()
        found = (self._store.get(FactId(str(id))) for (id,) in rows)
        return [
            f
            for f in found
            if isinstance(f, NameFact | EventFact | AttributeFact)
            and not is_withheld(f)
            and f.certainty is not Certainty.DISPROVED
        ]

    def _parents(self, person: PersonId) -> list[str]:
        lines: list[str] = []
        for parent in self._parents_of.get(person, ()):
            link = self._store.get_as(ParentChild, RelationshipId(parent.id))
            lines.append(f"Rodič: {self._name(link.parent)} ({label(link.certainty)}){self._evidence(link.evidence)}")
        return lines

    def _weddings(self, person: PersonId) -> list[str]:
        lines: list[str] = []
        for couple in each(self._store, EntityKind.COUPLE, Couple):
            if person not in couple.partners or (wedding := marriage_of(couple)) is None:
                continue
            partner = next((p for p in couple.partners if p != person), None)
            whom = f" s: {self._name(partner)}" if partner else ""
            if self._is_of_the_living(couple):  # neither the source: its title may say the day
                self._left_out += 1
                lines.append(f"Sňatek{whom} {_LEFT_OUT}")
                continue
            when = when_where(self._store, wedding.date, wedding.place)
            text = f"Sňatek{whom}{f', {when}' if when else ''} ({label(wedding.certainty)})"
            lines.append(f"{text}{self._evidence(wedding.evidence)}")
        return lines

    def _is_of_the_living(self, couple: Couple) -> bool:
        """The wedding is a detail of a partner who may live, also of one we know only by the name."""
        if any(self.hidden(p) for p in couple.partners):
            return True
        return not self._living and named_partner_may_live(self._store, couple, self._limits)

    def _reasons(self, people: Sequence[PersonId]) -> list[str]:
        ids = _about(self._store, people, EntityKind.REASONING)
        found = [self._store.get_as(Reasoning, ReasoningId(i)) for i in ids]
        return [
            f"{label(r.kind).capitalize()}: {self._text(r.text)}{self._evidence(r.supports)}"
            for r in found
            if r.state is ReasoningState.VALID
        ]

    def _conflicts(self, person: PersonId) -> list[str]:
        lines: list[str] = []
        for conflict in conflicts(self._store, person):
            facts = [f for f in self._facts(person) if f.id in conflict.facts]
            values = " × ".join(
                f"{self._checked(fact_line(self._store, f).text)}{self._evidence(f.evidence)}" for f in facts
            )
            if len(facts) > 1:
                lines.append(f"{self._name(person)}, {label(conflict.kind)}: {values}")
        return lines

    def _gone_through(self, searches: Sequence[Search]) -> None:
        self._section("Co se prošlo, i bez výsledku")
        if not searches:
            self._add(BlockKind.TEXT, ["Žádné hledání není zapsané."])
        for search in searches:
            result = label(search.result) if search.result else "ještě běží"
            started = search.started.date() if isinstance(search.started, datetime) else search.started
            self._add(BlockKind.PART, [f"{self._text(search.goal)}: {result}"])
            lines = [f"Zahájeno {started.day}. {started.month}. {started.year}"]
            lines += [self._coverage(c) for c in search.coverage]
            lines += [f"Také: {self._checked(o.name)}" for o in search.other_sources]
            lines += [f"Závěr: {self._text(search.finding)}"] if search.finding else []
            lines += [f"Jak dál: {self._text(search.next_step)}"] if search.next_step else []
            self._add(BlockKind.ITEMS, lines)

    def _coverage(self, seen: Coverage) -> str:
        source = self._store.get_as(Source, seen.source)
        parts = [self._checked(source_text(self._store, source))]
        parts += [_years(seen.years)] if seen.years else []
        parts += [f"snímky {seen.frames}"] if seen.frames else []
        parts += [f"hledáno: {self._text(seen.searched_for)}"] if seen.searched_for else []
        parts.append(label(seen.thoroughness))
        ends = [e for e in (seen.first_entry, seen.last_entry) if e]
        parts += [f"od „{self._checked(ends[0])}“ do „{self._checked(ends[-1])}“"] if len(ends) == 2 else []
        return ", ".join(parts) + (f". {self._text(seen.note)}" if seen.note else "")

    def _next(self, people: Sequence[PersonId]) -> list[str]:
        leads = [self._store.get_as(Lead, LeadId(i)) for i in _about(self._store, people, EntityKind.LEAD)]
        return [
            f"{self._text(lead.title)}: {self._text(path.text)}"
            for lead in leads
            if lead.state in _OPEN
            for path in lead.paths
            if path.state is PathState.OPEN
        ]

    def _finish(self, title: str, searches: Sequence[Search]) -> Report:
        if self._cited:
            self._section("Prameny")
            numbered = [self._checked(cite(self._store, self._store.get_as(Record, r))) for r in self._cited]
            self._add(BlockKind.NUMBERED, numbered)
        return Report(
            title=title,
            blocks=tuple(self._blocks),
            searches=len(searches),
            citations=len(self._cited),
            left_out=self._left_out,
        )

    # ------------------------------------------------------------ texts

    def _name(self, person: PersonId) -> str:
        if self.hidden(person):
            return _LIVING
        years = life_years(self._store, person)
        return f"{display_name(self._store, person)}{f' ({years})' if years else ''}"

    def _text(self, text: str | None) -> str:
        """A text somebody wrote, on one line and with names in place of the marks."""
        if text is None:
            return ""
        if not self._living and any(id in self._watch.private for id in mark_targets(text)):
            self._left_out += 1
            return _LEFT_OUT
        return self._checked(replace_marks(text, self._mark))

    def _checked(self, text: str) -> str:
        if not self._living and self._watch.find(text):
            self._left_out += 1
            return _LEFT_OUT
        return " ".join(_BARE_IDS.sub("", text).split())

    def _mark(self, id: EntityId, own: str | None, form: str | None) -> str:
        if own is not None:
            return own
        current = resolve_id(self._store, id).id
        match current:
            case PersonId():
                return life_years(self._store, current) if form else display_name(self._store, current)
            case RecordId():
                return self._cite(current)
            case SourceId():
                return self._store.get_as(Source, current).title
            case PlaceId():
                return when_where(self._store, None, PlaceRef(place=current))
            case _:
                return str(current)

    def _evidence(self, evidence: Iterable[object]) -> str:
        records = dict.fromkeys(e.record for e in evidence if isinstance(e, EvidenceRef))
        return "".join(f" {self._cite(r)}" for r in records)

    def _cite(self, record: RecordId) -> str:
        return f"[{self._cited.setdefault(record, len(self._cited) + 1)}]"

    # ------------------------------------------------------------ blocks

    def _add(self, kind: BlockKind, lines: Iterable[str]) -> None:
        self._blocks.append(Block(kind=kind, lines=tuple(lines)))

    def _section(self, title: str) -> None:
        self._add(BlockKind.SECTION, [title])

    def _items(self, lines: Iterable[str], otherwise: str) -> None:
        kept = tuple(line for line in lines if line)
        self._add(BlockKind.ITEMS if kept else BlockKind.TEXT, kept or [otherwise])

    def _items_of(self, title: str, lines: Sequence[str]) -> None:
        """A section that is left out when there is nothing to say."""
        if lines:
            self._section(title)
            self._add(BlockKind.ITEMS, lines)


def _searches(store: Store, people: Iterable[PersonId]) -> list[Search]:
    wanted = set(people)
    found = [s for s in each(store, EntityKind.SEARCH, Search) if not wanted.isdisjoint(s.persons)]
    return sorted(found, key=lambda s: (s.started.date() if isinstance(s.started, datetime) else s.started, s.id))


def _about(store: Store, people: Iterable[PersonId], kind: EntityKind) -> list[str]:
    """What has any of the people in `about`, each once."""
    query = """select distinct r.src from ref r join entity e on e.id = r.src
               where r.dst = ? and e.kind = ? and r.field like 'about.%'"""
    return sorted({str(row[0]) for p in people for row in store.conn.execute(query, (p, kind)).fetchall()}, key=id_key)


def _years(years: YearRange) -> str:
    return str(years.start) if years.start == years.end else f"{years.start}–{years.end}"


def _when(fact: AnyFact) -> tuple[date, int]:
    """In the order of a life; what has no date comes last."""
    value = None if isinstance(fact, NameFact) else fact.value.date
    bounds = value.bounds() if value is not None else None
    return (bounds.earliest if bounds is not None and bounds.earliest else date.max, fact.id.number)
