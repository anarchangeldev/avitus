"""The diff export: whom of the genealogy the file for an imported tree has, and in what form.

- New people are written as in every export.
- An anchor is a person of the tree that somebody new joins. It only gives back what the tree says (`AnchorWriter`), so
  that the program finds the original to merge it with. An anchor who may be living is „Žijící osoba“ like everywhere.
- With `with_changed` people of the tree with news are written in full, but under the name the tree has first. Only
  public ones: the others would bring nothing.

A family is written when somebody new is in it. What our research says about a couple, or about how a child belongs to
its parents, goes with it only when it is about somebody written in full. An anchor child is told only what holds for
its new parents.
"""

from collections.abc import Mapping, Set
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.exchange.export.data import ExportData
from rodokmen.exchange.export.diff import (
    CandidateParent,
    DiffClasses,
    candidate_parents,
    classify_diff,
    similar_personas,
    unlinked,
)
from rodokmen.exchange.export.events import EventWriter
from rodokmen.exchange.export.families import ExportFamily, FamilyExport, FamilyLink
from rodokmen.exchange.export.nodes import line, notes
from rodokmen.exchange.export.options import ExportOptions
from rodokmen.exchange.export.persons import name_value
from rodokmen.exchange.persona_life import persona_may_live
from rodokmen.exchange.persona_names import NO_NAME
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import Person
from rodokmen.model.dates import FIRST_YEAR, GenDate
from rodokmen.model.enums import DetailKind, FactKind, NameKind, Sex, SourceKind
from rodokmen.model.ids import PersonaId, PersonId, SourceId
from rodokmen.model.sources import Persona, Source
from rodokmen.model.values import DateDetail, PersonaDetail, PersonaName, PlaceDetail, PlaceRef, SexDetail
from rodokmen.queries.facts import best_fact, shown_name, years_text
from rodokmen.rules.privacy import LivingLimits
from rodokmen.storage.store import Store

OLD_DAYS: Final = 7  # an older import may miss people added to the tree since
_MERGE_IN_FTB: Final = " (Nástroje → Kontrola duplicit, nebo Osoba → Sloučit osoby)"
_DEATHS: Final = (DetailKind.DEATH_DATE, DetailKind.BURIAL_DATE)
_BIRTHS: Final = (DetailKind.BIRTH_DATE, DetailKind.BAPTISM_DATE)


@dataclass(frozen=True)
class DiffPlan:
    source: Source
    classes: DiffClasses
    persons: tuple[Person, ...]  # to export, in the order of the file
    full: Set[PersonId]  # new, and changed ones on request
    anchors: Mapping[PersonId, Persona]  # written only from the tree
    changed: Mapping[PersonId, Persona]  # in full, with the tree's name
    families: FamilyExport


class TreeEntry(Frozen):
    """A person of the tree for the report."""

    ref: str  # `@I…@`, or the ID of the persona when the record has none
    name: str | None  # with the year of birth; None = may be living
    ours: PersonId | None  # who is identified with it


class DiffExport(Frozen):
    """What the report about a diff export says."""

    source: SourceId
    imported: datetime | None  # the last import of the tree, by our clock
    classes: DiffClasses
    order: tuple[PersonId, ...]  # of the file; Family Tree Builder numbers the imported people by it
    changed: tuple[PersonId, ...]  # in the file in full
    names: Mapping[PersonId, str]  # with the years; who may be living is missing
    withheld: Set[PersonId]  # whose data this export leaves out
    tree: Mapping[PersonaId, TreeEntry]  # everyone `classes` names, if they exist
    nameless: tuple[PersonId, ...]  # anchors the tree has without a name
    families: tuple[ExportFamily, ...]
    unlinked: tuple[PersonId, ...]  # new people the file does not join to anybody of the tree
    candidates: tuple[CandidateParent, ...]  # not proved, with somebody new

    def ref(self, persona: PersonaId) -> str:
        return self.tree[persona].ref if persona in self.tree else persona


