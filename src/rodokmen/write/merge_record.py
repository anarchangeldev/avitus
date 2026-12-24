"""Two records of one entry in a register become one: with the personas, evidence and pictures of both."""

import re
from collections.abc import Iterable, Iterator
from typing import Final, cast

from pydantic import AwareDatetime, BaseModel, JsonValue

from rodokmen.errors import RodokmenError
from rodokmen.given_names import is_variant
from rodokmen.model.base import Frozen, evolve
from rodokmen.model.conclusions import Identification
from rodokmen.model.enums import IdentificationState, InformationQuality, PersonaRole, RecordKind
from rodokmen.model.ids import EntityId, IdentificationId, PersonaId, PersonId, RecordId, parse_id
from rodokmen.model.lists import IdRedirect
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, PersonaName, Record
from rodokmen.queries.facts import weakest
from rodokmen.rules.name_forms import fold
from rodokmen.stem import surname_stem
from rodokmen.storage.layout import id_key
from rodokmen.storage.rows import MARK
from rodokmen.storage.store import Store, Transaction
from rodokmen.write.redirects import get_exact
from rodokmen.write.renumber import repoint

_DIGITS: Final = re.compile(r"[\d.\-/ ]+")
_ANY: Final = re.compile(r".*", re.DOTALL)
_NOTE: Final = "sloučeno: týž zápis byl v databázi dvakrát"
_CHECKED: Final = ("transcript", "date", "place", "locator", "url")
_FILLED: Final = ("date", "place", "url", "title", "transcript", "summary", "note", "annotates")
_ONE: Final = frozenset({PersonaRole.CHILD, PersonaRole.GROOM, PersonaRole.BRIDE, PersonaRole.DECEASED})
_PARENTS: Final = frozenset({PersonaRole.FATHER, PersonaRole.MOTHER})  # one of each, but not at a wedding


class MergedRecord(Frozen):
    kept: RecordId
    removed: RecordId
    joined: dict[PersonaId, PersonaId]  # the removed persona and the one it became
    moved: tuple[PersonaId, ...]  # those the kept record did not have
    lost: dict[str, dict[str, JsonValue]]  # what the removed record and personas said differently, by their IDs
    references: tuple[str, ...]


def merge_record(store: Store, tx: Transaction, keep: RecordId, drop: RecordId, now: AwareDatetime) -> MergedRecord:
    if keep == drop:
        raise RodokmenError("usage", "Zadej dva různé zápisy.", "rodokmen record merge PONECHAT ODSTRANIT")
    kept, dropped = _record(tx, keep), _record(tx, drop)
    _check_same(kept, dropped)
    _check_texts(store, keep, drop)
    persons = _Accepted(store)
    ours, theirs = _personas(store, tx, keep), _personas(store, tx, drop)
    joined = _pairs(ours, theirs, kept.kind, persons)
    for old, new in joined.items():
        _check_texts(store, new, old)
    filled = _filled(kept, dropped, now)
    lost = {str(drop): _lost(filled, dropped)}
    changed = set(repoint(store, tx, drop, keep))
    for old, new in joined.items():
        changed |= {*repoint(store, tx, old, new)}
        changed |= _join_identifications(store, tx, old, new)
    for old, new in joined.items():  # only now: the relations of all of them lead to the personas that stay
        lost[old] = _join_persona(tx, old, new, now)
        _remove(tx, old, new)
    _once(tx, changed)
    tx.put(_filled(_record(tx, keep), dropped, now))  # again: its references may have been rewritten
    _remove(tx, drop, keep)
    gone = {str(drop), *joined}
    return MergedRecord(
        kept=keep,
        removed=drop,
        joined=joined,
        moved=tuple(p.id for p in theirs if p.id not in joined),
        lost={id: said for id, said in lost.items() if said},
        references=tuple(sorted(changed - gone, key=id_key)),
    )


def _record(tx: Transaction, id: RecordId) -> Record:
    record = get_exact(tx, id)
    assert isinstance(record, Record)
    return record


