"""Families of the export: `FAM` records and the links `FAMC` and `FAMS` of people.

What `families` decided is written as it is; here is decided what of it may be told. A family is private when one of its
partners is (also one outside the selection): it is written only as links between the reduced records. How a child
belongs to its parents is not told when the child or any of its families is private.
"""

from collections.abc import Mapping
from typing import Final
from uuid import UUID

from rodokmen.exchange.export.data import ExportData
from rodokmen.exchange.export.events import EventWriter, says_when_or_where
from rodokmen.exchange.export.families import ExportFamily, FamilyExport, FamilyLink
from rodokmen.exchange.export.marks import Marks
from rodokmen.exchange.export.nodes import group, line, notes, pointer, uid, xref_of
from rodokmen.exchange.export.sources import SourceWriter
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.conclusions import CoupleEvent
from rodokmen.model.enums import CoupleEventKind, Sex
from rodokmen.model.ids import PersonId, RelationshipId
from rodokmen.model.uids import entity_uid
from rodokmen.queries.facts import name_text

_TAGS: Final[Mapping[CoupleEventKind, str]] = {  # in the order of life
    CoupleEventKind.ENGAGEMENT: "ENGA",
    CoupleEventKind.BANNS: "MARB",
    CoupleEventKind.MARRIAGE: "MARR",
    CoupleEventKind.DIVORCE: "DIV",
    CoupleEventKind.ANNULMENT: "ANUL",
}
_ORDER: Final = tuple(_TAGS)
_PUTATIVE: Final[Mapping[Sex, str]] = {Sex.M: "domnělý otec", Sex.F: "domnělá matka", Sex.U: "domnělý rodič"}
_UNKNOWN_PARTNER: Final = "Partner, který v rodokmenu není, podle pramene: "


class FamilyWriter:
    def __init__(
        self,
        data: ExportData,
        export: FamilyExport,
        events: EventWriter,
        sources: SourceWriter,
        marks: Marks,
        version: GedcomVersion,
        namespace: UUID,
    ) -> None:
        self._data = data
        self._export = export
        self._events = events
        self._sources = sources
        self._marks = marks
        self._version = version
        self._namespace = namespace
        self._private = {f.xref for f in export.families if not self._all_public((*f.partners, *f.outside))}

    def links(self, person: PersonId) -> tuple[GedNode, ...]:
        """`FAMC` and `FAMS`, also of a private person."""
        return (
            *self._child_links(person),
            *(pointer("FAMS", family) for family in self._export.fams_of.get(person, ())),
        )

    def records(self) -> tuple[GedNode, ...]:
        return tuple(self._family(f) for f in self._export.families)

    def warnings(self) -> tuple[str, ...]:
        """Those of `families` about public people by their IDs, the others only counted."""
        told = [w.text for w in self._export.warnings if self._all_public(w.persons)]
        untold = len(self._export.warnings) - len(told)
        if untold:
            told.append(f"Další upozornění na rodiny se týkají soukromých osob, proto je jen počítám: {untold}.")
        withheld = [
            f.couple
            for f in self._export.families
            if f.couple is not None and f.xref not in self._private and self._is_withheld(f) and _says_who(f)
        ]
        if withheld:
            told.append(
                "Partnera, který v rodokmenu není a může žít, jsem nejmenoval a popis událostí s ním vynechal: "
                f"{', '.join(withheld)}."
            )
        return tuple(told)

    def _all_public(self, persons: tuple[PersonId, ...]) -> bool:
        return all(self._data.is_public(p) for p in persons)

    def _child_links(self, child: PersonId) -> tuple[GedNode, ...]:
        """Without any pedigree when the child, a fact of its origin or one of its families is private: what is said
        at one family, or missing there, would tell about the other."""
        links = self._export.famc_of.get(child, ())
        quiet = not self._data.is_public(child) or child in self._data.restricted.guarded
        if quiet or any(link.family in self._private for link in links):
            return tuple(pointer("FAMC", link.family) for link in links)
        return tuple(self._child_link(link) for link in links)

    def _child_link(self, link: FamilyLink) -> GedNode:
        out: list[GedNode] = []
        if link.pedi is not None:
            out.append(line("PEDI", link.pedi.upper() if self._version is GedcomVersion.V7 else link.pedi))
        out += notes(_PUTATIVE[self._data.everyone[p].sex] for p in link.putative)
        return pointer("FAMC", link.family, *out)

    def _family(self, f: ExportFamily) -> GedNode:
        members = [(tag, p) for tag, p in (("HUSB", f.husband), ("WIFE", f.wife)) if p is not None]
        members += [("CHIL", child) for child, _ in f.children]
        return group(
            "FAM",
            *(pointer(tag, xref_of("I", p)) for tag, p in members),
            *(self._details(f) if f.xref not in self._private else ()),
            *(self._uid(f.couple) if f.couple is not None else ()),
            xref=f.xref,
        )

    def _details(self, f: ExportFamily) -> tuple[GedNode, ...]:
        """Events, the unknown partner, and the evidence of the couple that no event cites."""
        withheld = self._is_withheld(f)
        name = name_text(f.partner_name) if f.partner_name is not None and not withheld else ""
        cited = {e.record for event in f.events for e in event.evidence}
        evidence = [e for e in f.evidence if e.record not in cited]
        ordered = sorted(f.events, key=lambda e: (_ORDER.index(e.kind), not e.preferred))
        events = [(f.couple, e) for e in ordered] if f.couple is not None else []  # only a couple has events
        return (
            *(self._event(e, couple, with_description=not withheld) for couple, e in events),
            *notes([_UNKNOWN_PARTNER + name if name else ""]),
            *(self._sources.citations(evidence, f.certainty) if f.certainty is not None else ()),
        )

    def _event(self, event: CoupleEvent, couple: RelationshipId, *, with_description: bool) -> GedNode:
        tag = _TAGS[event.kind]
        may_say_yes = tag == "MARR" or self._version is GedcomVersion.V7  # 5.5.1 allows „Y“ only there
        self._marks.check((event.place.original if event.place is not None else None) or "", couple)
        self._marks.check(event.date.original if event.date is not None else "", couple)
        details = self._events.details(date=event.date, place=event.place)
        return line(
            tag,
            "Y" if may_say_yes and not says_when_or_where(details) else "",
            *details,
            *notes([self._marks.plain(event.description, couple)] if event.description and with_description else []),
            *self._sources.citations(event.evidence, event.certainty),
        )

    def _is_withheld(self, f: ExportFamily) -> bool:
        """Whether the unknown partner may live: neither the name is written nor the descriptions of the events, which
        can say it too."""
        return f.couple in self._data.withheld_partner

    def _uid(self, couple: RelationshipId) -> tuple[GedNode, ...]:
        return (uid(entity_uid(self._namespace, couple), self._version),)


def _says_who(f: ExportFamily) -> bool:
    """Whether something about the unknown partner is really left out."""
    return f.partner_name is not None or any(e.description for e in f.events)