def plan_diff(store: Store, data: ExportData, export: FamilyExport, opts: ExportOptions) -> DiffPlan:
    """What of `data.persons` goes to the file; `export` are the families of them all."""
    assert opts.diff is not None
    source = store.get_as(Source, opts.diff)
    if source.kind is not SourceKind.FAMILY_TREE:
        raise RodokmenError(
            "not_a_family_tree",
            f"Pramen {source.id} není importovaný strom.",
            "zadej pramen stromu, nebo ho nejdřív naimportuj: rodokmen import gedcom SOUBOR",
        )
    ids = {p.id for p in data.persons}
    classes = classify_diff(
        store,
        source.id,
        ids,
        similar_of=similar_personas(store, source.id),
        export=export,
        changed_since=opts.changed_since,
        restricted=data.restricted,
    )
    if not classes.in_tree:
        whom = "Nikdo z vyvážených osob" if opts.root is None else f"Nikdo z předků osoby {opts.root} ani ona"
        raise RodokmenError(
            "nobody_identified",
            f"{whom} nemá přijaté ztotožnění se stromem {source.id}, nebylo by k čemu nové osoby připojit.",
            f"naimportuj strom (rodokmen import gedcom SOUBOR --source {source.id}), porovnej ho "
            f"(rodokmen compare {source.id}) a správné návrhy přijmi (rodokmen identify ZT --accept)",
        )

    def persona(person: PersonId) -> Persona:
        return data.personas[classes.in_tree[person][0]]

    changed = {p: persona(p) for p in classes.changed if opts.with_changed and data.is_public(p)}
    full = {*classes.new, *changed}
    chosen = {*full, *classes.anchors}
    hidden = {p for p in classes.anchors if p in data.living and not data.is_public(p)}
    return DiffPlan(
        source=source,
        classes=classes,
        persons=tuple(p for p in data.persons if p.id in chosen),
        full=full,
        anchors={p: persona(p) for p in classes.anchors if p not in changed and p not in hidden},
        changed=changed,
        families=_joined(export, {*classes.new}, full),
    )


def _joined(export: FamilyExport, new: Set[PersonId], full: Set[PersonId]) -> FamilyExport:
    """The families with somebody new; all their members are new or anchors, so nothing points out of the file."""
    kept = {f.xref: f for f in export.families if not new.isdisjoint(f.members)}

    def family(f: ExportFamily) -> ExportFamily:
        if not full.isdisjoint(f.partners):
            return f
        return evolve(f, couple=None, events=(), partner_name=None, evidence=(), certainty=None)

    def link(child: PersonId, at: FamilyLink) -> FamilyLink:
        if child in full:
            return at
        partners = kept[at.family].partners
        stated = {at.kinds[p] for p in partners if p in new and p in at.kinds}
        same = stated and all(at.kinds.get(p) in stated for p in partners if p not in new)
        return evolve(at, pedi=at.pedi if same else None, putative=tuple(p for p in at.putative if p in new))

    fams = {p: tuple(x for x in xrefs if x in kept) for p, xrefs in export.fams_of.items()}
    famc = {p: tuple(link(p, at) for at in links if at.family in kept) for p, links in export.famc_of.items()}
    return FamilyExport(
        families=tuple(family(f) for f in kept.values()),
        warnings=tuple(w for w in export.warnings if not full.isdisjoint(w.persons)),
        fams_of={p: xrefs for p, xrefs in fams.items() if xrefs},
        famc_of={p: links for p, links in famc.items() if links},
    )


# --- people of the tree in the file ------------------------------------------------------------------------------