def _personas(store: Store, tx: Transaction, record: RecordId) -> list[Persona]:
    rows = store.conn.execute("select distinct id from persona where record = ?", (record,)).fetchall()
    found = [tx.get(PersonaId(str(id))) for (id,) in rows]
    return sorted((p for p in found if isinstance(p, Persona)), key=lambda p: p.id.number)


def _check_same(kept: Record, dropped: Record) -> None:
    differs = [
        name
        for name, a, b in (
            ("pramen", kept.source, dropped.source),
            ("druh zápisu", kept.kind, dropped.kind),
            ("datum", kept.date and kept.date.start, dropped.date and dropped.date.start),
            *((n, getattr(kept.locator, n), getattr(dropped.locator, n)) for n in type(kept.locator).model_fields),
        )
        if a is not None and b is not None and a != b
    ]
    if differs:
        raise RodokmenError(
            "not_same",
            f"{kept.id} a {dropped.id} nejsou týž zápis, liší se: {', '.join(differs)}.",
            "je-li to jen překlep, nejdřív ho oprav: rodokmen edit",
        )
    if dropped.id == kept.annotates or kept.id == dropped.annotates:
        raise RodokmenError("not_same", f"Z {kept.id} a {dropped.id} je jeden přípisem u druhého.")


def _check_texts(store: Store, keep: EntityId, drop: EntityId) -> None:
    """A text that names both would name one of them twice; the texts of the removed one go away."""
    marking = {
        id: {
            str(row[0])
            for row in store.conn.execute("select src from ref where dst = ? and field = ?", (id, MARK)).fetchall()
        }
        for id in (keep, drop)
    }
    both = (marking[keep] | {str(keep)}) & marking[drop]
    if both := sorted(both - {str(drop)}):
        raise RodokmenError(
            "names_both",
            f"{keep} i {drop} zmiňuje text {', '.join(both)}; po sloučení by tam bylo jedno dvakrát.",
            f"nejdřív ho přepiš bez {drop}: rodokmen edit {both[0]}",
        )


# ---------------------------------------------------------------- personas


class _Accepted:
    """Who a persona is known to be."""

    def __init__(self, store: Store) -> None:
        self._of: dict[str, set[PersonId]] = {}
        rows = store.conn.execute(
            "select distinct persona, person from identification where state = ?", (IdentificationState.ACCEPTED.value,)
        )
        for persona, person in rows:
            self._of.setdefault(str(persona), set()).add(PersonId(str(person)))

    def same(self, a: Persona, b: Persona) -> bool:
        return bool(self._of.get(a.id, set()) & self._of.get(b.id, set()))

    def differ(self, a: Persona, b: Persona) -> bool:
        return a.id in self._of and b.id in self._of and not self.same(a, b)


def _pairs(
    ours: list[Persona], theirs: list[Persona], kind: RecordKind, persons: _Accepted
) -> dict[PersonaId, PersonaId]:
    """Which personas of the removed record are personas of the kept one: of the same role, and the same person or
    the same name; where a record has only one of the role, a similar name is enough and another one is refused."""
    joined: dict[PersonaId, PersonaId] = {}
    free = {p.id: p for p in ours}

    def join(same: Iterable[tuple[Persona, Persona]]) -> None:
        for old, new in same:
            if old.id not in joined and new.id in free:
                joined[old.id] = new.id
                del free[new.id]

    couples = [(old, new) for old in theirs for new in ours if old.role is new.role]
    join(c for c in couples if persons.same(*c))
    join(c for c in couples if not persons.differ(*c) and _agree(*c) == (True, True))
    one = _ONE if kind is RecordKind.MARRIAGE else _ONE | _PARENTS
    for old, new in couples:
        if old.role not in one or old.id in joined or new.id not in free:
            continue
        if persons.differ(old, new) or not _similar(old, new):
            raise RodokmenError(
                "personas_differ",
                f"{old.id} „{old.names[0].original}“ a {new.id} „{new.names[0].original}“ mají v zápisu stejnou roli, "
                "ale nejspíš to není týž člověk.",
                "je-li to týž zápis, nejdřív oprav jméno, roli nebo ztotožnění jedné z nich",
            )
        join([(old, new)])
    return joined


