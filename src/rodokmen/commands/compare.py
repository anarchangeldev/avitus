"""rodokmen compare: who the people of an imported tree may be in our genealogy."""

from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.exchange.compare import Clash, GivenDiffers, compare_source
from rodokmen.matching import CandidateScore
from rodokmen.model.base import Frozen
from rodokmen.model.conclusions import Identification
from rodokmen.model.enums import IdentificationState
from rodokmen.model.ids import IdentificationId, PersonaId, SourceId
from rodokmen.model.sources import Persona
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import DEFAULT_LIMIT, Clipped, PersonRef, clip, person_ref
from rodokmen.storage.store import Store


class ProposalLine(Frozen):
    id: IdentificationId
    persona: PersonaId
    name: str  # in the tree
    person: PersonRef
    reason: str


class ClashingLine(Frozen):
    persona: PersonaId
    name: str
    state: IdentificationState


class AmbiguousLine(Frozen):
    persona: PersonaId
    name: str
    candidates: tuple[CandidateScore, ...]


class GivenLine(Frozen):
    persona: PersonaId
    name: str
    person: PersonRef


class ClashLine(Frozen):
    person: PersonRef
    personas: tuple[ClashingLine, ...]


class CompareOutput(Output):
    source: SourceId
    proposed: Clipped[ProposalLine]
    ambiguous: Clipped[AmbiguousLine]
    unmatched: int
    given_differs: Clipped[GivenLine]
    clashes: tuple[ClashLine, ...]  # all of them: none may be missed

    def as_text(self) -> str:
        lines = [f"Navrženo: {len(self.proposed.items) + self.proposed.more}"]
        lines += [f"- {p.id} {p.persona} {p.name} → {_person(p.person)}: {p.reason}" for p in self.proposed.items]
        lines += _more(self.proposed.more)
        lines.append(f"Nejednoznačné: {len(self.ambiguous.items) + self.ambiguous.more}")
        for a in self.ambiguous.items:
            lines.append(f"- {a.persona} {a.name}: " + ", ".join(f"{c.person} ({c.score} b.)" for c in a.candidates))
        lines += _more(self.ambiguous.more)
        lines.append(f"Bez protějšku: {self.unmatched}")
        if self.given_differs.items:
            count = len(self.given_differs.items) + self.given_differs.more
            lines.append(f"Nenavrženo, protože se liší křestní jméno: {count}")
            lines += [f"- {g.persona} {g.name} × {_person(g.person)}" for g in self.given_differs.items]
            lines += _more(self.given_differs.more)
        if self.clashes:
            lines.append(f"Víc person stromu na jednu osobu: {len(self.clashes)}")
            lines += [f"- {_person(c.person)}: {', '.join(map(_clashing, c.personas))}" for c in self.clashes]
        return "\n".join(lines)


def _clashing(p: ClashingLine) -> str:
    return f"{p.persona} {p.name}" + (" (přijaté)" if p.state is IdentificationState.ACCEPTED else "")


def _person(p: PersonRef) -> str:
    return f"{p.id} {p.name}" + (f" ({p.years})" if p.years else "")


def _more(count: int) -> list[str]:
    return [f"a další: {count} (--detail)"] if count else []


def run_compare(start: Path, source: str, margin: int, detail: bool) -> CompareOutput:
    with Store.open(load_project(start)) as store:
        id = resolve_id(store, source).id
        if not isinstance(id, SourceId):
            raise RodokmenError("wrong_kind", f"{id} není pramen.", hint="rodokmen compare zd-…")
        result = compare_source(store, id, margin=margin)
        limit = None if detail else DEFAULT_LIMIT
        proposed, ambiguous = clip(result.proposed, limit), clip(result.ambiguous, limit)
        differing = clip(result.given_differs, limit)
        with store.read():
            unsure = (
                AmbiguousLine(persona=a.persona, name=_name(store, a.persona), candidates=a.candidates)
                for a in ambiguous.items
            )
            return CompareOutput(
                source=id,
                proposed=Clipped(items=tuple(_proposal(store, i) for i in proposed.items), more=proposed.more),
                ambiguous=Clipped(items=tuple(unsure), more=ambiguous.more),
                unmatched=result.unmatched,
                given_differs=Clipped(items=tuple(_given(store, g) for g in differing.items), more=differing.more),
                clashes=tuple(_clash(store, c) for c in result.clashes),
            )


def _proposal(store: Store, id: IdentificationId) -> ProposalLine:
    i = store.get_as(Identification, id)
    person = person_ref(store, i.person)
    return ProposalLine(id=id, persona=i.persona, name=_name(store, i.persona), person=person, reason=i.reason or "")


def _given(store: Store, g: GivenDiffers) -> GivenLine:
    return GivenLine(persona=g.persona, name=_name(store, g.persona), person=person_ref(store, g.person))


def _clash(store: Store, clash: Clash) -> ClashLine:
    return ClashLine(
        person=person_ref(store, clash.person),
        personas=tuple(
            ClashingLine(persona=p.persona, name=_name(store, p.persona), state=p.state) for p in clash.personas
        ),
    )


def _name(store: Store, persona: PersonaId) -> str:
    return store.get_as(Persona, persona).names[0].original
