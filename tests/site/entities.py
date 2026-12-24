"""The sample family as a database: entities that pass every integrity rule and give a clean release (no name of
a living person outside a mark). `sample_files` are the real bytes of its pictures and of the PDF.

IDs: person N has the record of birth `ci-00000N` with the persona `vy-00000N`; the other records are `ci-0001xx`.
"""

import functools
import hashlib
import struct
import zlib
from collections.abc import Iterator
from datetime import date

from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile, Place, PlaceName, PlaceParent, Surname
from rodokmen.model.conclusions import (
    AttributeValue,
    Couple,
    CoupleEvent,
    EventValue,
    NameValue,
    ParentChild,
    Person,
)
from rodokmen.model.config import ContactConfig, DeployConfig, ProjectConfig, SiteConfig
from rodokmen.model.dates import GenDate, Period
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoordsSource,
    CoupleEventKind,
    FactKind,
    Hierarchy,
    IdentificationState,
    LeadKind,
    LeadState,
    MediaKind,
    MediaSide,
    NameKind,
    NoteKind,
    PathMode,
    PathState,
    PersonaRole,
    PlaceKind,
    QuestionState,
    ReasoningKind,
    ReasoningState,
    RecordKind,
    RepositoryKind,
    Restriction,
    SearchResult,
    SiteTextKey,
    SourceKind,
    SourceQuality,
    Thoroughness,
)
from rodokmen.model.family import Article, FamilyQuestion, Note, SiteText
from rodokmen.model.ids import (
    ArticleId,
    LeadId,
    MediaId,
    NoteId,
    PersonaId,
    PlaceId,
    QuestionId,
    ReasoningId,
    RecordId,
    RepositoryId,
    SearchId,
    SourceId,
    SurnameId,
)
from rodokmen.model.kinds import Entity
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import Coverage, Lead, Reasoning, ResearchPath, Search
from rodokmen.model.sources import Persona, Record, Repository, Source
from rodokmen.model.values import Coords, PersonaName, PersonName, PlaceRef, SourceLocator, Transcript
from rodokmen.stem import surname_stem
from tests.factories import attr, couple, fact, identification, parent_child
from tests.site.family import COUPLES, OTHER_FATHER, PEOPLE, PERSON_MEDIA, PLACES, SURNAMES, pid, surname_of

URL = "https://archiv.example.org/kniha/1"


def sample_config() -> ProjectConfig:
    return ProjectConfig(
        data_format=1,
        name="Ukázkový rodokmen",
        root_person=pid(1),
        site=SiteConfig(
            title="Rodokmen z Testova",
            description="Vymyšlená rodina pro zkoušení webu",
            contact=ContactConfig(name="Správce", email="spravce@example.org"),
            deploy=DeployConfig(host="web.example.org", url="https://rodokmen.example.org"),
        ),
    )


@functools.cache
def sample_entities() -> tuple[Entity, ...]:
    return tuple(
        e
        for part in (_register, _sources, _people, _family, _special_records, _media, _texts, _research)
        for e in part()
    )


def when(text: str) -> GenDate:
    parsed = parse_cs(text)
    assert parsed is not None, text
    return parsed


def _register() -> Iterator[Entity]:
    for n, v in PLACES.items():
        inside = () if v.inside is None else (PlaceParent(place=_place(v.inside), hierarchy=Hierarchy.CIVIL),)
        coords = Coords(lat=v.lat, lon=v.lon, source=CoordsSource.OSM) if v.inside is None else None
        yield Place(
            id=_place(n),
            kind=PlaceKind.VILLAGE if v.inside is None else PlaceKind.SETTLEMENT,
            names=(PlaceName(text=v.name),),
            parents=inside,
            coords=coords,
            attribution=attr(),
        )
    for n, f in SURNAMES.items():
        yield Surname(
            id=SurnameId(f"pj-{n:04d}"),
            name=f.masculine,
            feminine=f.feminine,
            stems=tuple({surname_stem(f.masculine), surname_stem(f.feminine)}),
            family=pid(f.head) if f.head is not None else None,
            family_label=f"{f.masculine} z Testova" if n == 1 else None,
            note="Založeno při převodu." if n == 1 else None,
            attribution=attr(),
        )


