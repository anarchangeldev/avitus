"""The difference between what a tree should have in the project (`wanted`) and what is there (`stored_tree`).

Of a record an import owns `locator.external_ref`, `locator.external_uid` and `state`, and it adds files; of a persona
`names`, `details`, `relations` and `note`. Values are compared as the entity files have them. Nothing is deleted.
"""

import json
from collections.abc import Collection, Iterable, Mapping
from typing import Final

from pydantic import JsonValue

from rodokmen.exchange.foreign import Fields, as_json, foreign, foreign_fields
from rodokmen.exchange.matching import (
    Matches,
    match_tree,
    with_former_number,
    without_ambiguous_uids,
    without_former_number,
)
from rodokmen.exchange.stored_tree import StoredTree
from rodokmen.exchange.surnames import SurnamePlan
from rodokmen.exchange.tree_media import TreeMedia
from rodokmen.exchange.wanted import PersonaKey, WantedPersona, WantedRecord
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import DetailKind, ParentKind, PersonaRole, RecordKind, RecordState
from rodokmen.model.ids import EntityId, MediaId, PersonaId, PersonId, RecordId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import ImportCounts, Persona, Record, Source
from rodokmen.model.values import DateDetail, PersonaRelation, SexDetail
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft

_PARTNERS: Final = (PersonaRole.HUSBAND, PersonaRole.WIFE)
_EMPTY: Final[Fields] = {"details": [], "relations": [], "note": None, "died": False}
_LISTED: Final = 20  # IDs in one warning


