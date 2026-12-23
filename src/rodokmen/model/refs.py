"""Reference to evidence (a record, optionally one persona in it); own module so `dates` does not need `values`."""

from rodokmen.model.base import Frozen
from rodokmen.model.ids import PersonaId, RecordId


class EvidenceRef(Frozen):
    record: RecordId
    persona: PersonaId | None = None