def _place(n: int) -> PlaceId:
    return PlaceId(f"mi-{n:04d}")


_SOURCES = {
    1: (SourceKind.PARISH_REGISTER, "Matrika narozených Testov", "1850–1914"),
    2: (SourceKind.DOCUMENT, "Rodinné doklady", ""),
    3: (SourceKind.PARISH_REGISTER, "Matrika oddaných Testov", "1900–1925"),
    4: (SourceKind.CASUALTY_LIST, "Seznam padlých", ""),
    5: (SourceKind.PHOTO, "Rodinné album", ""),
    6: (SourceKind.FAMILY_STORY, "Vyprávění od rodiny", ""),
    7: (SourceKind.FAMILY_TREE, "Cizí strom", ""),
    8: (SourceKind.INDEX, "Rejstřík narozených Lhotka", "1880–1900"),
}


def _sources() -> Iterator[Entity]:
    yield Repository(
        id=RepositoryId("ar-0001"), kind=RepositoryKind.ARCHIVE, name="Archiv Smyšlenec", attribution=attr()
    )
    for n, (kind, title, covers) in _SOURCES.items():
        archival = bool(covers)
        years = covers.split("–")
        yield Source(
            id=_source(n),
            kind=kind,
            title=title,
            repository=RepositoryId("ar-0001") if archival else None,
            shelfmark=f"sign. {n}" if archival else None,
            url=f"https://archiv.example.org/kniha/{n}" if archival else None,
            covers=Period(start=when(years[0]), end=when(years[1])) if archival else None,
            contains=(RecordKind.BIRTH,) if n == 1 else (),
            places=(_place(1), _place(2)) if n == 1 else (),
            quality=SourceQuality.ORIGINAL if archival else SourceQuality.AUTHORED,
            attribution=attr(),
        )


def _source(n: int) -> SourceId:
    return SourceId(f"zd-{n:04d}")


def _born_in_register(born: str) -> bool:
    return when(born).sort_key()[1] < 1915


def _people() -> Iterator[Entity]:
    """Each with a record of birth, the persona in it, and the facts of the name, birth, death and job."""
    for n, who in PEOPLE.items():
        media = tuple(MediaId(id) for id in PERSON_MEDIA.get(n, ()))
        yield Person(id=pid(n), sex=who.sex, life=who.life, media=media, attribution=attr())
        register = _born_in_register(who.born)
        place = PlaceRef(place=_place(who.place))
        yield Record(
            id=RecordId(f"ci-{n:06d}"),
            source=_source(1 if register else 2),
            kind=RecordKind.BIRTH,
            locator=SourceLocator(folio=str(10 + n)) if register else SourceLocator(),
            date=when(who.born),
            place=place,
            url=URL if register else None,
            transcript=Transcript(original=f"{who.given}, Kind", czech=f"{who.given}, dítě") if register else None,
            summary="Dítě se narodilo doma." if register else None,
            attribution=attr(),
        )
        yield from _seen(n, f"ci-{n:06d}", n, PersonaRole.CHILD)
        own = (EvidenceRef(record=RecordId(f"ci-{n:06d}"), persona=PersonaId(f"vy-{n:06d}")),)
        name = PersonName(given=who.given, surname=who.surname, surname_id=surname_of(who.surname))
        yield fact(FactKind.NAME, f"tv-{n:06d}", pid(n), value=NameValue(name=name), preferred=True, evidence=own)
        yield fact(
            FactKind.BIRTH,
            f"tv-{100 + n:06d}",
            pid(n),
            value=EventValue(date=when(who.born), place=place),
            certainty=who.certainty,
            preferred=True,
            evidence=own,
        )
        if who.died:
            value = EventValue(date=when(who.died), place=PlaceRef(place=_place(1)))
            yield fact(FactKind.DEATH, f"tv-{200 + n:06d}", pid(n), value=value, preferred=True, evidence=own)
        if who.job:
            job = AttributeValue(text=who.job)
            yield fact(FactKind.OCCUPATION, f"tv-{300 + n:06d}", pid(n), value=job, preferred=True, evidence=own)
    married = PersonName(kind=NameKind.MARRIED, given="Marie", surname="Nováková", surname_id=surname_of("Nováková"))
    own = (EvidenceRef(record=RecordId("ci-000003"), persona=PersonaId("vy-000003")),)
    yield fact(FactKind.NAME, "tv-000401", pid(3), value=NameValue(name=married), evidence=own)


