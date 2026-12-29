"""What a project of the original skill has beside the people: the records with their transcripts and pictures, which of
them prove what, places, leads, the diary and the stories, as one finding.

The people are in the database already, from the GEDCOM of the old project (`own_tree`). The old project says how sure
it is of a person as a whole. Here every fact has a certainty of its own, so `documented` is only what one of the
person's records is about: a birth proved by a record of baptism of that year, and so on. The other facts of such a
person are `probable`, because the old project does not say what they stand on.
"""

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Final, cast

from pydantic import JsonValue

from rodokmen.exchange.foreign import Fields, as_json, foreign_text
from rodokmen.exchange.old_files import CopiedFiles
from rodokmen.exchange.old_project import DiaryRow, OldPerson, OldProject, OldRecord, Section
from rodokmen.exchange.stored_tree import StoredTree
from rodokmen.model.conclusions import AttributeFact, Couple, EventFact, NameFact, ParentChild, Person
from rodokmen.model.dates import GenDate
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoordsSource,
    CoupleEventKind,
    FactKind,
    IdentificationState,
    LeadKind,
    LeadState,
    MediaKind,
    NameKind,
    NoteKind,
    PersonaRole,
    PlaceKind,
    RecordKind,
    RepositoryKind,
    RequestState,
    SearchResult,
    Sex,
    SiteTextKey,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.ids import PersonId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.values import PlaceRef
from rodokmen.queries.facts import AnyFact, candidate_facts
from rodokmen.rules.privacy import LivingLimits, is_private_in
from rodokmen.storage.store import Store
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding
from rodokmen.write.media import media_draft

_RECORD_KINDS: Final = {
    "N": RecordKind.BIRTH,
    "O": RecordKind.MARRIAGE,
    "Z": RecordKind.DEATH,
    "I": RecordKind.INDEX,
    "S": RecordKind.CENSUS,
}
_SOURCE_KINDS: Final = {
    "N": SourceKind.PARISH_REGISTER,
    "O": SourceKind.PARISH_REGISTER,
    "Z": SourceKind.PARISH_REGISTER,
    "I": SourceKind.INDEX,
    "S": SourceKind.CENSUS,
}
_CERTAINTY: Final = {
    "doc": Certainty.PROBABLE,  # of what no record of the person is about
    "prob": Certainty.PROBABLE,
    "fam": Certainty.FAMILY,
    "mh": Certainty.FOREIGN_TREE,
}
_WEAKER: Final = (Certainty.DOCUMENTED, Certainty.PROBABLE, Certainty.FAMILY, Certainty.FOREIGN_TREE)
_BIRTHS: Final = (FactKind.BIRTH, FactKind.BAPTISM)
_DEATHS: Final = (FactKind.DEATH, FactKind.BURIAL)
_OWN_ROLES: Final = (PersonaRole.CHILD, PersonaRole.GROOM, PersonaRole.BRIDE, PersonaRole.DECEASED)
_LINK: Final = re.compile(r"\[([^\]]*)\]\((/[^)\s]*)\)")
_PUBLIC_AFTER: Final = 100  # years: a picture of a younger record waits for the user to say it may be shown
_RESULTS: Final = (  # the first that fits; the words of the old diary
    (re.compile(r"nedostupn|není online|nejde otevřít|zablokov", re.IGNORECASE), SearchResult.UNAVAILABLE),
    (re.compile(r"částečn", re.IGNORECASE), SearchResult.PARTIAL),
    (re.compile(r"nenalez|nenaš|negativ|bez nálezu|žádn", re.IGNORECASE), SearchResult.NOT_FOUND),
    (re.compile(r"pozitiv|nalez|nález|našel|našl|doložen|potvrzen", re.IGNORECASE), SearchResult.FOUND),
)