class TreeChanges:
    """Compares once when made; surnames get their IDs or keys only in `drafts` and `updates`, so that a surname no
    written persona needs is not registered."""

    def __init__(self, store: Store, source: SourceId, wanted: Iterable[WantedRecord], media: TreeMedia) -> None:
        self._store = store
        self._source = source
        self._media = media
        self._stored = StoredTree(store, source)
        self._wanted = without_ambiguous_uids(tuple(wanted))
        self.matches = match_tree(self._wanted, self._stored)
        self.person_of = self._stored.person_of
        self._record_of = self.matches.record_of
        self._numbers = {w.xref for w in self._wanted}
        self._living = _Living(self._wanted, self.matches, self._stored)
        self._ref_of = self._persona_refs()
        self._new_records: list[Draft] = []
        self._new_personas: list[tuple[str, Fields]] = []
        self._changes: dict[EntityId, tuple[Record | Persona | MediaFile, Fields]] = {}
        self.edited: list[PersonaId] = []  # changed here although somebody edited them by hand
        self._number_of = {record.id: xref for xref, record in self._record_of.items()}
        self._updated: set[RecordId] = set()
        self._removed = 0
        self._kept: list[str] = []
        self._overwritten: list[str] = []
        self._replaced: list[str] = []
        self._left: list[str] = []
        self._detached: list[str] = []
        self._elsewhere: list[str] = []  # photos of the living that this tree did not bring
        self._texts: list[str] = []  # what is about the living and has a text written by hand
        for w in self._wanted:
            self._record(w)
        self._missing_records()

    # ------------------------------------------------------------ results

    def surname_texts(self) -> list[str]:
        """Every surname waiting for its ID, as many times as it is used."""
        written = [fields for _, fields in (*self._new_personas, *self._changes.values())]
        return [text for fields in written for name in _names(fields) if (text := _unregistered(name)) is not None]

    def drafts(self, surnames: SurnamePlan) -> tuple[Draft, ...]:
        personas = (
            Draft(kind=EntityKind.PERSONA, key=key, data=_with_surnames(fields, surnames))
            for key, fields in self._new_personas
        )
        return (*self._new_records, *personas)

    def updates(self, surnames: SurnamePlan) -> tuple[Update, ...]:
        return tuple(Update(id=id, set=_with_surnames(fields, surnames)) for id, (_, fields) in self._changes.items())

    def based_on(self) -> tuple[Source | Record | Persona | MediaFile, ...]:
        """What the updates were computed from, the source too: every import adds its run there."""
        return (self._stored.source, *(entity for entity, _ in self._changes.values()))

    def counts(self, *, surnames_new: int) -> ImportCounts:
        updated = len(self._updated & self._number_of.keys())  # not those the file no longer has
        return ImportCounts(
            records_new=len(self._new_records),
            records_updated=updated,
            records_unchanged=len(self._record_of) - updated,
            records_removed=self._removed,
            personas_new=len(self._new_personas),
            surnames_new=surnames_new,
        )

    def warnings(self) -> tuple[str, ...]:
        """In Czech, with IDs only: names of people do not belong to an output that may be logged."""
        texts = (
            ("Ručně upravené persony zůstaly, jak jsou; strom u nich má něco jiného", self._kept),
            ("Ručně upravené persony jsem zkrátil, protože je to teď žijící člověk", self._overwritten),
            (
                "V rodině je teď jiný partner, ale persona je ztotožněná s osobou; nechal jsem ji, zkontroluj to",
                self._replaced,
            ),
            (
                "Pod číslem těchto ztotožněných zápisů má strom jiné jméno a rok narození nesedí nebo není známý; může "
                "to být někdo jiný, proto zápisy zůstaly, jak byly, a údaje ze stromu u nich zapsané nejsou",
                [str(self._record_of[xref].id) for xref in sorted(self.matches.kept)],
            ),
            ("Texty psané ručně u zápisů o žijících zůstaly, projdi je", self._texts),
            ("Partner už v rodině není, jeho persona zůstala jen se jménem", self._left),
            ("Fotky lidí, kteří jsou teď žijící, jsem od zápisů odpojil; soubory v projektu zůstaly", self._detached),
            ("Fotky žijících, které nejsou z tohoto stromu, zůstaly u zápisů, projdi je", self._elsewhere),
        )
        found = [f"{text}: {_listed(list(dict.fromkeys(ids)))}" for text, ids in texts if ids]
        if self.matches.renumbered:
            found.append(
                f"Zápisy s jiným číslem ve stromu, poznané podle _UID nebo partnerů: {self.matches.renumbered}"
            )
        return tuple(found)

    # ------------------------------------------------------------ comparing

    def _persona_refs(self) -> dict[PersonaKey, str]:
        """The ID of every wanted persona, or the key of its draft."""
        refs: dict[PersonaKey, str] = {}
        for w in self._wanted:
            record = self._record_of.get(w.xref)
            for p in w.personas:
                stored = None if record is None else self._stored.personas(record.id).get(p.role)
                refs[w.xref, p.role] = f"@vy_{len(refs) + 1}" if stored is None else str(stored.id)
        return refs

    def _record(self, w: WantedRecord) -> None:
        if w.xref in self.matches.kept:
            return
        record = self._record_of.get(w.xref)
        media = self._media.refs(w.media)
        if record is None:
            key = f"@ci_{len(self._new_records) + 1}"
            self._new_records.append(_record_draft(key, w, self._source, media))
            for p in w.personas:
                self._new_personas.append((self._ref_of[w.xref, p.role], self._persona_draft(p, key)))
            return
        fields = self._record_changes(record, w, media)
        if fields:
            self._change(record, fields)
        stored = self._stored.personas(record.id)
        for p in w.personas:
            if p.role in stored:
                self._persona(stored[p.role], p)
            else:
                self._new_personas.append((self._ref_of[w.xref, p.role], self._persona_draft(p, str(record.id))))
                self._updated.add(record.id)
        for role in _PARTNERS:
            if role in stored and role not in {p.role for p in w.personas}:
                private = any(p.private for p in w.personas) or self._living.is_partner(stored[role])
                self._clear(stored[role], private=private, left=True)
                self._set_number(stored[role], self._own_number(stored[role]))

    def _record_changes(self, record: Record, w: WantedRecord, media: list[str]) -> Fields:
        old = _fields(as_json(record).get("locator"))
        locator = {**old, **_locator(w)}
        if isinstance(text := locator.pop("text", None), str) and (text := without_former_number(text)):
            locator["text"] = text
        fields: Fields = {}
        if locator != old:
            fields["locator"] = locator
        if record.state is not RecordState.CURRENT:
            fields["state"] = RecordState.CURRENT.value
        kept = [str(id) for id in record.media]
        private = any(p.private for p in w.personas)
        if private:
            self._check_texts(record)
        if private or w.may_show_living:
            kept = [str(id) for id in record.media if not self._detach(id)]
        files: list[JsonValue] = [*dict.fromkeys((*kept, *media))]
        if files != [str(id) for id in record.media]:
            fields["media"] = files
        return fields

    def _check_texts(self, record: Record) -> None:
        """An import writes neither of them, so they are not its to delete."""
        if record.summary is not None or record.note is not None:
            self._texts.append(str(record.id))

    def _detach(self, id: MediaId) -> bool:
        """Whether the photo goes from the record of somebody living; its title from the tree goes then too."""
        media = self._store.get_as(MediaFile, id)
        if not self._stored.is_imported(media.attribution):
            self._elsewhere.append(str(id))
            return False
        self._detached.append(str(id))
        if media.found is not None:
            if self._stored.is_by_hand(media.attribution):
                self._texts.append(str(id))
            else:
                self._change(media, {"found": None})
        return True

    def _persona(self, stored: Persona, wanted: WantedPersona) -> None:
        """Change what differs. A persona somebody edited stays as it is, unless it says about the living more than it
        may; a persona identified with one partner of a family does not become the persona of another one."""
        old = {"names": [], **_EMPTY, **as_json(stored)}
        new = self._persona_fields(wanted, stored)
        new["names"] = [*_known_names(_names(new), _names(old))]
        replaced = self._is_replaced(stored, wanted)
        private = wanted.private or (replaced and self._living.is_partner(stored))
        may_not_stay = private and _says_more_than_living_may(stored, restricted=wanted.restricted)
        if wanted.role in _PARTNERS:
            stays = replaced or (self._stored.is_edited(stored) and not self._is_person(stored, wanted))
            self._set_number(stored, self._own_number(stored) if stays else self._number(wanted))
        if replaced:
            self._replaced.append(str(stored.id))
            if not may_not_stay:
                return
            new = {**_EMPTY, "relations": old["relations"]}
        changed = {field: value for field, value in new.items() if not _same(field, value, old[field])}
        if not changed:
            return
        if self._stored.is_edited(stored):
            if not may_not_stay:
                self._kept.append(f"{stored.id} ({', '.join(changed)})")
                return
            changed.pop("names", None)  # a name may stay, so the one corrected by hand does
            if not changed:
                return
            self._overwritten.append(str(stored.id))
        self._change(stored, changed)

    def _own_number(self, partner: Persona) -> str | None:
        """The present number of the person a persona of a family was made from, when the tree does not have it there
        any more. None when somebody else has the number now."""
        number = partner.locator.external_ref if partner.locator is not None else None
        record = self._stored.record_of_partner(partner)
        if record is not None and record in self._number_of:
            return self._number_of[record]
        return None if number in self._numbers else number

    def _number(self, wanted: WantedPersona) -> str | None:
        """None when the record with the number is of somebody else (`Matches.kept`): it would lead to them."""
        return None if wanted.person in self.matches.kept else wanted.person

    def _set_number(self, partner: Persona, number: str | None) -> None:
        """Ours to write also when somebody edited the persona: nobody sees it, and the edit stays."""
        old = _fields(as_json(partner).get("locator"))
        locator = {field: v for field, v in old.items() if field != "external_ref"}
        if number is not None:
            locator["external_ref"] = number
        if locator != old:
            self._change(partner, {"locator": locator or None})

    def _is_person(self, partner: Persona, wanted: WantedPersona) -> bool:
        """Whether the persona of a family was made from the individual the family has there now."""
        if wanted.person in self.matches.kept:
            return False
        record = self._record_of.get(wanted.person)
        own = self._stored.record_of_partner(partner)
        if own is not None:
            return record is not None and own == record.id
        principal = self._stored.principal(record) if record is not None else None
        if principal is not None and self._stored.are_same(partner, principal):
            return True
        return partner.names[0].original == wanted.names[0].original

    def _is_replaced(self, stored: Persona, wanted: WantedPersona) -> bool:
        """The stored persona is identified and the tree has somebody else in its place: the principal of the present
        partner is identified with another person or, when it is with nobody, was called otherwise."""
        person = self._stored.person_of.get(stored.id)
        if person is None or wanted.role not in _PARTNERS:
            return False
        if wanted.person in self.matches.kept:
            return True
        record = self._record_of.get(wanted.person)
        principal = self._stored.personas(record.id).get(PersonaRole.PRINCIPAL) if record is not None else None
        present: PersonId | None = self._stored.person_of.get(principal.id) if principal is not None else None
        if present is not None:
            return present != person
        own = self._stored.record_of_partner(stored)
        if own is not None and own != (record.id if record is not None else None):
            return True
        called = [wanted.names[0].original, *([principal.names[0].original] if principal is not None else [])]
        return stored.names[0].original not in called

    def _clear(self, stored: Persona, *, private: bool, left: bool) -> None:
        """Take back what the persona of a family says beside its names: the partner has left the family, or somebody
        of a family the tree no longer has is living."""
        old = {**_EMPTY, **as_json(stored)}
        changed = {field: v for field, v in _EMPTY.items() if old[field] != v and (left or field != "relations")}
        if not changed:
            return
        if self._stored.is_edited(stored):
            if not (private and _says_more_than_living_may(stored)):
                self._kept.append(f"{stored.id} ({', '.join(changed)})")
                return
            self._overwritten.append(str(stored.id))
        elif left:
            self._left.append(str(stored.id))
        self._change(stored, changed)

    def _missing_records(self) -> None:
        """What the file no longer has is marked. A number somebody else has now is given up: it must be unique."""
        found = {record.id for record in self._record_of.values()}
        for record in self._stored.records:
            if record.id in found:
                continue
            fields: Fields = {}
            if record.state is RecordState.CURRENT:
                fields["state"] = RecordState.REMOVED_IN_SOURCE.value
                self._removed += 1
            number = record.locator.external_ref
            if number is not None and number in self._numbers:
                locator = _fields(as_json(record).get("locator"))
                del locator["external_ref"]
                if record.locator.external_uid is None:
                    locator["text"] = with_former_number(record.locator.text, number)
                fields["locator"] = locator
            if fields:
                self._changes[record.id] = (record, fields)
            partners = [p for role, p in self._stored.personas(record.id).items() if role in _PARTNERS]
            private = self._living.is_family(partners)
            if private:
                self._check_texts(record)
            for partner in partners:
                self._set_number(partner, self._own_number(partner))
                if private:
                    self._clear(partner, private=True, left=False)

    def _change(self, entity: Record | Persona | MediaFile, fields: Fields) -> None:
        self._changes.setdefault(entity.id, (entity, {}))[1].update(fields)
        if isinstance(entity, Record):
            self._updated.add(entity.id)
        if not isinstance(entity, Persona):
            return
        self._updated.add(entity.record)
        if self._stored.is_edited(entity) and entity.id not in self.edited:
            self.edited.append(entity.id)

    # ------------------------------------------------------------ personas as JSON

    def _persona_draft(self, wanted: WantedPersona, record: str) -> Fields:
        own = self._number(wanted) if wanted.role in _PARTNERS else None
        number: Fields = {} if own is None else {"locator": {"external_ref": own}}
        return {"record": record, "role": wanted.role.value, **number, **self._persona_fields(wanted)}

    def _persona_fields(self, wanted: WantedPersona, stored: Persona | None = None) -> Fields:
        """The fields an import owns, surnames without their register IDs. A relation to a number whose record is of
        somebody else (`Matches.kept`) is not stored; one that was there before is about that other person and stays."""
        relations: list[JsonValue] = [
            as_json(r) | {"to": self._ref_of[r.to]} for r in wanted.relations if r.to[0] not in self.matches.kept
        ]
        if stored is not None:
            others = {self._ref_of[r.to] for r in wanted.relations if r.to[0] in self.matches.kept}
            retained = [r for r in stored.relations if r.to in others]
            if wanted.private:
                retained = [r if _is_plain(r) else evolve(r, pedigree=ParentKind.UNKNOWN) for r in retained]
            relations += map(as_json, retained)
        return {
            "names": [foreign(as_json(name)) for name in wanted.names],
            "details": [foreign(as_json(detail)) for detail in wanted.details],
            "relations": relations,
            "note": foreign(wanted.note),
            "died": wanted.died,
        }