def _seen(
    k: int,
    record: str,
    person: int | None,
    role: PersonaRole,
    name: str = "",
    state: IdentificationState = IdentificationState.ACCEPTED,
) -> Iterator[Entity]:
    """The persona number `k` in the record; with a person also their identification (`zt-` of the same number)."""
    text = name or PEOPLE[person or 1].name
    given, surname = text.split(" ")
    yield Persona(
        id=PersonaId(f"vy-{k:06d}"),
        record=RecordId(record),
        role=role,
        names=(PersonaName(original=text, given=given, surname=surname, surname_id=surname_of(surname)),),
        attribution=attr(),
    )
    if person is not None:
        yield identification(f"zt-{k:04d}", f"vy-{k:06d}", pid(person), state)


def _family() -> Iterator[Entity]:
    k = 0
    for n, who in PEOPLE.items():
        proof = (EvidenceRef(record=RecordId(f"ci-{n:06d}")),)
        for parent in (who.father, who.mother):
            if parent is not None:
                k += 1
                certainty = Certainty.DISPUTED if (parent, n) == (17, 12) else Certainty.DOCUMENTED
                yield parent_child(
                    f"vz-{k:06d}", pid(parent), pid(n), preferred=True, certainty=certainty, evidence=proof
                )
    yield _other_father(k + 1)
    for n, c in COUPLES.items():
        proof = (EvidenceRef(record=RecordId("ci-000101" if n == 105 else f"ci-{c.first:06d}")),)
        event = CoupleEvent(
            kind=CoupleEventKind.MARRIAGE,
            date=when(c.married) if c.married else None,
            place=PlaceRef(place=_place(1)) if n == 105 else None,
            certainty=Certainty.DOCUMENTED,
            preferred=True,
            evidence=proof,
        )
        yield _couple(n, c.first, c.second, c.partner_name, (event,) if c.married else (), proof)


def _other_father(k: int) -> ParentChild:
    parent, child = OTHER_FATHER
    proof = (EvidenceRef(record=RecordId(f"ci-{child:06d}")),)
    return parent_child(f"vz-{k:06d}", pid(parent), pid(child), certainty=Certainty.DISPUTED, evidence=proof)


def _couple(
    n: int, first: int, second: int | None, name: str, events: tuple[CoupleEvent, ...], proof: tuple[EvidenceRef, ...]
) -> Couple:
    return couple(
        f"vz-{n:06d}",
        pid(first),
        pid(second) if second is not None else None,
        partner_name=PersonName(given=name) if name else None,
        events=events,
        certainty=Certainty.DOCUMENTED,
        evidence=proof,
    )


