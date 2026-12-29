"""Where to go next: the open paths of the leads being worked on, split by who they wait for."""

from collections.abc import Mapping

from pydantic import Field

from rodokmen.labels import label
from rodokmen.model.base import Frozen
from rodokmen.model.enums import Effort, LeadState, PathMode, PathOwner, PathState
from rodokmen.model.ids import LeadId, PersonId
from rodokmen.model.research import Lead, ResearchPath
from rodokmen.output import Output
from rodokmen.project import Project
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.tips import SHOWN, PersonTip, tips_of, tips_on_line
from rodokmen.queries.views import Clipped, LeadRef, clip, lead_ref, marked_names, person_ref, with_names
from rodokmen.rules.integrity import id_key
from rodokmen.rules.warnings.base import find
from rodokmen.storage.store import Store

_STATES = (LeadState.IN_PROGRESS, LeadState.NEW)  # in this order
_EFFORTS = (Effort.SMALL, Effort.MEDIUM, Effort.LARGE, None)
_WAITING_OWNERS = (PathOwner.USER, PathOwner.FAMILY)
_WAITING_MODES = (PathMode.WRITTEN, PathMode.FAMILY)


class NextPath(Frozen):
    lead: LeadRef
    path_index: int  # position in `Lead.paths`
    text: str
    mode: PathMode
    effort: Effort | None
    target: str | None
    searches: int  # how many searches the path already has
    lead_searches: int = 0  # finished searches of the whole lead that are not among those of the path


class NextOutput(Output):
    ready: Clipped[NextPath]
    waiting: Clipped[NextPath]  # for the user or the family, or an answer to a letter
    tips: Clipped[PersonTip] = Clipped(items=())  # what no lead deals with yet
    names: dict[str, str] = Field(default={}, exclude=True)  # of the persons marked in the texts, only for the text

    def as_text(self) -> str:
        sections = (("Na řadě:", self.ready), ("Čeká na jiné:", self.waiting))
        blocks = [_section(title, lines, self.names) for title, lines in sections if lines.items or lines.more]
        if self.tips.items:
            blocks += ["Zatím bez stopy (založí ji rodokmen next --take OSOBA:TIP):", *map(_tip_text, self.tips.items)]
            blocks += [f"… a {self.tips.more} další (--detail)"] if self.tips.more else []
        return "\n".join(blocks) if blocks else "Žádné otevřené cesty."


def next_paths(store: Store, family: PersonId | None, limit: int | None) -> NextOutput:
    """Open paths of new and running leads (of one family when given): running leads first, then by priority
    (1 is the highest, none last), by effort, by lead and by the position of the path."""
    leads = (lead for lead in open_leads(store) if family in (None, lead.family))
    paths = sorted(  # stable: leads of one rank come in ID order and paths in their own
        (
            (lead, index, path)
            for lead in leads
            for index, path in enumerate(lead.paths)
            if path.state is PathState.OPEN
        ),
        key=lambda p: _order(p[0], p[2]),
    )
    finished = {str(r[0]) for r in store.conn.execute("select id from search where result is not null")}
    ready = [_line(store, *p, finished) for p in paths if not _waits(p[2])]
    waiting = [_line(store, *p, finished) for p in paths if _waits(p[2])]
    shown, others = clip(ready, limit), clip(waiting, limit)
    texts = (text for line in (*shown.items, *others.items) for text in (line.lead.title, line.text))
    return NextOutput(ready=shown, waiting=others, names=marked_names(store, texts))


def next_tips(store: Store, project: Project, person: PersonId | None, *, detail: bool) -> Clipped[PersonTip]:
    """Of the person, else the best one of every ancestor of the root person."""
    root = person or project.config.root_person
    if root is None:
        return Clipped(items=())
    who = resolve_id(store, root).id
    assert isinstance(who, PersonId)
    if person:
        found = [PersonTip(person=person_ref(store, who), tip=tip) for tip in tips_of(store, project, who)]
    else:
        found = tips_on_line(store, project, who)
    return clip(found, None if detail else SHOWN)


def open_leads(store: Store) -> list[Lead]:
    """New and running leads: running first, then by priority (1 is the highest, none last), then by ID. A lead
    whose file cannot be read is left out silently: `check` reports broken content, not a file made unreadable after
    it was indexed."""
    rows = store.conn.execute("select id from entity where kind = 'lead'")
    leads = (find(store, Lead, LeadId(i)) for i in sorted((str(r[0]) for r in rows), key=id_key))
    return sorted((lead for lead in leads if lead and lead.state in _STATES), key=_rank)


def _rank(lead: Lead) -> tuple[int, bool, int]:
    return (_STATES.index(lead.state), lead.priority is None, lead.priority or 0)


def _order(lead: Lead, path: ResearchPath) -> tuple[int, bool, int, int]:
    return (*_rank(lead), _EFFORTS.index(path.effort))


def _waits(path: ResearchPath) -> bool:
    return path.owner in _WAITING_OWNERS or path.mode in _WAITING_MODES


def _line(store: Store, lead: Lead, index: int, path: ResearchPath, finished: set[str]) -> NextPath:
    return NextPath(
        lead=lead_ref(store, lead.id),
        path_index=index,
        text=path.text,
        mode=path.mode,
        effort=path.effort,
        target=path.target,
        searches=len(path.searches),
        lead_searches=sum(s in finished and s not in path.searches for s in lead.searches),
    )


def _section(title: str, lines: Clipped[NextPath], names: Mapping[str, str]) -> str:
    out = [title, *(with_names(_text(line), names) for line in lines.items)]
    if lines.more:
        out.append(f"… a {lines.more} další (--detail)")
    return "\n".join(out)


def _tip_text(line: PersonTip) -> str:
    others = f"; může v ní být i {', '.join(f'{p.name} ({p.id})' for p in line.others)}" if line.others else ""
    return f"- {line.person.name} ({line.person.years}) {line.person.id}:{line.tip.as_text()}{others}"


def _text(line: NextPath) -> str:
    how = ", ".join(p for p in (label(line.mode), line.effort and label(line.effort)) if p)
    target = f" → {line.target}" if line.target else ""
    searches = f", hledání: {line.searches}" if line.searches else ""
    if line.lead_searches:
        searches += f", ukončená u stopy: {line.lead_searches}"
    return f"- {line.lead.id} {line.lead.title}: {line.text} ({how}{searches}){target}"