class AnchorWriter:
    def __init__(self, data: ExportData, events: EventWriter, version: GedcomVersion) -> None:
        self._data = data
        self._events = events
        self._version = version

    def anchor(self, person: Person, persona: Persona) -> tuple[GedNode, ...]:
        """Name, sex, birth and death as the tree has them. Our sex stands in only when the tree gives none: the place
        in the family tells it anyway."""
        stated = next((d.value for d in persona.details if isinstance(d, SexDetail)), Sex.U)
        sex = person.sex if stated is Sex.U else stated
        note = (
            f"KOTVA pro sloučení: tato osoba už ve stromu je ({self._ref(persona)}). Po importu ji spoj s originálem"
            f"{_MERGE_IN_FTB if self._version is GedcomVersion.V551 else ''}."
        )
        return (
            *self._names(persona),
            line("SEX", sex.value),
            *self._event("BIRT", _date(persona, DetailKind.BIRTH_DATE), _birth_place(persona)),
            *self._event("DEAT", _date(persona, DetailKind.DEATH_DATE), _death_place(persona)),
            *notes([note]),
        )

    def changed(self, own: tuple[GedNode, ...], persona: Persona) -> tuple[GedNode, ...]:
        """The lines of a public person; the tree's name goes first when ours differs, so that the program finds the
        original."""
        ours = next((node.value for node in own if node.tag == "NAME"), None)
        names = self._names(persona)
        note = (
            f"ZMĚNA pro sloučení: tato osoba už ve stromu je ({self._ref(persona)}). Po importu ji spoj s originálem, "
            "přenesou se nové údaje a obrázky."
        )
        return (*(names if names and names[0].value != ours else ()), *own, *notes([note]))

    def _ref(self, persona: Persona) -> str:
        return tree_ref(self._data, persona).strip("@")

    def _names(self, persona: Persona) -> tuple[GedNode, ...]:
        """The birth name with the married one the way MyHeritage keeps it (`_MARNM`); 7 has names of their own."""
        name = _shown_name(persona)
        if name is None:
            return ()
        married = next((n for n in persona.names if n.kind is NameKind.MARRIED and n is not name and n.surname), None)
        if self._version is GedcomVersion.V7:
            first = _name(name, line("TYPE", "MARRIED" if name.kind is NameKind.MARRIED else "BIRTH"))
            return (first, _name(married, line("TYPE", "MARRIED"))) if married is not None else (first,)
        node = _name(name)
        if married is None or married.surname is None:
            return (node,)
        return (GedNode(tag=node.tag, value=node.value, children=(*node.children, line("_MARNM", married.surname))),)

    def _event(self, tag: str, date: GenDate | None, place: PlaceRef | None) -> tuple[GedNode, ...]:
        details = self._events.details(date=date, place=place)
        return (GedNode(tag=tag, value="", children=details),) if details else ()


def _name(name: PersonaName, *first: GedNode) -> GedNode:
    parts = (line(tag, part) for tag, part in (("GIVN", name.given), ("SURN", name.surname)) if part)
    value = name_value(name.given, name.surname) if name.given or name.surname else name.original
    return line("NAME", value, *first, *parts)


def _shown_name(persona: Persona) -> PersonaName | None:
    """The birth name, else the first one; None when the tree has none."""
    names = [n for n in persona.names if n.kind is not NameKind.HOUSE_NAME and n.original != NO_NAME]
    return next((n for n in names if n.kind is NameKind.BIRTH), names[0] if names else None)


def _is_named(persona: Persona) -> bool:
    name = _shown_name(persona)
    return name is not None and any(map(str.isalpha, name.original))


def _date(persona: Persona, kind: DetailKind) -> GenDate | None:
    return next((d.value for d in persona.details if isinstance(d, DateDetail) and d.kind is kind), None)


def _birth_place(persona: Persona) -> PlaceRef | None:
    return next((_words(d) for d in persona.details if d.kind is DetailKind.BIRTH_PLACE), None)


def _death_place(persona: Persona) -> PlaceRef | None:
    """The import puts the place of an event right after its date; without one it has a kind of its own."""
    for before, detail in zip(persona.details, persona.details[1:], strict=False):
        if before.kind is DetailKind.DEATH_DATE:
            return _words(detail) if detail.kind is DetailKind.EVENT_PLACE else None
    return next((_words(d) for d in persona.details if d.kind is DetailKind.DEATH_PLACE), None)


def _words(detail: PersonaDetail) -> PlaceRef | None:
    """The place in the words of the tree, not the one we assigned to it."""
    if not isinstance(detail, PlaceDetail) or not (detail.value.original or detail.value.house_number):
        return None
    return PlaceRef(original=detail.value.original, house_number=detail.value.house_number)


# --- for the report ----------------------------------------------------------------------------------------------