def _special_records() -> Iterator[Entity]:
    def record(n: int, source: int, kind: RecordKind, **more: object) -> Record:
        bare = Record(id=RecordId(f"ci-{n:06d}"), source=_source(source), kind=kind, attribution=attr())
        return evolve(bare, **more)

    yield record(
        101,
        3,
        RecordKind.MARRIAGE,
        date=when("11. 2. 1919"),
        place=PlaceRef(place=_place(1)),
        locator=SourceLocator(folio="7", entry="3"),
        url="https://archiv.example.org/kniha/3",
        title="Sňatek v Testově",
        transcript=Transcript(original="Bräutigam Müller, Braut Witwe", czech="Ženich mlynář, nevěsta vdova"),
        summary="Vdova {os-0009} si bere mlynáře {os-0008}.",
        media=(MediaId("so-000003"),),
    )
    yield from _seen(101, "ci-000101", 8, PersonaRole.GROOM)
    yield from _seen(102, "ci-000101", 9, PersonaRole.BRIDE, "Kateřina Hájková")
    yield from _seen(103, "ci-000101", None, PersonaRole.WITNESS, "Šimon Mlynář")
    yield record(102, 4, RecordKind.CASUALTY_LIST, date=when("12. 9. 1916"), title="Padl na frontě")
    yield from _seen(104, "ci-000102", 12, PersonaRole.SOLDIER)
    yield record(
        103,
        5,
        RecordKind.PHOTO,
        date=when("1984"),
        title="Fotka před dílnou",
        summary="Děda s vnukem.",
        media=(MediaId("so-000001"), MediaId("so-000002")),
    )
    yield from _seen(105, "ci-000103", 4, PersonaRole.DEPICTED)
    yield from _seen(106, "ci-000103", 1, PersonaRole.DEPICTED)
    yield record(104, 6, RecordKind.FAMILY_STORY, title="Vyprávění o mlýně", summary="{os-0008} mlýn vyhrál v kartách.")
    yield from _seen(107, "ci-000104", 8, PersonaRole.PRINCIPAL)
    yield record(105, 7, RecordKind.FAMILY_TREE_PERSON, title="Osoba z cizího stromu")  # has no page
    yield from _seen(108, "ci-000105", 14, PersonaRole.PRINCIPAL)
    yield record(106, 8, RecordKind.INDEX, date=when("1888"), title="Rejstřík, písmeno H")
    yield from _seen(109, "ci-000106", 12, PersonaRole.CHILD, state=IdentificationState.PROPOSED)
    told = (EvidenceRef(record=RecordId("ci-000104"), persona=PersonaId("vy-000107")),)
    yield fact(
        FactKind.BIRTH,
        "tv-000402",
        pid(8),
        value=EventValue(date=when("1884"), place=PlaceRef(place=_place(2))),
        certainty=Certainty.FAMILY,
        evidence=told,
    )
    # what a restricted fact stands on is nowhere either
    yield record(107, 6, RecordKind.FAMILY_STORY, title="Tajné vyprávění", summary="{os-0008} má tajný údaj.")
    yield from _seen(110, "ci-000107", 8, PersonaRole.PRINCIPAL)
    whispered = (EvidenceRef(record=RecordId("ci-000107"), persona=PersonaId("vy-000110")),)
    secret = fact(FactKind.OTHER, "tv-000403", pid(8), value=AttributeValue(text="tajný údaj"), evidence=whispered)
    yield evolve(secret, restriction=Restriction.CONFIDENTIAL)
    wrong = AttributeValue(text="vyvrácený údaj")
    yield fact(FactKind.RANK, "tv-000404", pid(8), value=wrong, certainty=Certainty.DISPROVED, evidence=told)
    nobody = (SearchId("hl-0002"),)
    yield fact(FactKind.EMIGRATION, "tv-000405", pid(8), negated=True, evidence=nobody)