def _agree(a: Persona, b: Persona) -> tuple[bool, bool]:
    """Whether the given name and the surname are the same but for the spelling. One missing on both sides agrees,
    unless the other one is missing too: then the whole text has to be the same."""
    first, second = a.names[0], b.names[0]
    if not any((first.given, first.surname, second.given, second.surname)):
        same = fold(first.original) == fold(second.original)
        return same, same
    return _same_given(first.given, second.given), _same_surname(first, second)


def _similar(a: Persona, b: Persona) -> bool:
    """Whether at least one name that both have is the same."""
    first = a.names[0]
    given, surname = _agree(a, b)
    return (given and first.given is not None) or (surname and first.surname is not None) or (given and surname)


def _same_given(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is b
    short, long = sorted((fold(a).split(), fold(b).split()), key=len)
    return all(any(x == y or is_variant(x, y) for y in long) for x in short)


def _same_surname(a: PersonaName, b: PersonaName) -> bool:
    if a.surname is None or b.surname is None:
        return a.surname is b.surname
    return a.surname_id == b.surname_id or surname_stem(a.surname) == surname_stem(b.surname)


def _join_persona(tx: Transaction, old: PersonaId, new: PersonaId, now: AwareDatetime) -> dict[str, JsonValue]:
    """The kept persona with what it did not say; what the removed one said differently is returned."""
    gone, kept = tx.get(old), tx.get(new)
    assert isinstance(gone, Persona) and isinstance(kept, Persona)
    kinds = {d.kind for d in kept.details}
    more = tuple(d for d in gone.details if d.kind not in kinds)
    known = {(r.to, r.kind) for r in kept.relations}
    relations = tuple(r for r in gone.relations if r.to != new and (r.to, r.kind) not in known)
    changes: dict[str, object] = {
        "details": (*kept.details, *more),
        "relations": (*(r for r in kept.relations if r.to != new), *relations),
        "died": kept.died or gone.died,
        "attribution": evolve(kept.attribution, changed=now),
    }
    if kept.information is InformationQuality.UNDETERMINED:
        changes["information"] = gone.information
    for field in ("locator", "url", "search", "note"):
        if getattr(kept, field) is None and not _names(getattr(gone, field), new):
            changes[field] = getattr(gone, field)
    joined = evolve(kept, **changes)
    tx.put(joined)
    said: dict[str, JsonValue] = {}
    if names := [n.original for n in gone.names if n.original not in {k.original for k in kept.names}]:
        said["names"] = [*names]
    if details := [_plain(d) for d in gone.details if not any(_said(d, k) for k in joined.details)]:
        said["details"] = [*details]
    if gone.note is not None and gone.note != joined.note:
        said["note"] = gone.note
    return said


def _join_identifications(store: Store, tx: Transaction, old: PersonaId, new: PersonaId) -> set[str]:
    """The identifications of the removed persona already name the kept one; two with one person become one, the more
    certain. Returns whose references changed."""
    changed: set[str] = set()
    ours = {i.person: i for i in _identifications(store, tx, new)}
    for gone in _identifications(store, tx, old):
        kept = ours.get(gone.person)
        if kept is None:
            continue
        if kept.state is not gone.state:
            raise RodokmenError(
                "identifications_differ",
                f"{kept.id} a {gone.id} rozhodly o {gone.person} jinak ({kept.state} a {gone.state}).",
                "nejdřív rozhodni, co platí: rodokmen identify",
            )
        if kept.certainty is not gone.certainty and weakest((kept.certainty, gone.certainty)) is kept.certainty:
            tx.put(evolve(gone, id=kept.id, persona=new))
        changed |= {*repoint(store, tx, gone.id, kept.id)}
        _remove(tx, gone.id, kept.id)
        changed.discard(gone.id)
    return changed


def _identifications(store: Store, tx: Transaction, persona: PersonaId) -> Iterator[Identification]:
    rows = store.conn.execute("select distinct id from identification where persona = ? order by id", (persona,))
    for (id,) in rows.fetchall():
        found = tx.get(IdentificationId(str(id)))
        assert isinstance(found, Identification)
        yield found


# ---------------------------------------------------------------- the rest


def _filled(kept: Record, dropped: Record, now: AwareDatetime) -> Record:
    """With the pictures of both and what only the removed one said."""
    changes: dict[str, object] = {
        field: getattr(dropped, field)
        for field in _FILLED
        if getattr(kept, field) is None and not _names(getattr(dropped, field), kept.id)
    }
    if "transcript" in changes:  # who read it and whether it was checked belongs to the text
        changes |= {"read_by": dropped.read_by, "verified": dropped.verified}
    elif kept.transcript == dropped.transcript:
        changes |= {"read_by": kept.read_by or dropped.read_by, "verified": kept.verified or dropped.verified}
    locator = {n: v for n, v in dropped.locator if v is not None and getattr(kept.locator, n) is None}
    media = tuple(dict.fromkeys((*kept.media, *dropped.media)))
    filled = evolve(kept, **changes, locator=evolve(kept.locator, **locator), media=media)
    if all(getattr(filled, field) == getattr(kept, field) for field in _CHECKED):
        return filled  # what somebody checked against the picture still holds: `verified_changed` must not doubt it
    return evolve(filled, attribution=evolve(kept.attribution, changed=now))


def _names(value: object, id: EntityId) -> bool:
    """A text that names the entity it would now stand on („the same entry as {ci-…}“)."""
    return isinstance(value, str) and f"{{{id}" in value


def _lost(filled: Record, dropped: Record) -> dict[str, JsonValue]:
    said = {field: getattr(dropped, field) for field in (*_FILLED, "state")}
    return {
        field: _plain(value)
        for field, value in said.items()
        if value is not None and not _said(value, getattr(filled, field)) and not _names(value, filled.id)
    }


def _said(value: object, other: object) -> bool:
    """Whether `other` says it too. A date written only in digits („1850-03-01“) says no more than the date itself."""
    a, b = _plain(value), _plain(other)
    return a == b or (_undated(a, _DIGITS) == _undated(a, _ANY) == _undated(b, _ANY))


def _undated(node: JsonValue, written: re.Pattern[str]) -> JsonValue:
    """Without the text of the dates that is `written` like this."""
    if isinstance(node, list):
        return [_undated(n, written) for n in node]
    if not isinstance(node, dict):
        return node
    text = node.get("original") if "start" in node else None
    drop = isinstance(text, str) and written.fullmatch(text) is not None
    return {k: _undated(v, written) for k, v in node.items() if not (drop and k == "original")}


def _plain(value: object) -> JsonValue:
    if isinstance(value, BaseModel):
        return cast(JsonValue, value.model_dump(mode="json", exclude_none=True, exclude_defaults=True))
    return cast(JsonValue, value)


def _once(tx: Transaction, changed: Iterable[str]) -> None:
    """What stood on both records stands on one now, so it names it once."""
    for key in changed:
        if "/" in key or "-" not in key or not key.rpartition("-")[2].isdigit():
            continue  # a list or a text of the website
        try:
            entity = tx.get(parse_id(key))
        except RodokmenError as exc:
            if exc.code != "not_found":
                raise
            continue
        evidence = cast(tuple[object, ...], getattr(entity, "evidence", ()))
        refs = [e for e in evidence if isinstance(e, EvidenceRef)]
        whole = {e.record for e in refs if e.persona is not None}
        once = tuple(
            e for e in dict.fromkeys(evidence)
            if not (isinstance(e, EvidenceRef) and e.persona is None and e.record in whole)
        )  # fmt: skip
        if once != evidence:
            tx.put(evolve(entity, evidence=once))


def _remove(tx: Transaction, old: EntityId, new: EntityId) -> None:
    tx.delete(old)
    tx.add_redirect(IdRedirect.model_validate({"old": old, "new": (new,), "note": _NOTE}))
