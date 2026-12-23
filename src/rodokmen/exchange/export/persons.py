"""A person of the export: names, facts, notes, the records about them and their pictures."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, assert_never
from uuid import UUID

from rodokmen.exchange.export.data import LABELS, ExportData, RecordAccess
from rodokmen.exchange.export.events import EventWriter, says_when_or_where
from rodokmen.exchange.export.marks import Marks
from rodokmen.exchange.export.nodes import line, notes, text, uid
from rodokmen.exchange.export.pictures import PictureWriter
from rodokmen.exchange.export.places import PlaceWriter, bounds_of
from rodokmen.exchange.export.sources import SourceWriter
from rodokmen.gedcom.lines import GedNode
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.labels import label
from rodokmen.model.conclusions import AttributeFact, EventFact, NameFact, Person
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import FactKind, NameKind, PersonaRole, RecordKind, Sex
from rodokmen.model.ids import PersonId, RecordId
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.uids import entity_uid
from rodokmen.queries.facts import AnyFact, name_text
from rodokmen.rules.privacy import is_withheld

# FactKind -> tag and `TYPE` (typy.md chapter 4)
_TAGS: Final[Mapping[FactKind, tuple[str, str | None]]] = {
    FactKind.BIRTH: ("BIRT", None),
    FactKind.BAPTISM: ("BAPM", None),
    FactKind.LEGITIMATION: ("EVEN", "legitimace"),
    FactKind.ADOPTION: ("ADOP", None),
    FactKind.CONFIRMATION: ("CONF", None),
    FactKind.RELIGION: ("RELI", None),
    FactKind.EDUCATION: ("EDUC", None),
    FactKind.OCCUPATION: ("OCCU", None),
    FactKind.SOCIAL_STATUS: ("FACT", "společenské postavení"),
    FactKind.ORIGIN: ("FACT", "původ"),
    FactKind.RESIDENCE: ("RESI", None),
    FactKind.DOMICILE: ("FACT", "domovská příslušnost"),
    FactKind.PROPERTY: ("PROP", None),
    FactKind.MILITARY_SERVICE: ("EVEN", "vojenská služba"),
    FactKind.RANK: ("TITL", "hodnost"),
    FactKind.TITLE: ("TITL", None),
    FactKind.EMIGRATION: ("EMIG", None),
    FactKind.IMMIGRATION: ("IMMI", None),
    FactKind.OTHER: ("FACT", "jiný údaj"),
    FactKind.DEATH: ("DEAT", None),
    FactKind.BURIAL: ("BURI", None),
    FactKind.MEMORIAL: ("EVEN", "památník"),
}
_WORDS: Final[Mapping[FactKind, str]] = {
    FactKind.NAME: "jméno",
    FactKind.BIRTH: "narození",
    FactKind.BAPTISM: "křest",
    FactKind.ADOPTION: "adopce",
    FactKind.CONFIRMATION: "biřmování",
    FactKind.RELIGION: "náboženství",
    FactKind.EDUCATION: "vzdělání",
    FactKind.OCCUPATION: "povolání",
    FactKind.RESIDENCE: "bydliště",
    FactKind.PROPERTY: "majetek",
    FactKind.TITLE: "titul",
    FactKind.EMIGRATION: "vystěhování",
    FactKind.IMMIGRATION: "přistěhování",
    FactKind.DEATH: "úmrtí",
    FactKind.BURIAL: "pohřeb",
}
_DEATHS: Final = (FactKind.DEATH, FactKind.BURIAL)
_YES_551: Final = ("BIRT", "CHR", "DEAT")  # the events 5.5.1 lets say `Y`: it happened
# NameKind -> `TYPE` of 5.5.1, of 7 and its `PHRASE`; a birth name goes without a type to 5.5.1, like the old export
_NAME_TYPES: Final[Mapping[NameKind, tuple[str, str, str | None]]] = {
    NameKind.BIRTH: ("", "BIRTH", None),
    NameKind.MARRIED: ("married", "MARRIED", None),
    NameKind.ALIAS: ("aka", "AKA", None),
    NameKind.RELIGIOUS: ("religious", "OTHER", "řeholní jméno"),
    NameKind.NICKNAME: ("aka", "AKA", "přezdívka"),
    NameKind.HOUSE_NAME: ("aka", "AKA", "jméno po chalupě"),
}
_TREE_RECORDS: Final = (RecordKind.FAMILY_TREE_PERSON, RecordKind.FAMILY_TREE_FAMILY)
_ABOUT_SOMEBODY: Final = (
    RecordKind.BIRTH,
    RecordKind.MARRIAGE,
    RecordKind.DEATH,
    RecordKind.MARRIAGE_CONTRACT,
    RecordKind.ORPHAN_RECORD,
    RecordKind.DOMICILE_CERTIFICATE,
)
_SUBJECTS: Final = (
    PersonaRole.CHILD,
    PersonaRole.GROOM,
    PersonaRole.BRIDE,
    PersonaRole.HUSBAND,
    PersonaRole.WIFE,
    PersonaRole.DECEASED,
    PersonaRole.PRINCIPAL,
    PersonaRole.HEIR,
)
_OTHERS_RECORD: Final = "Osoba je v zápisu jiné události (např. dítěte nebo rodičů)."


@dataclass
class PersonStats:
    notes_skipped: int = 0
    causes_skipped: int = 0
    facts_withheld: int = 0
    facts_beside: int = 0
    records_beside: int = 0


class PersonWriter:
    def __init__(
        self,
        data: ExportData,
        places: PlaceWriter,
        events: EventWriter,
        sources: SourceWriter,
        pictures: PictureWriter,
        marks: Marks,
        version: GedcomVersion,
        namespace: UUID,
    ) -> None:
        self._data = data
        self._places = places
        self._events = events
        self._sources = sources
        self._pictures = pictures
        self._marks = marks
        self._version = version
        self._namespace = namespace
        self.stats = PersonStats()
        self.unnamed: list[PersonId] = []

    def children(self, person: Person) -> tuple[GedNode, ...]:
        """The lines of `person` except their family links; of a private person only a label."""
        sex = line("SEX", self._sex(person.sex))
        own_uid = uid(entity_uid(self._namespace, person.id), self._version)
        if not self._data.is_public(person.id):
            privacy = "PRIVACY" if self._version is GedcomVersion.V7 else "privacy"
            label = LABELS[self._data.privacy[person.id]]
            return (line("NAME", label), sex, line("RESN", privacy), own_uid)
        self._count_withheld(person.id)
        facts = [f for kind in _TAGS for f in self._data.of_kind(person.id, kind)]
        denied = [f for f in self._data.facts.get(person.id, ()) if f.negated]
        cited = {e.record for f in (*facts, *denied) for e in f.evidence if isinstance(e, EvidenceRef)}
        cited |= self._data.restricted.records  # not even that they are in them
        names = self._names(person)
        cited |= {e.record for f in self._exported_names(person.id) for e in f.evidence if isinstance(e, EvidenceRef)}
        return (
            *names,
            sex,
            *(self._fact(f) for f in facts),
            *(self._denied(f) for f in denied),
            *self._person_notes(person.id),
            *self._other_records(person.id, cited),
            *self._pictures.nodes(person.media),
            *self._external_ids(person),
            own_uid,
        )

    def _count_withheld(self, person: PersonId) -> None:
        of = self._data.restricted
        found = of.of_person.get(person, frozenset())
        self.stats.facts_withheld += len(found & of.own)
        self.stats.facts_beside += len(found - of.own)
        self.stats.records_beside += len(of.beside.get(person, ()))

    def _sex(self, sex: Sex) -> Literal["M", "F", "U"]:
        return sex.value

    # --- names ---

    def _exported_names(self, person: PersonId) -> tuple[NameFact, ...]:
        """The birth name (one: the preferred), then the other names."""
        birth = self._data.birth_name(person)
        others = [f for f in self._data.names(person) if f.value.name.kind is not NameKind.BIRTH]
        return (*([birth] if birth is not None else []), *others)

    def _names(self, person: Person) -> tuple[GedNode, ...]:
        facts = self._exported_names(person.id)
        if not facts:
            if person.display_name:
                return (line("NAME", person.display_name),)
            self.unnamed.append(person.id)
            return ()
        married = next((f.value.name.surname for f in facts if f.value.name.kind is NameKind.MARRIED), None)
        return tuple(self._name(f, married if i == 0 else None) for i, f in enumerate(facts))

    def _name(self, fact: NameFact, married: str | None) -> GedNode:
        name = fact.value.name
        type551, type7, phrase = _NAME_TYPES[name.kind]
        out: list[GedNode] = []
        if self._version is GedcomVersion.V7:
            out.append(line("TYPE", type7, *([line("PHRASE", phrase)] if phrase else [])))
        elif type551:
            out.append(line("TYPE", type551))
        for tag, part in (("NPFX", name.prefix), ("GIVN", name.given), ("SURN", name.surname)):
            if part:
                out.append(line(tag, part))
        if married and name.kind is not NameKind.MARRIED and self._version is GedcomVersion.V551:
            out.append(line("_MARNM", married))  # how MyHeritage and Family Tree Builder keep it
        out += notes([self._marks.plain(fact.description or "", fact.id), _restriction_note(fact)])
        out += self._sources.citations(fact.evidence, fact.certainty)
        return line("NAME", name_value(name.given, name.surname), *out)

    # --- facts ---

    def _fact(self, fact: AnyFact) -> GedNode:
        tag, kind = _TAGS[fact.kind]
        out: list[GedNode] = []
        value = ""
        self._check(fact)
        match fact:
            case EventFact(value=v):
                age = None if fact.person in self._data.restricted.ageless else v.age
                cause = self._marks.plain(v.cause, fact.id) if v.cause and self._may_tell(fact, True) else None
                out += self._events.details(date=v.date, place=v.place, age=age, cause=cause)
                may_say_yes = tag != "EVEN" if self._version is GedcomVersion.V7 else tag in _YES_551
                if not says_when_or_where(out) and may_say_yes:
                    value = "Y"  # it happened, nobody knows when and where
            case AttributeFact(value=v):
                value = self._marks.plain(v.text or "", fact.id)
                if not value and tag != "RESI":  # these tags need a text
                    tag, kind = "EVEN", kind or _WORDS[fact.kind]
                if tag == "RESI" and value and self._version is GedcomVersion.V551:  # `RESI` has no text there
                    out += notes([value])
                    value = ""
                out += self._events.details(date=v.date, period=v.period, place=v.place)
            case NameFact():
                raise AssertionError("jména píše _names")
            case _:
                assert_never(fact)
        if fact.description and self._may_tell(fact, True):
            out += notes([self._marks.plain(fact.description, fact.id)])
        out += self._sources.citations(fact.evidence, fact.certainty)
        return text(tag, value, *([line("TYPE", kind)] if kind else []), *self._restriction(fact), *out)

    def _restriction(self, fact: AnyFact) -> tuple[GedNode, ...]:
        """`RESN` of an event; 7 has its values in capitals."""
        if fact.restriction is None:
            return ()
        value = fact.restriction.value
        return (line("RESN", value.upper() if self._version is GedcomVersion.V7 else value),)

    def _may_tell(self, fact: AnyFact, says_something: bool) -> bool:
        """The cause of a recent death stays at home, also when the description tells it."""
        if fact.kind not in _DEATHS or fact.person not in self._data.recent:
            return True
        self.stats.causes_skipped += says_something
        return False

    def _denied(self, fact: AnyFact) -> GedNode:
        """What the research ruled out: `NO` of 7 for an event, else a note."""
        tag, kind = _TAGS.get(fact.kind, ("", None))
        tells = self._may_tell(fact, bool(fact.description))
        description = self._marks.plain(fact.description or "", fact.id) if tells else ""
        self._check(fact)
        if self._version is GedcomVersion.V7 and isinstance(fact, EventFact) and tag != "EVEN":
            date = self._events.excluded_period(fact.value.date) if fact.value.date is not None else ()
            place = self._place_name(fact)
            citations = self._sources.citations(fact.evidence, fact.certainty)
            return line("NO", tag, *date, *notes([place, description, _restriction_note(fact)]), *citations)
        match fact:
            case NameFact(value=v):
                what = name_text(v.name)
            case EventFact(value=v):
                what = format_cs(v.date) if v.date is not None else ""
            case AttributeFact(value=v):
                when = format_cs(v.date) if v.date is not None else ""
                what = ", ".join(filter(None, (self._marks.plain(v.text or "", fact.id), when)))
            case _:
                assert_never(fact)
        parts = (kind or _WORDS[fact.kind], what, self._place_name(fact), description, _restriction_note(fact))
        return text("NOTE", "Vyloučeno: " + ", ".join(filter(None, parts)))

    def _check(self, fact: AnyFact) -> None:
        """The words of the source in a place and a date also go out."""
        if not isinstance(fact, NameFact):
            place, date = fact.value.place, fact.value.date
            self._marks.check((place.original if place is not None else None) or "", fact.id)
            self._marks.check((place.sub_location if place is not None else None) or "", fact.id)
            self._marks.check(date.original if date is not None else "", fact.id)

    def _place_name(self, fact: AnyFact) -> str:
        if isinstance(fact, NameFact) or fact.value.place is None:
            return ""
        return self._places.full_name(fact.value.place, bounds_of(fact.value.date))

    # --- the rest ---

    def _person_notes(self, person: PersonId) -> tuple[GedNode, ...]:
        self.stats.notes_skipped += self._data.notes_skipped.get(person, 0)
        return notes(self._marks.plain(note.text, note.id) for note in self._data.notes.get(person, ()))

    def _other_records(self, person: PersonId, cited: set[RecordId]) -> tuple[GedNode, ...]:
        """Records the person was found in that no fact stands on; a foreign tree says nothing by itself."""
        out: list[GedNode] = []
        for found in self._data.identified.get(person, ()):
            persona = self._data.personas[found.persona]
            record = self._data.records[persona.record]
            if record.id in cited or record.kind in _TREE_RECORDS or found.certainty.quay() is None:
                continue
            cited = {*cited, record.id}
            other = record.kind in _ABOUT_SOMEBODY and persona.role not in _SUBJECTS
            other = other and self._data.access(record.id) is not RecordAccess.HIDDEN
            ref = EvidenceRef(record=record.id, persona=persona.id)
            out.append(self._sources.citation(ref, found.certainty, _OTHERS_RECORD if other else ""))
        return tuple(out)

    def _external_ids(self, person: Person) -> tuple[GedNode, ...]:
        """`EXID` of 7 wants a URI as its type; anything else is a `REFN`. One that is a contact stays at home."""
        out: list[GedNode] = []
        for x in person.external_ids:
            if self._marks.has_contact(f"{x.system}\n{x.value}", person.id):
                continue
            is_uri = self._version is GedcomVersion.V7 and x.system.startswith(("http://", "https://"))
            out.append(line("EXID" if is_uri else "REFN", x.value, line("TYPE", x.system)))
        return tuple(out)


def _restriction_note(fact: AnyFact) -> str:
    """Where GEDCOM has no `RESN`: at a name and at what did not happen. A lock is of no use to the reader there."""
    return f"Omezení: {label(fact.restriction)}" if fact.restriction is not None and is_withheld(fact) else ""


def name_value(given: str | None, surname: str | None) -> str:
    """„Jan /Novák/“; a slash inside a part would end the surname."""
    first, last = ((part or "").replace("/", "-") for part in (given, surname))
    return f"{first} /{last}/".strip()