class _Living:
    """Who of the stored people is living according to the new file."""

    def __init__(self, wanted: Iterable[WantedRecord], matches: Matches, stored: StoredTree) -> None:
        self._stored = stored
        self._principals: list[Persona] = []
        for w in wanted:
            record = matches.record_of.get(w.xref)
            if record is None or w.kind is not RecordKind.FAMILY_TREE_PERSON or w.xref in matches.kept:
                continue
            if w.personas[0].private and (principal := stored.principal(record)) is not None:
                self._principals.append(principal)

    def is_partner(self, partner: Persona) -> bool:
        return any(self._stored.are_same(partner, p) for p in self._principals)

    def is_family(self, partners: Collection[Persona]) -> bool:
        """A partner or a child of theirs is living."""
        return any(map(self.is_partner, partners)) or any(
            self._stored.has_parents(p, partners) for p in self._principals
        )


def _record_draft(key: str, wanted: WantedRecord, source: SourceId, media: list[str]) -> Draft:
    data: Fields = {"source": str(source), "kind": wanted.kind.value, "locator": _locator(wanted)}
    if media:
        data["media"] = [*media]
    return Draft(kind=EntityKind.RECORD, key=key, data=data)


def _locator(wanted: WantedRecord) -> Fields:
    """A UID the file does not have is not mentioned: the one we know stays."""
    uid = {"external_uid": wanted.uid} if wanted.uid else {}
    return foreign_fields({"external_ref": wanted.xref, **uid})


