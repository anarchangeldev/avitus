"""rodokmen adopt: take facts and relationships over from accepted personas of a foreign tree."""

from pathlib import Path

from rodokmen.errors import RodokmenError
from rodokmen.exchange.adopt import AdoptFailure, adopt, adopt_source
from rodokmen.model.ids import IdentificationId, SourceId
from rodokmen.output import Output
from rodokmen.project import load_project
from rodokmen.queries.resolve import resolve_id
from rodokmen.queries.views import DEFAULT_LIMIT, Clipped, clip
from rodokmen.storage.store import Store

_FORMS = "rodokmen adopt ZT, nebo rodokmen adopt --source ZD --all"


class AdoptOutput(Output):
    identification: IdentificationId
    facts_new: int
    evidence_added: int
    relations_new: int
    skipped: tuple[str, ...]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"Převzato z {self.identification}.", _counts(self), *(f"- vynecháno: {s}" for s in self.skipped)]
        return "\n".join([*lines, *_note(self.note)])


class AdoptSourceOutput(Output):
    source: SourceId
    identifications: int
    facts_new: int
    evidence_added: int
    relations_new: int
    skipped: Clipped[str]
    failed: Clipped[AdoptFailure]
    note: str | None = None

    def as_text(self) -> str:
        lines = [f"Převzato ze stromu {self.source}, ztotožnění: {self.identifications}.", _counts(self)]
        lines += [f"- nepřevzato {f.identification}: {f.reason}" for f in self.failed.items]
        lines += _more(self.failed.more)
        lines += [f"- vynecháno {s}" for s in self.skipped.items]
        return "\n".join([*lines, *_more(self.skipped.more), *_note(self.note)])


def _counts(o: AdoptOutput | AdoptSourceOutput) -> str:
    return f"Nových faktů: {o.facts_new}, nových vztahů: {o.relations_new}, přidaných dokladů: {o.evidence_added}"


def _more(count: int) -> list[str]:
    return [f"a další: {count} (--detail)"] if count else []


def _note(note: str | None) -> list[str]:
    return [note] if note else []


def run_adopt(start: Path, ident: str | None, source: str | None, *, whole: bool, detail: bool) -> Output:
    """One identification, or (`whole`) all the accepted ones of a source."""
    one = ident is not None and source is None and not whole
    if not one and not (ident is None and source is not None and whole):
        raise RodokmenError("usage", "Vyber jedno ztotožnění, nebo celý strom.", hint=_FORMS)
    with Store.open(load_project(start)) as store:
        if ident is not None:
            return _one(store, ident)
        assert source is not None
        return _whole(store, source, None if detail else DEFAULT_LIMIT)


def _one(store: Store, text: str) -> AdoptOutput:
    id = resolve_id(store, text).id
    if not isinstance(id, IdentificationId):
        raise RodokmenError("wrong_kind", f"{id} není ztotožnění.", hint=_FORMS)
    r = adopt(store, id)
    return AdoptOutput(
        identification=id,
        facts_new=r.facts_new,
        evidence_added=r.evidence_added,
        relations_new=r.relations_new,
        skipped=r.skipped,
        note=r.note,
    )


def _whole(store: Store, text: str, limit: int | None) -> AdoptSourceOutput:
    id = resolve_id(store, text).id
    if not isinstance(id, SourceId):
        raise RodokmenError("wrong_kind", f"{id} není pramen.", hint=_FORMS)
    r = adopt_source(store, id)
    return AdoptSourceOutput(
        source=id,
        identifications=r.identifications,
        facts_new=r.facts_new,
        evidence_added=r.evidence_added,
        relations_new=r.relations_new,
        skipped=clip(r.skipped, limit),
        failed=clip(r.failed, limit),
        note=r.note,
    )