@functools.cache
def _png(shade: int) -> bytes:
    """A small grey picture; stored without compression, so the bytes do not depend on the version of zlib."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + bytes((shade + x // 8 + y // 8) % 256 for x in range(300)) for y in range(200))
    head = struct.pack(">IIBBBBB", 300, 200, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows, 0)) + chunk(b"IEND", b"")


_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


def sample_files() -> dict[str, bytes]:
    """The files of the media, by the path in the project."""
    return {
        "dokumenty/foto/dilna-lic.png": _png(90),
        "dokumenty/foto/dilna-rub.png": _png(170),
        "dokumenty/matriky/snatek.png": _png(130),
        "dokumenty/listiny/smlouva.pdf": _PDF,
        "dokumenty/foto/nezverejnena.png": _png(40),
    }


def _media() -> Iterator[Entity]:
    kinds = (MediaKind.PHOTO, MediaKind.PHOTO, MediaKind.SCAN, MediaKind.DOCUMENT, MediaKind.PHOTO)
    captions = ("Před dílnou", "Věnování na rubu", "Zápis o sňatku", "Kupní smlouva na mlýn", "Jen pro nás")
    for n, (path, data) in enumerate(sample_files().items(), start=1):
        yield MediaFile(
            id=MediaId(f"so-{n:06d}"),
            kind=kinds[n - 1],
            path=path,
            sha256=hashlib.sha256(data).hexdigest(),
            size=len(data),
            mime="application/pdf" if path.endswith(".pdf") else "image/png",
            side={1: MediaSide.FRONT, 2: MediaSide.BACK}.get(n),
            publish=n != 5,
            caption=captions[n - 1],
            attribution=attr(),
        )


def _texts() -> Iterator[Entity]:
    mill = (
        "Mlýn u potoka koupil {os-0015} a po něm ho měl {os-0008}.\n\n"
        "**Mlýnské kolo** se točilo do roku 1948. Dodnes na něj *rád* vzpomíná {os-0001|Honzík}."
    )
    war = "{os-0012} padl {os-0012:umrti}.\n\n- narukoval\n- psal domů\n\nVíc je v [knize](https://example.org/kniha)."
    articles = ((1, "Mlýn u potoka", mill, True), (2, "Vozka ve válce", war, True), (3, "Nedopsaný", "Koncept.", False))
    for n, title, text, public in articles:
        yield Article(
            id=ArticleId(f"za-{n:04d}"),
            title=title,
            text=text,
            teaser="Jak rodina přišla k mlýnu." if n == 1 else None,
            order=n,
            public=public,
            on_home=n == 1,
            sources=(RecordId("ci-000008"), SourceId("zd-0001")) if n == 1 else (),
            places=(_place(3 if n == 1 else 1),),
            attribution=attr(),
        )
    notes = (
        (1, NoteKind.CONTEXT, "Mlynáři v Testově platili nájem <vrchnosti> & obci.", (pid(8),), True),
        (2, NoteKind.WORKING, "Ještě ověřit.", (pid(8),), False),
        (
            3,
            NoteKind.INTERESTING,
            "Uměla {os-0004|svému synovi} spravit cokoli.",
            (pid(9),),
            True,
        ),
        (4, NoteKind.CONTEXT, "Mlynářský rod od potoka.", (SurnameId("pj-0001"),), True),
    )
    for n, kind, text, about, public in notes:
        yield Note(id=NoteId(f"po-{n:04d}"), kind=kind, text=text, about=about, public=public, attribution=attr())
    yield SiteText(
        key=SiteTextKey.INTRO,
        title="Vítej u nás",
        paragraphs=("Rodina z Testova, jak ji známe z matrik.", "Začni třeba u {os-0004}."),
        media=MediaId("so-000001"),
        caption="Před dílnou",
        attribution=attr(),
    )
    yield SiteText(key=SiteTextKey.FOOTER, paragraphs=("Vymyšlená data pro zkoušení.",), attribution=attr())


def _research() -> Iterator[Entity]:
    questions = (
        (1, "Kdo byl otcem {os-0012}?", QuestionState.OPEN, (pid(12),), "Teta", True, LeadId("st-0001")),
        (2, "Kde stál mlýn?", QuestionState.ANSWERED, (pid(8),), None, False, None),
        (3, "Pamatuješ si na dílnu, kterou měl {os-0004}?", QuestionState.OPEN, (pid(4),), None, False, None),
    )
    for n, text, state, persons, audience, document, lead in questions:
        yield FamilyQuestion(
            id=QuestionId(f"ot-{n:04d}"),
            text=text,
            state=state,
            persons=persons,
            audience=audience,
            wants_document=document,
            lead=lead,
            attribution=attr(),
        )
    leads = (
        (1, LeadKind.HYPOTHESIS, LeadState.IN_PROGRESS, "Otec {os-0012}", "Dva Hájkové ve stejné vsi.", 12, True),
        (2, LeadKind.CLUE, LeadState.NEW, "Mlýn v pozemkové knize", "Kniha se dochovala.", 8, True),
        (3, LeadKind.RESEARCH_QUESTION, LeadState.CONFIRMED, "Kdy se přestěhovali?", "Mezi sčítáními.", 15, True),
        (4, LeadKind.POSSIBLE_MATCH, LeadState.REJECTED, "Jiný vozka", "Jmenovec z vedlejší vsi.", 12, True),
        (5, LeadKind.CLUE, LeadState.PARKED, "Neveřejná stopa", "Jen pro nás.", 8, False),
    )
    for n, kind, state, title, text, about, public in leads:
        path = ResearchPath(text="Projít sirotčí spisy", mode=PathMode.WRITTEN, state=PathState.OPEN)
        yield Lead(
            id=LeadId(f"st-{n:04d}"),
            kind=kind,
            state=state,
            title=title,
            description=text,
            about=(pid(about),),
            searches=(SearchId("hl-0001"),) if n == 1 else (),
            paths=(path,) if n == 1 else (),
            public=public,
            attribution=attr(),
        )
    searches = (
        (1, SearchResult.PARTIAL, "Najít křest {os-0012}", "Našli jsme dva stejného jména.", "Zkusit rejstřík.", 12),
        (2, SearchResult.NOT_FOUND, "Vystěhoval se {os-0008}?", "V seznamech není.", "", 8),
        (3, SearchResult.FOUND, "Sňatek {os-0008}", "Je na foliu 7.", "", 8),
        (4, SearchResult.UNAVAILABLE, "Sčítání Lhotka", "Kniha se restauruje.", "Zeptat se za rok.", 19),
        (5, None, "Křest {os-0019}", "", "", 19),
    )
    for n, result, goal, finding, next_step, about in searches:
        cover = Coverage(source=_source(1), thoroughness=Thoroughness.WITH_EVIDENCE, searched_for="příjmení")
        yield Search(
            id=SearchId(f"hl-{n:04d}"),
            goal=goal,
            started=date(2026, 3, n),
            ended=date(2026, 3, n) if result is not None else None,
            persons=(pid(about),),
            sources=(_source(1),),
            coverage=(cover,),
            result=result,
            finding=finding or None,
            next_step=next_step or None,
            folder=f"vyzkum/hledani-{n}",
            attribution=attr(),
        )
    reasonings = (
        (1, ReasoningKind.CONCLUSION, ReasoningState.VALID, "Mlynář a {os-0008} je jeden člověk.", 8),
        (2, ReasoningKind.IDENTIFICATION, ReasoningState.VALID, "Vdova ze sňatku je {os-0009}.", 9),
        (3, ReasoningKind.DEAD_END, ReasoningState.VALID, "Starší matrika shořela.", 15),
        (4, ReasoningKind.DECISION, ReasoningState.SUPERSEDED, "Za otce bereme staršího.", 12),
        (5, ReasoningKind.OBSERVATION, ReasoningState.WITHDRAWN, "Písař psal nečitelně.", 12),
    )
    for n, kind, state, text, about in reasonings:
        yield Reasoning(
            id=ReasoningId(f"uv-{n:04d}"),
            kind=kind,
            state=state,
            text=text,
            about=(pid(about),),
            attribution=attr(),
        )