def _same(field: str, new: JsonValue, old: JsonValue) -> bool:
    """Relations have no order: families may come in the file in another one."""
    if field == "relations" and isinstance(new, list) and isinstance(old, list):
        return sorted(map(_canonical, new)) == sorted(map(_canonical, old))
    return new == old


def _canonical(value: JsonValue) -> str:
    return json.dumps(value, sort_keys=True)


def _is_plain(relation: PersonaRelation) -> bool:
    return relation.pedigree in (None, ParentKind.BIOLOGICAL, ParentKind.UNKNOWN)


def _says_more_than_living_may(persona: Persona, *, restricted: bool = False) -> bool:
    """More than names, sex, the year of birth (if not `restricted`) and plain links: a pedigree would tell of an
    adoption."""
    if not all(map(_is_plain, persona.relations)):
        return True
    return (
        persona.died
        or persona.note is not None
        or not all(
            isinstance(d, SexDetail)
            or (
                not restricted
                and isinstance(d, DateDetail)
                and d.kind is DetailKind.BIRTH_DATE
                and d.value.start is not None
                and all(p is None or p.month is None for p in (d.value.start, d.value.end))
                and d.value.original == format_cs(d.value)
            )
            for d in persona.details
        )
    )


def _listed(ids: list[str]) -> str:
    rest = f" a dalších {len(ids) - _LISTED}" if len(ids) > _LISTED else ""
    return ", ".join(ids[:_LISTED]) + rest


