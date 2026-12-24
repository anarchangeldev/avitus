"""Czech words for the enum values: what `--text` output, messages and the list of differences of the conversion
say (the reader is not a programmer). JSON keeps the English values.

`label` takes a member and knows its enum, so one value may have a different word in each (`birth`: „narození“ as
a fact, „rodné“ as a name). `czech` is the one map over all values and old keys that the conversion uses: there the
same value means the same thing in every enum, and an unknown one stays as it is.
"""

from enum import StrEnum

from rodokmen.model.enums import (
    Certainty,
    Effort,
    FactKind,
    Hierarchy,
    HouseNumberKind,
    IdentificationState,
    LeadState,
    LifeStatus,
    MediaSide,
    NameKind,
    ParentKind,
    PathMode,
    PathState,
    PersonaRole,
    PlaceKind,
    PlaceNameKind,
    ReasoningKind,
    ReasoningState,
    RecordKind,
    RequestState,
    Restriction,
    SearchResult,
    Sex,
    SourceKind,
    Thoroughness,
)
from rodokmen.model.kinds import EntityKind

_CS = {
    # kinds of facts
    "name": "jméno",
    "birth": "narození",
    "baptism": "křest",
    "death": "úmrtí",
    "burial": "pohřeb",
    "legitimation": "legitimace",
    "adoption": "adopce",
    "confirmation": "biřmování",
    "emigration": "vystěhování",
    "immigration": "přistěhování",
    "occupation": "povolání",
    "social_status": "společenské postavení",
    "residence": "bydliště",
    "domicile": "domovská obec",
    "religion": "náboženství",
    "military_service": "vojenská služba",
    "rank": "hodnost",
    "title": "titul",
    "education": "vzdělání",
    "property": "majetek",
    "origin": "původ",
    "memorial": "pamětní deska",
    "other": "jiné",
    # kinds of records and sources
    "marriage": "sňatek",
    "banns": "ohláška",
    "index": "rejstřík",
    "census": "soupis obyvatel",
    "casualty_list": "seznam padlých",
    "land_record": "pozemková kniha",
    "family_tree_person": "osoba ze stromu",
    "family_tree_family": "rodina ze stromu",
    "family_tree": "rodinný strom",
    "family_story": "rodinné vyprávění",
    "document": "dokument",
    "photo": "fotografie",
    "gravestone": "náhrobek",
    "obituary": "parte",
    "newspaper": "noviny",
    "parish_register": "matrika",
    "parish_register_duplicate": "druhopis matriky",
    "web": "web",
    "marriage_contract": "svatební smlouva",
    "orphan_record": "sirotčí zápis",
    "domicile_certificate": "domovský list",
    "orphan_book": "sirotčí kniha",
    "military_record": "vojenské záznamy",
    "police_registration": "policejní přihláška",
    "domicile_record": "domovské záznamy",
    "conscription": "konskripční soupis",
    "archival_fond": "archivní fond",
    "book": "kniha",
    # quality of a source
    "original": "originál",
    "derivative": "opis",
    "authored": "autorské dílo",
    # kinds of places
    "country": "země",
    "land": "zemské území",
    "region": "kraj",
    "district": "okres",
    "manor": "panství",
    "parish": "farnost",
    "municipality": "obec",
    "town_part": "část města",
    "village": "vesnice",
    "settlement": "osada",
    "street": "ulice",
    "cemetery": "hřbitov",
    "church": "kostel",
    "building": "budova",
    "cadastral_area": "katastrální území",
    "judicial_district": "soudní okres",
    "deanery": "vikariát",
    "diocese": "diecéze",
    "locality": "lokalita",
    "unknown": "neznámý",
    # state of a request
    "collected": "sbíráno",
    "prepared": "připraveno",
    "sent": "odesláno",
    "answered": "zodpovězeno",
    "closed": "uzavřeno",
    # notes, dates
    "working": "pracovní",
    "context": "souvislost",
    "interesting": "zajímavost",
    "between": "mezi daty",
    "from_to": "od–do",
    "calculated": "dopočtené",
    # old trust values
    "nizka": "nízká",
    "stredni": "střední",
    "vysoka": "vysoká",
}


def czech(value: StrEnum | str) -> str:
    """The Czech word for an enum value (or its old key), or the value itself when unknown."""
    key = value.value if isinstance(value, StrEnum) else value
    return _CS.get(key, key)


def _shared(enum: type[StrEnum]) -> dict[str, str]:
    """The words of `enum` from the common map."""
    return {member.value: _CS[member.value] for member in enum if member.value in _CS}


