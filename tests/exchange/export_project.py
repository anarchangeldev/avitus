"""An invented project for the export: three public ancestors, two living people and one who died recently.

Everything only the private people have, or what may tell of a recent death, starts with TAJ (or is a date nobody else
has); see `protected_strings`.
"""

import functools
import hashlib
from enum import Enum
from io import BytesIO
from pathlib import Path
from typing import cast
from uuid import UUID

from PIL import Image
from pydantic import BaseModel

from rodokmen.gedcom.dates import format_date
from rodokmen.gedcom.version import GedcomVersion
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile, Place, PlaceName, PlaceParent
from rodokmen.model.conclusions import (
    AttributeFact,
    AttributeValue,
    Couple,
    CoupleEvent,
    EventFact,
    EventValue,
    Identification,
    NameFact,
    NameValue,
    Person,
)
from rodokmen.model.config import ProjectConfig
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import (
    Certainty,
    CoordsSource,
    CoupleEventKind,
    DateModifier,
    FactKind,
    Hierarchy,
    IdentificationState,
    LifeStatus,
    MediaKind,
    NameKind,
    NoteKind,
    PersonaRole,
    PlaceKind,
    RecordKind,
    RepositoryKind,
    Sex,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.family import Note
from rodokmen.model.ids import (
    Agent,
    EntityId,
    FactId,
    IdentificationId,
    MediaId,
    PersonaId,
    PersonId,
    PlaceId,
    RecordId,
    RepositoryId,
)
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, Record, Repository, Source
from rodokmen.model.values import (
    Age,
    Coords,
    ExternalId,
    PersonaName,
    PersonName,
    PlaceRef,
    SourceLocator,
    Transcript,
)
from rodokmen.project import Project
from tests.factories import attr, parent_child
from tests.project import make_project

NAMESPACE = UUID("6f0c1d7e-0000-4000-8000-000000000001")
GRANDFATHER, GRANDMOTHER, FATHER, DAUGHTER, SON, UNCLE = (f"os-000{i}" for i in range(1, 7))
PRIVATE = (DAUGHTER, SON, UNCLE)


def _jpeg() -> bytes:
    out = BytesIO()
    Image.new("L", (8, 8), 128).save(out, "JPEG")
    return out.getvalue()


JPEG = _jpeg()


def day(year: int, month: int | None = None, d: int | None = None) -> GenDate:
    return GenDate(original="d", start=PartialDate(year=year, month=month, day=d))


def ev(record: int, persona: int | None = None) -> EvidenceRef:
    return EvidenceRef(
        record=RecordId(f"ci-{record:06}"), persona=PersonaId(f"vy-{persona:06}") if persona is not None else None
    )


def human(id: str, sex: Sex, life: LifeStatus = LifeStatus.UNKNOWN, media: tuple[int, ...] = ()) -> Person:
    return Person(
        id=PersonId(id), sex=sex, life=life, media=tuple(MediaId(f"so-{m:06}") for m in media), attribution=attr()
    )


def name(
    id: int,
    person: str,
    given: str | None,
    surname: str | None,
    evidence: EvidenceRef,
    kind: NameKind = NameKind.BIRTH,
    certainty: Certainty = Certainty.DOCUMENTED,
    preferred: bool = True,
) -> NameFact:
    return NameFact(
        id=FactId(f"tv-{id:06}"),
        kind=FactKind.NAME,
        person=PersonId(person),
        certainty=certainty,
        preferred=preferred,
        evidence=(evidence,),
        value=NameValue(name=PersonName(kind=kind, given=given, surname=surname)),
        attribution=attr(),
    )


def _fact(id: int, person: str, kind: FactKind, evidence: EvidenceRef, value: BaseModel, **more: object) -> object:
    return {
        "id": f"tv-{id:06}",
        "kind": kind,
        "person": person,
        "certainty": Certainty.DOCUMENTED,
        "evidence": (evidence,),
        "value": value,
        "attribution": attr(),
        **more,
    }


def event(id: int, person: str, kind: FactKind, evidence: EvidenceRef, value: EventValue, **more: object) -> EventFact:
    return EventFact.model_validate(_fact(id, person, kind, evidence, value, **more))


def attribute(
    id: int, person: str, kind: FactKind, evidence: EvidenceRef, value: AttributeValue, **more: object
) -> AttributeFact:
    return AttributeFact.model_validate(_fact(id, person, kind, evidence, value, **more))


def persona(id: int, record: int, role: PersonaRole, original: str, note: str | None = None) -> Persona:
    return Persona(
        id=PersonaId(f"vy-{id:06}"),
        record=RecordId(f"ci-{record:06}"),
        role=role,
        names=(PersonaName(original=original),),
        note=note,
        attribution=attr(),
    )


def identified(
    id: int, person: str, persona: int | None = None, state: IdentificationState = IdentificationState.ACCEPTED
) -> Identification:
    return Identification(
        id=IdentificationId(f"zt-{id:04}"),
        persona=PersonaId(f"vy-{persona or id:06}"),
        person=PersonId(person),
        state=state,
        certainty=Certainty.DOCUMENTED,
        reason="shoda",
        attribution=attr(),
    )


def picture(id: int, caption: str, derived_from: int | None = None, kind: MediaKind = MediaKind.CROP) -> MediaFile:
    return MediaFile(
        id=MediaId(f"so-{id:06}"),
        kind=kind,
        path=f"media/obrazek-{id}.jpg",
        sha256=hashlib.sha256(JPEG).hexdigest(),
        size=len(JPEG),
        mime="image/jpeg",
        caption=caption,
        derived_from=MediaId(f"so-{derived_from:06}") if derived_from is not None else None,
        attribution=attr(),
    )


def note(id: int, text: str, *about: str, public: bool = True, kind: NoteKind = NoteKind.CONTEXT) -> Note:
    return Note.model_validate(
        {"id": f"po-{id:04}", "kind": kind, "text": text, "about": about, "public": public, "attribution": attr()}
    )


def source(id: int, kind: SourceKind, title: str, repository: int | None, **more: object) -> Source:
    return Source.model_validate(
        {
            "id": f"zd-{id:04}",
            "kind": kind,
            "title": title,
            "repository": f"ar-{repository:04}" if repository is not None else None,
            "quality": SourceQuality.ORIGINAL,
            "attribution": attr(),
            **more,
        }
    )


def record(id: int, source: int, kind: RecordKind, **more: object) -> Record:
    return Record.model_validate(
        {"id": f"ci-{id:06}", "source": f"zd-{source:04}", "kind": kind, "attribution": attr(), **more}
    )


def places() -> tuple[Place, ...]:
    return (
        Place(
            id=PlaceId("mi-0001"),
            kind=PlaceKind.VILLAGE,
            names=(PlaceName(text="Lhota"), PlaceName(text="Mehlhut", lang="de", period=Period(end=day(1850)))),
            parents=(PlaceParent(place=PlaceId("mi-0002"), hierarchy=Hierarchy.CIVIL),),
            coords=Coords(lat=49.5, lon=15.25, source=CoordsSource.OSM),
            attribution=attr(),
        ),
        Place(
            id=PlaceId("mi-0002"), kind=PlaceKind.DISTRICT, names=(PlaceName(text="okres Vzorov"),), attribution=attr()
        ),
        Place(
            id=PlaceId("mi-0003"),
            kind=PlaceKind.VILLAGE,
            names=(PlaceName(text="Brod"),),
            coords=Coords(lat=-1.0, lon=-2.0, source=CoordsSource.OSM, label="Brod, okres Vzorov, 123 45, Česko"),
            attribution=attr(),
        ),
        Place(id=PlaceId("mi-0004"), kind=PlaceKind.VILLAGE, names=(PlaceName(text="TAJ-Místo"),), attribution=attr()),
    )


def sources() -> tuple[Entity, ...]:
    return (
        Repository(
            id=RepositoryId("ar-0001"),
            kind=RepositoryKind.ARCHIVE,
            name="Archiv Vzorov",
            portal="https://archiv.example/",
            attribution=attr(),
        ),
        Repository(
            id=RepositoryId("ar-0002"),
            kind=RepositoryKind.PRIVATE,
            name="TAJ-Skříň",
            person=PersonId(DAUGHTER),
            attribution=attr(),
        ),
        source(
            1,
            SourceKind.PARISH_REGISTER,
            "Matrika Lhota 1800–1900",
            1,
            shelfmark="sign. 12",
            url="https://archiv.example/12",
            note="NAD 7",
            covers=Period(start=day(1800), end=day(1900)),
        ),
        source(2, SourceKind.FAMILY_STORY, "TAJ-Vyprávění", 2, author="TAJ-Autor", informant=DAUGHTER),
        source(3, SourceKind.DOCUMENT, "TAJ-Rodný list", None, note="TAJ-Pramen"),
        source(4, SourceKind.BOOK, "Kniha, kterou nikdo necituje", 1),
        source(5, SourceKind.NEWSPAPER, "Vzorovské noviny", 1),
        source(
            6, SourceKind.WEB, "TAJ-Stránka o dceři", None, url="https://web.example/TAJ-dcera", author="TAJ-Pisatel"
        ),
    )


def records() -> tuple[Entity, ...]:
    return (
        record(
            1,
            1,
            RecordKind.BIRTH,
            title="Křest Jana Vzorného",
            locator=SourceLocator(frame="12", page="34"),
            date=day(1840, 5, 2),
            url="https://archiv.example/12/12",
            transcript=Transcript(original="Johann\nehelich", czech="Jan\nmanželský"),
            summary="Křest: {os-0001} syn mlynáře, sestřička {os-0004|TAJ-Tetička} ({os-0004:roky}).",
            media=("so-000001",),
            note="Přípis faráře.",
        ),
        # the birth of the daughter also names her father, who is public
        record(
            2,
            3,
            RecordKind.BIRTH,
            title="TAJ-Křest dcery",
            locator=SourceLocator(frame="7", text="TAJ-Oddíl", entry="TAJ-Zápis"),
            date=day(1951, 2, 3),
            place=PlaceRef(original="TAJ-Fara"),
            url="https://archiv.example/TAJ-odkaz",
            transcript=Transcript(original="TAJ-Přepis", czech="TAJ-Překlad"),
            summary="TAJ-Shrnutí",
            media=("so-000002",),
            note="TAJ-Poznámka zápisu",
        ),
        record(3, 2, RecordKind.FAMILY_STORY, title="TAJ-Vzpomínka", summary="TAJ-Příběh"),
        record(
            4,
            1,
            RecordKind.DEATH,
            title="Úmrtí Josefa Vzorného",
            locator=SourceLocator(frame="90"),
            date=day(1960, 1, 9),
            transcript=Transcript(original="zemřel na skrytou chorobu"),
            media=("so-000004",),
        ),
        # what else can tell the cause of a recent death: an obituary, a record without a persona, a newspaper
        record(5, 5, RecordKind.OBITUARY, title="Parte", summary="TAJ-Parte", media=("so-000004",), note="TAJ-Smutek"),
        record(6, 1, RecordKind.DEATH, title="Matrika zemřelých", transcript=Transcript(original="TAJ-Choroba")),
        record(7, 5, RecordKind.NEWSPAPER, title="Zpráva o pohřbu", summary="TAJ-Zpráva"),
        record(8, 6, RecordKind.OTHER, title="TAJ-Životopis", url="https://web.example/TAJ-zivotopis"),
        record(9, 5, RecordKind.NEWSPAPER, title="Černá kronika", summary="TAJ-Nehoda"),
        persona(8, 9, PersonaRole.DECEASED, "Josef"),
        persona(1, 1, PersonaRole.CHILD, "Johann"),
        persona(2, 2, PersonaRole.CHILD, "TAJ-Marie", "TAJ-Persona"),
        persona(3, 2, PersonaRole.FATHER, "Josef"),
        persona(4, 4, PersonaRole.DECEASED, "Josef"),
        persona(5, 1, PersonaRole.MOTHER, "Anna"),
        persona(6, 5, PersonaRole.DECEASED, "Josef"),
        persona(7, 8, PersonaRole.MENTION, "TAJ-Mája"),
        identified(1, GRANDFATHER),
        identified(2, DAUGHTER),
        identified(3, FATHER),
        identified(4, FATHER),
        identified(5, GRANDMOTHER),
        identified(6, FATHER),
        identified(7, DAUGHTER),
        identified(8, FATHER),
    )


def public_facts() -> tuple[NameFact | EventFact | AttributeFact, ...]:
    baptism, story, burial = ev(1, 1), ev(3), ev(4, 4)
    lhota, brod = PlaceId("mi-0001"), PlaceId("mi-0003")
    decade = GenDate(
        original="mezi 1870 a 1880",
        modifier=DateModifier.BETWEEN,
        start=PartialDate(year=1870),
        end=PartialDate(year=1880),
    )
    return (
        name(1, GRANDFATHER, "Jan", "Vzorný", baptism),
        name(2, GRANDFATHER, "Hans", "Vzorný", story, certainty=Certainty.FAMILY, preferred=False),
        event(
            3,
            GRANDFATHER,
            FactKind.BIRTH,
            baptism,
            EventValue(date=day(1840, 5, 1), place=PlaceRef(place=lhota, house_number="12")),
            preferred=True,
        ),
        event(
            4,
            GRANDFATHER,
            FactKind.BIRTH,
            story,
            EventValue(date=day(1841)),
            certainty=Certainty.FAMILY,
        ),
        event(
            5,
            GRANDFATHER,
            FactKind.BIRTH,
            story,
            EventValue(date=day(1777, 7, 7), place=PlaceRef(original="Vyvrácenov")),
            certainty=Certainty.DISPROVED,
        ),
        event(
            6,
            GRANDFATHER,
            FactKind.DEATH,
            story,
            EventValue(
                date=day(1901),
                place=PlaceRef(place=brod, uncertain=True),
                age=Age(original="60 let 2 týdny", years=60, weeks=2),
                cause="zápal plic",
            ),
            description="Pohřbil ho {os-0003}.",
        ),
        attribute(7, GRANDFATHER, FactKind.OCCUPATION, baptism, AttributeValue(text="mlynář", date=day(1865))),
        attribute(
            8,
            GRANDFATHER,
            FactKind.RESIDENCE,
            baptism,
            AttributeValue(text="na mlýně", period=Period(start=day(1865), end=day(1870)), place=PlaceRef(place=lhota)),
        ),
        attribute(
            9,
            GRANDFATHER,
            FactKind.SOCIAL_STATUS,
            baptism,
            AttributeValue(text="@chalupník@", date=GenDate(original="kolem žní")),
        ),
        event(
            10,
            GRANDFATHER,
            FactKind.EMIGRATION,
            baptism,
            EventValue(date=decade, place=PlaceRef(original="Amerika")),
            negated=True,
        ),
        name(11, GRANDMOTHER, "Anna", "Horská", ev(1, 5)),
        name(12, GRANDMOTHER, "Anna", "Vzorná", ev(1, 5), NameKind.MARRIED, preferred=False),
        event(13, GRANDMOTHER, FactKind.DEATH, ev(1, 5), EventValue(date=day(1899, 12))),
        name(14, FATHER, "Josef", "Vzorný", burial),
        event(15, FATHER, FactKind.BIRTH, burial, EventValue(date=day(1880, 3, 4)), preferred=True),
        evolve(
            event(
                16,
                FATHER,
                FactKind.DEATH,
                burial,
                EventValue(date=day(1960, 1, 8), cause="skrytá choroba"),
                description="Zemřel na skrytou chorobu.",
            ),
            evidence=(burial, ev(6)),
        ),
        attribute(17, FATHER, FactKind.OCCUPATION, ev(2, 3), AttributeValue(text="tesař"), certainty="probable"),
        event(18, FATHER, FactKind.BURIAL, ev(7), EventValue(date=day(1960, 1, 12))),
        attribute(19, FATHER, FactKind.EDUCATION, ev(8), AttributeValue(text="vyučen")),
    )


def private_facts() -> tuple[NameFact | EventFact | AttributeFact, ...]:
    birth, story = ev(2, 2), ev(3)
    where = PlaceRef(place=PlaceId("mi-0004"), house_number="98765")
    return (
        name(21, DAUGHTER, "TAJ-Marie", "TAJ-Vzorná", birth),
        event(
            22, DAUGHTER, FactKind.BIRTH, birth, EventValue(date=day(1951, 2, 1), place=where), description="TAJ-Popis"
        ),
        attribute(
            23, DAUGHTER, FactKind.OCCUPATION, birth, AttributeValue(text="TAJ-Lékařka"), description="TAJ-Praxe"
        ),
        name(24, SON, "TAJ-Petr", "TAJ-Vzorný", story),
        name(25, UNCLE, "TAJ-Karel", "TAJ-Horský", story),
        event(26, UNCLE, FactKind.BIRTH, story, EventValue(date=day(1911, 11, 11))),
        event(27, UNCLE, FactKind.DEATH, story, EventValue(date=day(2003, 3, 13), cause="TAJ-Nemoc")),
    )


def notes_and_media() -> tuple[Entity, ...]:
    return (
        note(1, "Mlel {os-0002} i {os-0003|synovi} ({os-0002:roky}), vnučce {os-0004} ne.\n\n{mi-0001}", GRANDFATHER),
        note(
            6,
            "Podle {zd-0002|TAJ-Tety} a {zd-0006}, uloženo: {ar-0002|TAJ-U tety}, {zt-0002|TAJ-Mařenka z matriky}.",
            GRANDFATHER,
        ),
        note(2, "TAJ-Společná poznámka", GRANDFATHER, DAUGHTER),
        note(3, "Poznámka o nedávném otci", FATHER),
        note(4, "Pracovní poznámka", GRANDFATHER, public=False, kind=NoteKind.WORKING),
        note(5, "TAJ-Její poznámka", DAUGHTER),
        picture(1, "Zápis o křtu", derived_from=3),  # the page is hidden only for the other crop of it
        picture(2, "TAJ-Výřez", derived_from=3),
        picture(3, "TAJ-Celá strana", kind=MediaKind.SCAN),
        picture(4, "Výřez úmrtí"),
        picture(5, "Jan ve mlýně", kind=MediaKind.PHOTO),
        picture(6, "TAJ-Společná fotka", kind=MediaKind.PHOTO),
        picture(7, "Ztracený obrázek", kind=MediaKind.PHOTO),
        picture(8, "Výstup dotazu", kind=MediaKind.QUERY_OUTPUT),
        picture(9, "TAJ-Výřez ze společné fotky", derived_from=6),
        picture(10, "TAJ-Výřez z úmrtí", derived_from=4),
        picture(11, "TAJ-Výřez výřezu", derived_from=9),
    )


@functools.cache
def entities() -> tuple[Entity, ...]:
    return (
        evolve(
            human(GRANDFATHER, Sex.M, LifeStatus.DECEASED, media=(5, 6, 3, 7, 8, 9, 10, 11)),
            external_ids=(ExternalId(system="https://geni.example/", value="77"),),
        ),
        human(GRANDMOTHER, Sex.F, LifeStatus.DECEASED),
        human(FATHER, Sex.M, LifeStatus.DECEASED),
        human(DAUGHTER, Sex.F, LifeStatus.LIVING, media=(6,)),
        human(SON, Sex.M),
        human(UNCLE, Sex.M, LifeStatus.DECEASED),
        *places(),
        *sources(),
        *records(),
        *public_facts(),
        *private_facts(),
        *notes_and_media(),
        child_of(1, FATHER, GRANDFATHER, 1),
        child_of(2, FATHER, GRANDMOTHER, 1),
        child_of(3, DAUGHTER, FATHER, 2),
        child_of(4, SON, FATHER, 3),
        *couples(),
    )


def couples() -> tuple[Couple, ...]:
    """The grandparents; the father with a wife only the source names; a public person with a private one."""
    marriage, engagement = CoupleEventKind.MARRIAGE, CoupleEventKind.ENGAGEMENT
    wedding = couple_event(
        marriage, 1, date=day(1863, 11, 17), place=PlaceRef(place=PlaceId("mi-0001")), description="Šla i {os-0004}."
    )
    secret = PlaceRef(place=PlaceId("mi-0004"))
    return (
        couple(5, GRANDFATHER, GRANDMOTHER, events=(wedding, couple_event(engagement, 1, certainty=Certainty.FAMILY))),
        couple(
            6,
            FATHER,
            record=3,
            partner_name=PersonName(given="TAJ-Růžena", surname="TAJ-Cizí"),
            events=(couple_event(marriage, 3, date=day(1935), description="TAJ-S Růženou"),),
        ),
        couple(
            7,
            GRANDMOTHER,
            UNCLE,
            record=3,
            events=(couple_event(marriage, 3, date=day(1977, 4, 14), place=secret, description="TAJ-Svatba"),),
        ),
    )


def couple(id: int, *partners: str, record: int = 1, **more: object) -> Couple:
    return Couple.model_validate(
        {
            "id": f"vz-{id:06}",
            "partners": partners,
            "certainty": Certainty.DOCUMENTED,
            "evidence": (ev(record),),
            "attribution": attr(),
            **more,
        }
    )


def couple_event(
    kind: CoupleEventKind, record: int, *, certainty: Certainty = Certainty.DOCUMENTED, **more: object
) -> CoupleEvent:
    return CoupleEvent.model_validate({"kind": kind, "certainty": certainty, "evidence": (ev(record),), **more})


def child_of(id: int, child: str, parent: str, record: int) -> Entity:
    return evolve(parent_child(f"vz-{id:06}", parent, child, preferred=True), evidence=(ev(record),))


SHARED = {"Josef", "d", "7"}  # also said about public people, or too short to look for


def protected_strings(found: tuple[Entity, ...]) -> set[str]:
    """Every text (also dates, years and house numbers) of the private people, their facts, couples, personas and
    records, of what they told or hold, and of the notes, pictures and the place that are only theirs."""
    ids = {*PRIVATE, "ci-000003", "zd-0002", "zd-0003", "mi-0004", "so-000002", "so-000003", "so-000006", "zd-0006"}
    for e in found:
        if isinstance(e, Identification) and e.person in PRIVATE:
            ids.add(e.persona)
    for e in found:
        if isinstance(e, Persona) and e.id in ids:
            ids.add(e.record)
    texts: set[str] = set()
    for e in found:
        match e:
            case NameFact() | EventFact() | AttributeFact():
                mine = e.person in ids
            case Repository():
                mine = e.person in ids
            case Note():
                mine = any(i in ids for i in e.about)
            case Persona() | Record() | Source() | MediaFile() | Place():
                mine = e.id in ids
            case Couple():
                mine = any(p in PRIVATE for p in e.partners)
            case _:
                mine = False
        if mine:
            texts |= _texts(e)
    return texts - SHARED


def _texts(value: object, field: str = "") -> set[str]:
    if isinstance(value, EntityId | Agent | Enum) or field in ("sha256", "mime"):
        return set()
    if isinstance(value, GenDate):
        assert value.start is not None
        return {format_date(value, GedcomVersion.V551)[0], str(value.start.year)}
    if isinstance(value, str):
        return {value}
    if isinstance(value, BaseModel):
        return {t for name in type(value).model_fields for t in _texts(getattr(value, name), name)}
    if isinstance(value, tuple):
        return {t for item in cast(tuple[object, ...], value) for t in _texts(item, field)}
    return set()


def export_project(root: Path) -> Project:
    config = ProjectConfig(data_format=1, name="Vzorovi", uid_namespace=NAMESPACE)
    project = make_project(root, *entities(), config=config)
    (root / "media").mkdir()
    for i in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11):  # 7 is missing
        (root / f"media/obrazek-{i}.jpg").write_bytes(JPEG)
    return project