def _fields(value: JsonValue) -> Fields:
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------- surnames


def surname_drafts(plan: SurnamePlan) -> tuple[Draft, ...]:
    return tuple(
        Draft(kind=EntityKind.SURNAME, key=new.key, data={"name": new.name, "stems": [*new.stems]}) for new in plan.new
    )


def _names(persona: Mapping[str, JsonValue]) -> list[Fields]:
    names = persona.get("names", [])
    assert isinstance(names, list)
    return [_fields(name) for name in names]


def _known_names(new: list[Fields], old: list[Fields]) -> list[Fields]:
    """A name the persona has already is taken from there, with the register ID it has. That covers a surname without
    any letter (`?`), which the conversion registered and an import does not."""

    def same(a: Fields, b: Fields) -> bool:
        if any(a.get(field) != b.get(field) for field in ("original", "kind", "given")):
            return False
        surname, stored = a.get("surname"), b.get("surname")
        return surname == stored or (surname is None and isinstance(stored, str) and not surname_stem(stored))

    return [next((o for o in old if same(n, o)), n) for n in new]


def _unregistered(name: Fields) -> str | None:
    """The surname of a name that has no register ID yet."""
    surname = name.get("surname")
    return surname if isinstance(surname, str) and "surname_id" not in name else None


def _with_surnames(persona: Fields, plan: SurnamePlan) -> Fields:
    if "names" not in persona:
        return persona
    names: list[JsonValue] = []
    for name in _names(persona):
        text = _unregistered(name)
        names.append(name if text is None else name | {"surname_id": str(plan.ref_of[text])})
    return {**persona, "names": names}
