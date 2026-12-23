"""rodokmen identify and prefer: the decisions about who a persona is and what is shown."""

from collections.abc import Sequence
from pathlib import Path

from rodokmen import clock
from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.model.conclusions import Identification, Person
from rodokmen.model.enums import Certainty, EvidenceKind, IdentificationState
from rodokmen.model.ids import (
    Agent,
    FactId,
    IdentificationId,
    PersonaId,
    PersonId,
    ReasoningId,
    RelationshipId,
)
from rodokmen.model.kinds import Entity
from rodokmen.model.sources import Persona
from rodokmen.output import Output, redirect_text, with_note
from rodokmen.project import load_project
from rodokmen.queries.resolve import Resolved, resolve_id
from rodokmen.storage.store import Store
from rodokmen.write.conclusions import change_identification, identify_pair, prefer

_FORMS = "rodokmen identify VY OS [--propose|--reject], nebo rodokmen identify ZT --accept|--reject"


class IdentifyOutput(Output):
    id: IdentificationId
    persona: PersonaId
    person: PersonId
    state: IdentificationState
    certainty: Certainty
    # the merged ID that was asked for instead of the one above
    redirected_from: str | None = None  # of the person
    persona_redirected_from: str | None = None
    identification_redirected_from: str | None = None
    # what a turned decision (accepted ↔ rejected) replaced
    previous_state: IdentificationState | None = None
    previous_reason: str | None = None
    previous_reasoning: ReasoningId | None = None  # dropped with the turned decision
    previous_evidence_kind: EvidenceKind | None = None
    note: str | None = None  # the decision is written, but the commit did not finish

    def as_text(self) -> str:
        text = f"Ztotožnění {self.id}: {self.persona} → {self.person}, {label(self.state)}."
        asked = (
            (self.identification_redirected_from, self.id),
            (self.persona_redirected_from, self.persona),
            (self.redirected_from, self.person),
        )
        text += "".join(redirect_text(old, new) for old, new in asked)
        if self.previous_state:
            reason = f": „{self.previous_reason}“" if self.previous_reason else ""
            text += f" Dříve {label(self.previous_state)}{reason}."
        dropped = [f"úvaha {self.previous_reasoning}"] if self.previous_reasoning else []
        if self.previous_evidence_kind:
            dropped.append(f"druh důkazu ({self.previous_evidence_kind.value})")
        if dropped:
            text += f" Vyprázdněno: {', '.join(dropped)}. Platí-li něco i teď, doplň: rodokmen edit {self.id}."
        return with_note(text, self.note)


class PreferOutput(Output):
    id: FactId | RelationshipId
    changed: tuple[str, ...]
    redirected_from: str | None = None
    note: str | None = None  # the mark is written, but the commit did not finish

    def as_text(self) -> str:
        if self.changed:
            text = f"Preferovaný: {self.id} (změněno: {', '.join(self.changed)})."
        else:
            text = f"{self.id} už byl preferovaný, nic se nezměnilo."
        return with_note(text + redirect_text(self.redirected_from, self.id), self.note)


def run_identify(
    start: Path,
    first: str,
    person: str | None,
    states: Sequence[IdentificationState],
    certainty: Certainty | None,
    reason: str | None,
    by: str,
) -> IdentifyOutput:
    """`first` `person` = persona and person; `first` alone = an existing identification."""
    if len(states) > 1:
        raise _usage("Vyber jen jedno z --accept, --propose a --reject.")
    state = states[0] if states else None
    if person is None and (state in (None, IdentificationState.PROPOSED) or certainty is not None):
        raise _usage("U ztotožnění dej --accept nebo --reject (bez --certainty); persona potřebuje i osobu.")
    notes: list[str] = []
    with Store.open(load_project(start)) as store:
        old_person = old_persona = old_identification = None
        if person is None:
            assert state is not None
            found, old_identification = _resolve(store, Identification, first)
            decision = change_identification(store, found.id, state, reason, clock.now(), notes)
        else:
            if isinstance(resolve_id(store, first).id, IdentificationId):
                raise _usage(f"{first} už je ztotožnění, osobu k němu nepiš.")
            persona, old_persona = _resolve(store, Persona, first)
            target, old_person = _resolve(store, Person, person)
            decision = identify_pair(
                store,
                persona.id,
                target.id,
                state,
                certainty,
                reason,
                Agent(by),
                clock.now(),
                notes,
            )
    done, old = decision.identification, decision.replaced
    return IdentifyOutput(
        id=done.id,
        persona=done.persona,
        person=done.person,
        state=done.state,
        certainty=done.certainty,
        redirected_from=old_person,
        persona_redirected_from=old_persona,
        identification_redirected_from=old_identification,
        previous_state=None if old is None else old.state,
        previous_reason=None if old is None else old.reason,
        previous_reasoning=None if old is None else old.reasoning or old.attribution.reasoning,
        previous_evidence_kind=None if old is None else old.evidence_kind,
        note="\n".join(notes) or None,
    )


def _resolve[E: Entity](store: Store, cls: type[E], text: str) -> tuple[E, str | None]:
    """The entity `text` means now, and the merged ID when it was one."""
    found = resolve_id(store, text)
    entity = store.get(found.id)
    if not isinstance(entity, cls):
        raise RodokmenError("wrong_kind", f"{found.id} je {type(entity).__name__}, ne {cls.__name__}.", hint=_FORMS)
    return entity, None if found.redirected_from is None else str(found.redirected_from)


def run_prefer(start: Path, id: str, by: str) -> PreferOutput:
    notes: list[str] = []
    with Store.open(load_project(start)) as store:
        found: Resolved = resolve_id(store, id)
        if not isinstance(found.id, FactId | RelationshipId):
            raise RodokmenError("wrong_kind", f"{found.id} není fakt ani vztah.", hint="rodokmen prefer tv-… nebo vz-…")
        changed = prefer(store, found.id, Agent(by), clock.now(), notes)
    asked = found.redirected_from
    return PreferOutput(
        id=found.id,
        changed=tuple(map(str, changed)),
        redirected_from=None if asked is None else str(asked),
        note="\n".join(notes) or None,
    )


def _usage(message: str) -> RodokmenError:
    return RodokmenError("usage", message, hint=_FORMS)