def describe_diff(store: Store, data: ExportData, plan: DiffPlan, *, limits: LivingLimits) -> DiffExport:
    """What the report needs from the database. It stays at home, yet it does not name who may be living."""
    c = plan.classes
    ours = {persona: person for person, personas in c.in_tree.items() for persona in personas}
    for person, found in data.identified.items():  # also those outside the export
        for identification in found:
            ours.setdefault(identification.persona, person)
    several = (*c.in_tree.values(), *c.similar.values(), *c.lost.values())
    named = {*c.occupied.values(), *c.maybe_occupied.values(), *(p for found in several for p in found)}

    def entry(id: PersonaId) -> TreeEntry:
        persona, person = data.personas[id], ours.get(id)
        living = person in data.living if person is not None else persona_may_live(persona, limits)
        return TreeEntry(ref=tree_ref(data, persona), name=None if living else _described(persona), ours=person)

    people = {*c.new, *c.in_tree}
    return DiffExport(
        source=plan.source.id,
        imported=max((clock.local(r.at) for r in plan.source.imports), default=None),
        classes=c,
        order=tuple(p.id for p in plan.persons),
        changed=tuple(plan.changed),
        names={p: _with_years(store, data, p) for p in people if p not in data.living},
        withheld=frozenset(p for p in people if not data.is_public(p)),
        tree={id: entry(id) for id in named if id in data.personas},
        nameless=tuple(p for p, persona in plan.anchors.items() if not _is_named(persona)),
        families=plan.families.families,
        unlinked=unlinked(c.new, c.in_tree.keys(), plan.families),
        candidates=candidate_parents(store, {*c.new}, people),
    )


def import_warnings(diff: DiffExport, opts: ExportOptions) -> tuple[str, ...]:
    """The tree on the web may have changed since it was imported."""
    again = f"Vyvez ho znovu z Family Tree Builderu, naimportuj (--source {diff.source}) a export zopakuj."
    if diff.imported is None:
        return (
            f"U stromu {diff.source} není zapsaný žádný import, takže nevím, jak je starý; za změněné beru všechny "
            f"osoby s vlastními doklady. {again}",
        )
    days = (opts.today - diff.imported.date()).days
    if days <= OLD_DAYS:
        return ()
    return (
        f"Strom {diff.source} byl naposledy importovaný před {days} dny. Osoby, které do něj mezitím přibyly, by po "
        f"sloučení byly dvakrát. {again}",
    )


def people_warnings(diff: DiffExport) -> tuple[str, ...]:
    """Who needs a look; without names, as every warning of the export."""

    def listed(people: Mapping[PersonId, tuple[PersonaId, ...]]) -> str:
        return ", ".join(f"{p} ({', '.join(diff.ref(i) for i in personas)})" for p, personas in people.items())

    out: list[str] = []
    if diff.classes.lost:
        out.append(
            f"Tyto osoby byly ztotožněné s někým, koho strom {diff.source} už nemá; vyvážím je jako nové: "
            f"{listed(diff.classes.lost)}. Podívej se do přehledu pod POZOR."
        )
    if diff.nameless:
        out.append(
            "Kotvy, které jsou ve stromu bez jména; program je k originálu sám nenajde, spoj je podle ID: "
            f"{listed({p: diff.classes.in_tree[p][:1] for p in diff.nameless})}."
        )
    return tuple(out)


def tree_ref(data: ExportData, persona: Persona) -> str:
    return data.records[persona.record].locator.external_ref or persona.id


def _with_years(store: Store, data: ExportData, person: PersonId) -> str:
    """As `person_ref`, only from what is not withheld."""
    born, died = (best_fact(store, data.held(person, kind)) for kind in (FactKind.BIRTH, FactKind.DEATH))
    name, years = shown_name(store, data.everyone[person], data.held(person, FactKind.NAME)), years_text(born, died)
    return name + (f" ({years})" if years else "")


def _described(persona: Persona) -> str:
    name = _shown_name(persona)
    born = _date(persona, DetailKind.BIRTH_DATE)
    text = NO_NAME if name is None else " ".join(filter(None, (name.given, name.surname))) or name.original
    return text + (
        f" (* {born.start.year})"
        if born is not None and born.start is not None and born.start.year >= FIRST_YEAR
        else ""
    )
