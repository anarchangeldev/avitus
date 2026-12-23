"""rodokmen persona candidates: who a persona may be (K3)."""

from pathlib import Path

from rodokmen import clock
from rodokmen.labels import label
from rodokmen.matching import PROPOSE_MIN, Candidate
from rodokmen.model.enums import IdentificationState
from rodokmen.model.ids import Agent, IdentificationId, PersonaId, PersonId
from rodokmen.model.sources import Persona
from rodokmen.output import Output, with_note
from rodokmen.project import load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import DEFAULT_LIMIT, Clipped, PersonRef, clip
from rodokmen.storage.store import Store
from rodokmen.write.conclusions import KnownIdentification, Proposal, propose_candidates, review_candidates


class CandidatesOutput(Output):
    persona: PersonaId
    candidates: Clipped[Candidate]
    identifications: Clipped[KnownIdentification]  # what has been said about the persona before
    already_accepted: PersonId | None = None
    proposed: tuple[IdentificationId, ...] = ()  # written by `--propose`
    not_proposed: str | None = None  # why `--propose` wrote nothing
    note: str | None = None  # the proposals are written, but the commit did not finish

    def as_text(self) -> str:
        if self.candidates.items:
            lines = [f"Kandidáti pro {self.persona}:", *(_line(c) for c in self.candidates.items)]
        else:
            lines = [f"{self.persona}: žádný kandidát."]
        if self.candidates.more:
            lines.append(f"a další: {self.candidates.more} (--detail)")
        if self.identifications.items:
            lines += ["Ztotožnění:", *(_known(k) for k in self.identifications.items)]
        if self.identifications.more:
            lines.append(f"a další: {self.identifications.more} (--detail)")
        if self.proposed:
            lines.append(f"Navrženo: {', '.join(self.proposed)}")
        if self.not_proposed:
            lines.append(f"Nic nenavrženo: {self.not_proposed}.")
        return with_note("\n".join(lines), self.note)


def _line(c: Candidate) -> str:
    reasons = f" – {', '.join(c.reasons)}" if c.reasons else ""
    return f"- {_person(c.person)}: {c.score} b.{reasons}"


def _known(k: KnownIdentification) -> str:
    return f"- {k.id} {_person(k.person)}: {label(k.state)}"


def _person(p: PersonRef) -> str:
    return f"{p.id} {p.name}" + (f" ({p.years})" if p.years else "")


def _why_not(result: Proposal) -> str | None:
    """Why `--propose` wrote nothing; None when it did."""
    if result.proposed:
        return None
    if result.already_accepted:
        return f"persona už je přijatá u {result.already_accepted}"
    reasons = [
        f"{said}: {', '.join(f'{k.person.id} ({k.id})' for k in known)}"
        for said, state in (("už navržené", IdentificationState.PROPOSED), ("zamítnuté", IdentificationState.REJECTED))
        if (known := [k for k in result.identifications if k.state is state])
    ]
    others = "žádný další" if reasons else "žádný"
    return "; ".join([*reasons, f"{others} kandidát nemá aspoň {PROPOSE_MIN} bodů"])


def run_persona_candidates(start: Path, persona: str, *, detail: bool, propose: bool, by: str) -> CandidatesOutput:
    notes: list[str] = []
    with Store.open(load_project(start)) as store:
        with store.read():
            asked = store.get_as(Persona, resolve_id(store, persona).id).id
            result = None if propose else review_candidates(store, asked)
        if result is None:  # writes, so outside the read
            result = propose_candidates(store, asked, Agent(by), clock.now(), notes)
    return CandidatesOutput(
        persona=asked,
        candidates=clip(result.candidates, None if detail else DEFAULT_LIMIT),
        identifications=clip(result.identifications, None if detail else DEFAULT_LIMIT),
        already_accepted=result.already_accepted,
        proposed=result.proposed,
        not_proposed=_why_not(result) if propose else None,
        note="\n".join(notes) or None,
    )