# keyed by the value: members of two enums with one value are equal, so they cannot share a dict
_LABELS: dict[type[StrEnum], dict[str, str]] = {
    FactKind: _shared(FactKind),
    RecordKind: _shared(RecordKind),
    PlaceKind: _shared(PlaceKind),
    SourceKind: _shared(SourceKind),
    PersonaRole: {
        "child": "dítě",
        "father": "otec",
        "mother": "matka",
        "godparent": "za kmotra",
        "grandfather": "dědeček",
        "grandmother": "babička",
        "groom": "ženich",
        "bride": "nevěsta",
        "husband": "manžel",
        "wife": "manželka",
        "witness": "svědek",
        "deceased": "zemřelá osoba",
        "spouse": "druhý z manželů",
        "sibling": "sourozenec",
        "relative": "příbuzná osoba",
        "soldier": "voják",
        "midwife": "porodní bába",
        "priest": "kněz",
        "informant": "kdo to ohlásil",
        "proxy_godparent": "zástup za kmotra",
        "heir": "dědic",
        "seller": "prodávající",
        "buyer": "kupující",
        "guardian": "poručník",
        "head_of_household": "hlava domácnosti",
        "household_member": "člen domácnosti",
        "foster_mother": "pěstounka",
        "depicted": "na snímku",
        "author": "autor",
        "principal": "hlavní osoba",
        "mention": "zmínka",
    },
    PlaceNameKind: {"official": "úřední", "historical": "historické", "german": "německé", "latin": "latinské"},
    HouseNumberKind: {"conscription": "popisné", "orientation": "orientační", "other": "jiné"},
    Sex: {"M": "muž", "F": "žena", "U": "pohlaví neznámé"},
    LifeStatus: {"deceased": "zemřelý", "living": "žijící", "unknown": "neznámo, zda žije"},
    Certainty: {
        "documented": "doloženo",
        "probable": "pravděpodobné",
        "family": "z rodiny",
        "foreign_tree": "z cizího stromu",
        "disputed": "sporné",
        "disproved": "vyvrácené",
    },
    Restriction: {"confidential": "důvěrné", "privacy": "soukromé", "locked": "zamčené"},
    MediaSide: {"front": "líc", "back": "rub"},
    ParentKind: {
        "biological": "vlastní",
        "adoptive": "adoptivní",
        "step": "nevlastní",
        "foster": "pěstounský",
        "putative": "domnělý",
        "unknown": "neurčený",
    },
    NameKind: {
        "birth": "rodné",
        "married": "po sňatku",
        "alias": "jinak",
        "religious": "řeholní",
        "nickname": "přezdívka",
        "house_name": "po chalupě",
    },
    IdentificationState: {"proposed": "navržené", "accepted": "přijaté", "rejected": "zamítnuté"},
    LeadState: {
        "new": "nová",
        "in_progress": "rozpracovaná",
        "confirmed": "potvrzená",
        "rejected": "zamítnutá",
        "parked": "odložená",
    },
    PathMode: {"online": "online", "browser": "v prohlížeči", "written": "písemně", "family": "od rodiny"},
    PathState: {"open": "otevřená", "done": "hotová", "parked": "odložená", "rejected": "zamítnutá"},
    Effort: {"small": "malá pracnost", "medium": "střední pracnost", "large": "velká pracnost"},
    ReasoningKind: {
        "conclusion": "závěr",
        "identification": "ztotožnění",
        "dead_end": "slepá ulička",
        "decision": "rozhodnutí",
        "observation": "pozorování",
    },
    SearchResult: {"found": "nalezeno", "not_found": "nenalezeno", "partial": "částečně", "unavailable": "nedostupné"},
    Thoroughness: {"with_evidence": "s doklady", "orientation": "orientačně", "index_only": "jen rejstřík"},
    Hierarchy: {"civil": "správní", "church": "církevní", "manor": "panská"},
    ReasoningState: {"valid": "platná", "superseded": "nahrazená", "withdrawn": "odvolaná"},
    RequestState: _shared(RequestState),
    EntityKind: {
        "repository": "úložiště",
        "source": "pramen",
        "record": "zápis",
        "persona": "persona",
        "person": "osoba",
        "fact": "fakt",
        "identification": "ztotožnění",
        "parent_child": "vztah rodič–dítě",
        "couple": "pár",
        "place": "místo",
        "surname": "příjmení",
        "misreading": "chybné čtení",
        "media": "soubor",
        "search": "hledání",
        "reasoning": "úvaha",
        "lead": "stopa",
        "archive_request": "žádost do archivu",
        "family_question": "otázka na rodinu",
        "contribution": "příspěvek rodiny",
        "note": "poznámka",
        "article": "článek",
        "site_text": "text webu",
    },
}
MAPPED = tuple(_LABELS)

# the state of an identification said about the persona: in its line on a person card, and in `person find`
PERSONA_LINE_STATE = {
    IdentificationState.ACCEPTED: "přijatá",
    IdentificationState.PROPOSED: "navržená",
    IdentificationState.REJECTED: "zamítnutá",
}
PERSONA_STATE = {
    IdentificationState.ACCEPTED: "ztotožněná",
    IdentificationState.PROPOSED: "navržené ztotožnění",
    IdentificationState.REJECTED: "ztotožnění zamítnuto",  # not listed without a person
    None: "neztotožněná",
}


_DECEASED_BY_SEX = {Sex.M: "zemřelý", Sex.F: "zemřelá", Sex.U: "zemřel(a)"}


def life_label(life: LifeStatus, sex: Sex) -> str:
    """`label` of a life status said about a person of this sex."""
    return _DECEASED_BY_SEX[sex] if life is LifeStatus.DECEASED else label(life)


def label(member: StrEnum) -> str:
    """The Czech word for a member of an enum in `MAPPED`."""
    return _LABELS[type(member)][member.value]