class OldTransfer:
    """Builds the finding; `lost` says what of the old project could not be taken over as it was."""

    def __init__(
        self, store: Store, old: OldProject, tree: SourceId, files: CopiedFiles, limits: LivingLimits, today: date
    ) -> None:
        self._store, self._old, self._files, self._limits, self._today = store, old, files, limits, today
        self._people = _people_by_number(store, tree)
        numbers = {*old.people, *old.same}  # the second number of an ancestor needs no line of its own
        self._of_number = {k: self._people[main] for k in numbers if (main := old.main_number(k)) in self._people}
        self._persons = {k: p for k, p in old.persons().items() if k in self._people}
        self._records = {r.key: r for r in old.records}
        self._record_keys = {key: f"@ci_{n}" for n, key in enumerate(self._records, start=1)}
        self._drafts: list[Draft] = []
        self._media: dict[Path, str] = {}  # the file -> its key
        self._contents: dict[str, str] = {}  # sha256 -> the key
        self._own: dict[tuple[PersonId, FactKind], Fields] = {}  # the record a birth or a death is proved by
        self._any_own: dict[PersonId, Fields] = {}
        self._weddings: dict[tuple[PersonId, int], Fields] = {}  # by the year
        self.lost: list[str] = []

    def finding(self) -> Finding:
        self._add_sources()
        self._add_pictures()
        self._add_records()
        self._add_personas()
        self._add_places()
        self._add_relatives_and_notes()
        self._add_leads()
        self._add_diary()
        self._add_texts()
        updates = (
            *self._persons_updates(),
            *self._facts(),
            *self._parents(),
            *self._couples(),
            *self._surnames(),
            *self._intro(),
        )
        return Finding(drafts=tuple(self._drafts), updates=updates)

    # ---------------------------------------------------------------- sources and records

    def _add_sources(self) -> None:
        kinds: dict[str, Counter[str]] = {}
        for record in self._records.values():
            kinds.setdefault(record.volume, Counter())[record.kind] += 1
        archives = dict.fromkeys(v.archive for v in self._old.volumes.values() if v.archive)
        self._archives = {name: f"@ar_{n}" for n, name in enumerate(archives, start=1)}
        for name, key in self._archives.items():
            self._add(EntityKind.REPOSITORY, key, {"kind": RepositoryKind.ARCHIVE.value, "name": _plain(name)})
        self._volumes = {v: f"@zd_{n}" for n, v in enumerate(dict.fromkeys((*self._old.volumes, *kinds)), start=1)}
        for volume, key in self._volumes.items():
            known = self._old.volumes.get(volume)
            if known is None:
                self.lost.append(f"svazek „{volume}“ není ve svazky.json, pramen má jen toto označení")
            most = kinds[volume].most_common(1)[0][0] if volume in kinds else (known.title[:1] if known else "")
            title = (known.title if known else "") or volume or "Pramen neuveden"
            note = (
                "; ".join(
                    text for text in (known.description, f"portál: {known.portal}" if known.portal else "") if text
                )
                if known
                else ""
            )
            data: Fields = {
                "kind": _SOURCE_KINDS.get(most, SourceKind.OTHER).value,
                "title": _plain(title),
                "quality": SourceQuality.ORIGINAL.value,
            }
            if known and known.archive:
                data["repository"] = self._archives[known.archive]
            if known and (url := _url(known.url)):
                data["url"] = url
            if note:
                data["note"] = _plain(note)
            self._add(EntityKind.SOURCE, key, data)

    def _add_pictures(self) -> None:
        for record in self._records.values():
            key = self._add_file(self._files.pictures.get(record.key), MediaKind.CROP, record.title, record)
            framed = self._files.framed.get(record.key)
            if key is not None and framed is not None:
                self._add_file(framed, MediaKind.FRAME, record.title, record, derived_from=key)
        for document in self._old.documents:
            kind = _document_kind(document.picture, len(document.people))
            self._add_file(self._files.pictures.get(document.picture), kind, document.caption, caption=True)
        for file in self._files.others:
            self._add_file(file, MediaKind.DOCUMENT, "ze starého projektu")

    def _add_file(
        self,
        file: Path | None,
        kind: MediaKind,
        found: str,
        record: OldRecord | None = None,
        *,
        derived_from: str | None = None,
        caption: bool = False,
    ) -> str | None:
        if file is None:
            return None
        if file in self._media:
            return self._media[file]
        year = _year(_date(record.date)) if record else None
        draft = media_draft(
            self._store.root,
            file,
            kind,
            found=_plain(found) or None,
            why=None,
            derived_from=None,
            region=None,
            publish=year is not None and year <= self._today.year - _PUBLIC_AFTER,
            origin=_url(record.url) if record else None,
        )
        data = cast(Fields, draft.data)
        sha256 = str(data["sha256"])
        if sha256 not in self._contents:
            key = f"@so_{len(self._contents) + 1}"
            if derived_from is not None:
                data["derived_from"] = derived_from
            if caption and found:
                data["caption"] = _plain(found)
            self._add(EntityKind.MEDIA, key, data)
            self._contents[sha256] = key
        self._media[file] = self._contents[sha256]
        return self._media[file]

    def _add_records(self) -> None:
        for old, record in self._records.items():
            data: Fields = {
                "source": self._volumes[record.volume],
                "kind": _RECORD_KINDS.get(record.kind, RecordKind.OTHER).value,
                "locator": {k: _plain(v) for k, v in (("frame", record.frame), ("external_ref", old)) if v},
                "title": _plain(record.title) or old,
            }
            if record.date:
                data["date"] = as_json(_date(record.date))
            if record.summary:
                data["summary"] = _plain(record.summary)
            if url := _url(record.url):
                data["url"] = url
            elif record.url:
                self.lost.append(f"zápis {old}: „{record.url}“ není odkaz")
            text = self._old.transcripts.get(old)
            if text is not None and (text.original or text.czech):
                parts = (("original", text.original), ("czech", text.czech))
                data["transcript"] = {k: foreign_text(v) for k, v in parts if v}
            files = (self._files.pictures.get(old), self._files.framed.get(old))
            media = dict.fromkeys(self._media[f] for f in files if f is not None)
            if media:
                data["media"] = list(media)
            self._add(EntityKind.RECORD, self._record_keys[old], data)

    # ---------------------------------------------------------------- who is in the records

    def _add_personas(self) -> None:
        number = 0
        for k, person in self._persons.items():
            for old in dict.fromkeys(person.records):
                if old not in self._records:
                    self.lost.append(f"{person.name}: zápis {old} není v zaznamy.json")
                    continue
                number += 1
                self._add_persona(f"@vy_{number}", k, person, self._records[old])
        for relative in self._old.relatives:
            self.lost += [
                f"{relative.name}: zápis {r} není v zaznamy.json" for r in relative.records if r not in self._records
            ]

    def _add_persona(self, key: str, number: int, person: OldPerson, record: OldRecord) -> None:
        id = self._people[number]
        role, year = self._role(number, record)
        name = _plain(re.sub(r"\s*\(\?\)", "", person.name)) or "?"
        evidence: Fields = {"record": self._record_keys[record.key], "persona": key}
        self._add(
            EntityKind.PERSONA,
            key,
            {
                "record": evidence["record"],
                "role": role.value,
                "names": [self._name(id, name) | ({"uncertain": True} if "(?)" in person.name else {})],
                "note": "Jméno podle rodokmenu ve starém projektu, v zápisu může být psané jinak.",
            },
        )
        certainty = Certainty.DOCUMENTED if person.status == "doc" else _CERTAINTY.get(person.status, Certainty.FAMILY)
        self._add(
            EntityKind.IDENTIFICATION,
            None,
            {
                "persona": key,
                "person": str(id),
                "state": IdentificationState.ACCEPTED.value,
                "certainty": certainty.value,
                "reason": "starý projekt vede tenhle zápis mezi doklady osoby",
            },
        )
        if role in _OWN_ROLES:
            self._any_own.setdefault(id, evidence)
        if role is PersonaRole.CHILD:
            self._own.setdefault((id, FactKind.BIRTH), evidence)
        elif role is PersonaRole.DECEASED:
            self._own.setdefault((id, FactKind.DEATH), evidence)
        elif role in (PersonaRole.GROOM, PersonaRole.BRIDE) and year is not None:
            self._weddings.setdefault((id, year), evidence)

    def _name(self, id: PersonId, name: str) -> Fields:
        """With the parts and the entry in the register of surnames the person got from the GEDCOM."""
        known = next((f.value.name for f in self._names_of(id)), None)
        parts = {"given": known.given, "surname": known.surname, "surname_id": known.surname_id} if known else {}
        return {"original": name, **{k: str(v) for k, v in parts.items() if v}}

    def _names_of(self, id: PersonId) -> tuple[NameFact, ...]:
        return tuple(f for f in candidate_facts(self._store, id, FactKind.NAME) if isinstance(f, NameFact))

    def _role(self, number: int, record: OldRecord) -> tuple[PersonaRole, int | None]:
        """What the person is in the record, as far as the year says it; nothing is guessed from a name."""
        id, year = self._people[number], _year(_date(record.date))
        if year is None:
            return PersonaRole.MENTION, None
        if record.kind == "N":
            if year in self._years(id, _BIRTHS):
                return PersonaRole.CHILD, year
            if self._is_birth_of_child(number, record, year):
                return (PersonaRole.FATHER if self._sex(id) is Sex.M else PersonaRole.MOTHER), year
        if record.kind == "Z" and year in self._years(id, _DEATHS):
            return PersonaRole.DECEASED, year
        if record.kind == "O" and year in self._wedding_years.get(id, ()):
            return (PersonaRole.GROOM if self._sex(id) is Sex.M else PersonaRole.BRIDE), year
        return PersonaRole.MENTION, year

    def _is_birth_of_child(self, number: int, record: OldRecord, year: int) -> bool:
        """The child itself has the record too and was born that year."""
        numbers = [number, *(a for a, main in self._old.same.items() if main == number)]
        children = {self._old.main_number(n // 2) for n in numbers if n > 1}
        return any(
            c in self._persons
            and record.key in self._persons[c].records
            and year in self._years(self._people[c], _BIRTHS)
            for c in children
        )

    def _years(self, id: PersonId, kinds: Iterable[FactKind]) -> set[int]:
        dates = (
            f.value.date for kind in kinds for f in candidate_facts(self._store, id, kind) if isinstance(f, EventFact)
        )
        return {y for d in dates if (y := _year(d)) is not None}

    def _sex(self, id: PersonId) -> Sex:
        return self._store.get_as(Person, id).sex

    @cached_property
    def _all_couples(self) -> tuple[Couple, ...]:
        return tuple(c for c in self._store.iter(EntityKind.COUPLE) if isinstance(c, Couple))

    @cached_property
    def _wedding_years(self) -> Mapping[PersonId, set[int]]:
        found: dict[PersonId, set[int]] = {}
        for couple in self._all_couples:
            years = {
                y for e in couple.events if e.kind is CoupleEventKind.MARRIAGE and (y := _year(e.date)) is not None
            }
            for partner in couple.partners:
                found.setdefault(partner, set()).update(years)
        return found

    # ---------------------------------------------------------------- what the records prove

    @cached_property
    def _status(self) -> Mapping[PersonId, str]:
        return {self._people[k]: p.status for k, p in self._persons.items()}

    def _unproved(self, *people: PersonId) -> Certainty:
        """The least sure of them."""
        found = (_CERTAINTY.get(self._status.get(p, ""), Certainty.FAMILY) for p in people)
        return max(found, key=_WEAKER.index)

    def _all_documented(self, *people: PersonId) -> bool:
        return all(self._status.get(p) == "doc" for p in people)

    def _facts(self) -> Iterator[Update]:
        for id in self._people.values():
            for kind in FactKind:
                for fact in candidate_facts(self._store, id, kind):
                    yield self._fact(fact)

    def _fact(self, fact: AnyFact) -> Update:
        proof = self._proof_of(fact)
        certainty = Certainty.DOCUMENTED if proof and self._all_documented(fact.person) else self._unproved(fact.person)
        said: Fields = {"certainty": certainty.value}
        if isinstance(fact, EventFact | AttributeFact) and (place := self._place(fact.value.place)) is not None:
            value = as_json(fact.value)
            value["place"] = place
            said["value"] = value
        return Update(id=fact.id, set=said, append={"evidence": (proof,)} if proof else {})

    def _proof_of(self, fact: AnyFact) -> Fields | None:
        if isinstance(fact, NameFact):
            is_own = fact.value.name.kind is not NameKind.MARRIED
            return self._any_own.get(fact.person) if is_own else None
        if fact.kind in _BIRTHS:
            return self._own.get((fact.person, FactKind.BIRTH))
        if fact.kind in _DEATHS:
            return self._own.get((fact.person, FactKind.DEATH))
        return None

    def _parents(self) -> Iterator[Update]:
        """The record of a birth names the parents."""
        for link in self._store.iter(EntityKind.PARENT_CHILD):
            assert isinstance(link, ParentChild)
            proof = self._own.get((link.child, FactKind.BIRTH))
            if proof is not None and self._all_documented(link.parent, link.child):
                yield Update(id=link.id, set={"certainty": Certainty.DOCUMENTED.value}, append={"evidence": (proof,)})
            else:
                yield Update(id=link.id, set={"certainty": self._unproved(link.parent, link.child).value})

    def _couples(self) -> Iterator[Update]:
        for couple in self._all_couples:
            proofs: list[JsonValue] = []
            events: list[JsonValue] = []
            is_sure = self._all_documented(*couple.partners)
            unproved = self._unproved(*couple.partners).value
            for event in couple.events:
                year = _year(event.date)
                found = [p for who in couple.partners if year is not None and (p := self._weddings.get((who, year)))]
                said = as_json(event)
                said["certainty"] = Certainty.DOCUMENTED.value if found and is_sure else unproved
                said["evidence"] = [*cast(list[JsonValue], said.get("evidence", [])), *found]
                if (place := self._place(event.place)) is not None:
                    said["place"] = place
                events.append(said)
                proofs += found
            yield Update(
                id=couple.id,
                set={
                    "certainty": Certainty.DOCUMENTED.value if proofs and is_sure else unproved,
                    **({"events": events} if events else {}),
                },
                append={"evidence": tuple(proofs)} if proofs else {},
            )

    def _persons_updates(self) -> Iterator[Update]:
        media: dict[PersonId, dict[str, None]] = {}
        for document in self._old.documents:
            file = self._files.pictures.get(document.picture)
            if file is None:
                self.lost.append(f"dokument {document.picture}: obrázek ve starém projektu není")
                continue
            for number in document.people:
                if number in self._of_number:
                    media.setdefault(self._of_number[number], {})[self._media[file]] = None
        for k, person in self._persons.items():
            id = self._people[k]
            said: Fields = {}
            if id in media:
                said["media"] = list(media[id])
            numbers = (("gedcom", person.tree_number), ("gedcom_uid", person.tree_uid))
            if any(v for _, v in numbers):
                said["external_ids"] = [{"system": s, "value": v} for s, v in numbers if v]
            if said:
                yield Update(id=id, set=said)

    def _surnames(self) -> Iterator[Update]:
        done: set[str] = set()
        for number, (name, text) in self._old.lines.items():
            person = self._of_number.get(number)
            ids = [f.value.name.surname_id for f in self._names_of(person)] if person else []
            surname = next((i for i in ids if i is not None), None)
            if person is None or surname is None or surname in done:
                self.lost.append(
                    f"rod {name}: {'rodu téhož příjmení už popis patří' if surname else 'chybí jeho předek'}"
                )
                continue
            done.add(surname)
            said: Fields = {"family": str(person), "family_label": _plain(name)}
            if text:
                said["note"] = _plain(text)
            yield Update(id=surname, set=said)

    # ---------------------------------------------------------------- places

    def _add_places(self) -> None:
        self._places: dict[str, str] = {}  # as the GEDCOM has it -> the key
        for n, (name, place) in enumerate(self._old.places.items(), start=1):
            data: Fields = {"kind": PlaceKind.UNKNOWN.value, "names": [{"text": _plain(name)}]}
            if place.lat is not None and place.lon is not None:
                coords: Fields = {"lat": place.lat, "lon": place.lon, "source": CoordsSource.OSM.value}
                if place.osm:
                    coords["label"] = _plain(place.osm)
                data["coords"] = coords
            self._add(EntityKind.PLACE, f"@mi_{n}", data)
            self._places.setdefault(place.written(name), f"@mi_{n}")

    def _place(self, place: PlaceRef | None) -> Fields | None:
        """The place with the village of the old map; None = nothing to change."""
        if place is None or place.place is not None or place.original not in self._places:
            return None
        return as_json(place) | {"place": self._places[place.original]}

    # ---------------------------------------------------------------- notes, leads, the diary, texts

    def _add_relatives_and_notes(self) -> None:
        for k, person in self._persons.items():
            self._add_wording(person, self._people[k])
            if person.note:
                self._add_note(self._text(person.note), self._people[k])
        for relative in self._old.relatives:
            person = self._of_number.get(relative.of)
            text = " – ".join(_plain(t) for t in (relative.name, relative.text) if t)
            if person is None:
                self.lost.append(f"příbuzný {relative.name}: předek číslo {relative.of} v rodokmenu není")
            self._add_note(f"Příbuzný: {text}{self._see(relative.records)}", person)

    def _add_wording(self, person: OldPerson, about: PersonId) -> None:
        """The person word for word: a fact of the GEDCOM has no room for every remark of the old line."""
        said = [", ".join(t for t in (person.name, person.years) if t), f"stav {person.status}", *person.facts]
        data: Fields = {
            "kind": NoteKind.WORKING.value,
            "text": "Ve starém projektu:\n" + "\n".join(f"- {self._text(t)}" for t in said),
            "about": [str(about)],
        }
        self._add(EntityKind.NOTE, None, data)

    def _add_note(self, text: str, about: PersonId | None) -> None:
        is_public = about is not None and not is_private_in(
            self._store, self._store.get_as(Person, about), self._limits
        )
        data: Fields = {"kind": NoteKind.CONTEXT.value, "text": text, "public": is_public}
        if about is not None:
            data["about"] = [str(about)]
        self._add(EntityKind.NOTE, None, data)

    def _see(self, records: Iterable[str]) -> str:
        """The records the old project gives with a sentence, as links."""
        links = [
            f"{{{self._record_keys[r]}|{_label(self._records[r].title or r)}}}" for r in records if r in self._records
        ]
        return f" Zápisy: {', '.join(links)}." if links else ""

    def _add_leads(self) -> None:
        for question, answer in self._old.questions:
            is_solved = answer.lower().startswith("vyřešeno")
            is_hypothesis = answer.lower().startswith("hypotéza")
            data: Fields = {
                "kind": (LeadKind.HYPOTHESIS if is_hypothesis else LeadKind.RESEARCH_QUESTION).value,
                "state": (LeadState.CONFIRMED if is_solved else LeadState.NEW).value,
                "title": self._text(question),
                "description": self._text(answer or question),
                "public": not is_solved,
            }
            self._add(EntityKind.LEAD, None, data)
        for hypothesis in self._old.hypotheses:
            items: list[JsonValue] = [
                {"text": self._text(text), **({"note": self._text(note)} if note else {})}
                for text, note in hypothesis.items
            ]
            data = {
                "kind": LeadKind.HYPOTHESIS.value,
                "state": LeadState.NEW.value,
                "title": self._text(hypothesis.title or "Hypotéza"),
                "description": self._text(hypothesis.text or hypothesis.title) + self._see(hypothesis.records),
                "items": items,
                "public": True,
            }
            if hypothesis.line in self._of_number:
                data["family"] = str(self._of_number[hypothesis.line])
            self._add(EntityKind.LEAD, None, data)
        for n, request in enumerate(self._old.requests, start=1):
            data = {
                "label": f"ZA-{n:02}",
                "title": _plain(request.title),
                "state": RequestState.COLLECTED.value,
                "what": self._text(request.text),
            }
            self._add(EntityKind.ARCHIVE_REQUEST, None, data)

    def _add_diary(self) -> None:
        for row in self._old.diary:
            self._add(EntityKind.SEARCH, None, self._search(row))
        self.lost += [f"řádek deníku nemá sloupce tabulky: {line[:80]}" for line in self._old.diary_odd]

    def _search(self, row: DiaryRow) -> Fields:
        day = _day(row.date)
        if day is None:
            self.lost.append(f"deník, řádek {row.number}: datum „{row.date}“ nejde přečíst, zapsán je den přenosu")
        when = (day or self._today).isoformat()
        records = [
            r for r in self._records if re.search(rf"(?<!\w){re.escape(r)}(?!\w)", f"{row.citation} {row.result}")
        ]
        found = next((result for words, result in _RESULTS if words.search(row.result)), None)
        said = [row.result, f"Citace: {row.citation}" if row.citation.strip("—–- ") else ""]
        data: Fields = {
            "goal": self._text(row.goal or row.source or "hledání ze starého deníku"),
            "started": when,
            "ended": when,
            "result": (found or (SearchResult.FOUND if records else SearchResult.PARTIAL)).value,
            "finding": self._text("\n".join(t for t in said if t) or "výsledek ve starém deníku chybí"),
            "records": [self._record_keys[r] for r in records],
        }
        if row.scope:
            data["scope"] = self._text(row.scope)
        if row.source:
            data["other_sources"] = [{"name": _plain(row.source)}]
        return data

    def _add_texts(self) -> None:
        stories = [(self._old.story, self._old.story_lead)] if self._old.story else []
        for n, (story, lead) in enumerate([*stories, *((s, "") for s in self._old.stories)], start=1):
            data: Fields = {
                "title": _plain(story.title),
                "text": self._text(story.text),
                "order": n,
                "public": True,
                "on_home": n == 1,
            }
            if lead:
                data["teaser"] = self._text(lead)
            self._add(EntityKind.ARTICLE, None, data)
        if self._old.from_family:
            self._add(
                EntityKind.SOURCE,
                "@zd_rodina",
                {
                    "kind": SourceKind.FAMILY_STORY.value,
                    "title": "Údaje od rodiny (ze starého projektu)",
                    "quality": SourceQuality.AUTHORED.value,
                },
            )
        for told in self._old.from_family:
            self._add(EntityKind.RECORD, None, self._told(told))

    def _intro(self) -> Iterator[Update]:
        intro = self._old.site.get("uvod")
        said = cast(dict[str, object], intro) if isinstance(intro, dict) else {}
        paragraphs = said.get("odstavce")
        if isinstance(paragraphs, list) and paragraphs:
            texts: list[JsonValue] = [self._text(str(p)) for p in cast(list[object], paragraphs)]
            title = _plain(str(said.get("nadpis") or ""))
            yield Update(id=SiteTextKey.INTRO, set={"paragraphs": texts, "title": title or None})

    def _told(self, told: Section) -> Fields:
        return {
            "source": "@zd_rodina",
            "kind": RecordKind.FAMILY_STORY.value,
            "title": _plain(told.title),
            "transcript": {"original": foreign_text(told.text)},
        }

    @cached_property
    def _addresses(self) -> Mapping[str, PersonId]:
        return {slug: self._people[k] for slug, k in self._old.slugs().items() if k in self._people}

    def _text(self, text: str) -> str:
        """The text with the links of the old website as our marks; other links inside it are only their words."""

        def mark(link: re.Match[str]) -> str:
            person = self._addresses.get(link[2].removeprefix("/osoba/").strip("/"))
            if person is None:
                self.lost.append(f"odkaz „{link[1]}“ ({link[2]}) nikam nevede, zůstal jen text")
                return link[1]
            return f"{{{person}|{_label(link[1])}}}"

        return _LINK.sub(mark, _plain(text))

    def _add(self, kind: EntityKind, key: str | None, data: Fields) -> None:
        self._drafts.append(Draft(kind=kind, key=key, data=data))


def _people_by_number(store: Store, source: SourceId) -> dict[int, PersonId]:
    """The old export gives a person the xref `@I<number>@`."""
    tree = StoredTree(store, source)
    found: dict[int, PersonId] = {}
    for record in tree.records:
        number = re.fullmatch(r"@I(\d+)@", record.locator.external_ref or "")
        persona = tree.principal(record)
        if number and persona is not None and persona.id in tree.person_of:
            found[int(number[1])] = tree.person_of[persona.id]
    return dict(sorted(found.items()))


def _document_kind(picture: str, people: int) -> MediaKind:
    """The old project knows the kind only by the name of the file."""
    name = picture.casefold()
    if ("portret" in name or "portrét" in name) and people == 1:
        return MediaKind.PORTRAIT
    return MediaKind.PHOTO if name.startswith(("foto", "portret", "portrét")) else MediaKind.DOCUMENT


def _plain(text: str) -> str:
    """No text of the old project is a mark or a key of ours."""
    return foreign_text(text.strip().replace("{", "(").replace("}", ")"))


def _label(text: str) -> str:
    return re.sub(r"[{}|]", " ", text).strip() or "zápis"


def _url(text: str) -> str | None:
    return text if re.fullmatch(r"https?://\S+", text) else None


def _date(text: str) -> GenDate:
    return parse_cs(re.sub(r"\.(?=\d)", ". ", text.strip()))


def _year(when: GenDate | None) -> int | None:
    return when.start.year if when is not None and when.start is not None else None


def _day(text: str) -> date | None:
    """`2026-12-14`, `14. 12. 2026`; the first day of a range."""
    if iso := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text):
        year, month, day = iso.groups()
    elif czech := re.search(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})", text):
        day, month, year = czech.groups()
    else:
        return None
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None
