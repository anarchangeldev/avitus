"""Enumerations of the model (typy.md chapter 4); values match the file format."""

from enum import StrEnum


class Sex(StrEnum):
    M = "M"
    F = "F"
    U = "U"


class LifeStatus(StrEnum):
    DECEASED = "deceased"
    LIVING = "living"
    UNKNOWN = "unknown"


class PrivacyOverride(StrEnum):
    HIDE = "hide"
    PUBLISH = "publish"


class Restriction(StrEnum):
    """GEDCOM `RESN`. A confidential or private fact is on no website; a locked one only must not be changed."""

    CONFIDENTIAL = "confidential"
    PRIVACY = "privacy"
    LOCKED = "locked"


class Certainty(StrEnum):
    DOCUMENTED = "documented"
    PROBABLE = "probable"
    FAMILY = "family"
    FOREIGN_TREE = "foreign_tree"
    DISPUTED = "disputed"
    DISPROVED = "disproved"

    def quay(self) -> int | None:
        """GEDCOM `QUAY` of this certainty; `None` = not exported. Ties as in the choice of the preferred fact."""
        match self:
            case Certainty.DOCUMENTED:
                return 3
            case Certainty.PROBABLE:
                return 2
            case Certainty.FAMILY | Certainty.FOREIGN_TREE:
                return 1
            case Certainty.DISPUTED:
                return 0
            case Certainty.DISPROVED:
                return None


class SourceQuality(StrEnum):
    ORIGINAL = "original"
    DERIVATIVE = "derivative"
    AUTHORED = "authored"


class InformationQuality(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    UNDETERMINED = "undetermined"


class EvidenceKind(StrEnum):
    DIRECT = "direct"
    INDIRECT = "indirect"
    NEGATIVE = "negative"


class DateModifier(StrEnum):
    EXACT = "exact"
    BEFORE = "before"
    AFTER = "after"
    BETWEEN = "between"
    FROM_TO = "from_to"


class DateQuality(StrEnum):
    STATED = "stated"
    ABOUT = "about"
    CALCULATED = "calculated"
    ESTIMATED = "estimated"


class Calendar(StrEnum):
    GREGORIAN = "gregorian"
    JULIAN = "julian"


class AgeQualifier(StrEnum):
    EXACT = "exact"
    ABOUT = "about"
    LESS_THAN = "less_than"
    MORE_THAN = "more_than"


class CoordsSource(StrEnum):
    OSM = "osm"
    RUIAN = "ruian"
    MANUAL = "manual"


class NameKind(StrEnum):
    BIRTH = "birth"
    MARRIED = "married"
    ALIAS = "alias"
    RELIGIOUS = "religious"
    NICKNAME = "nickname"
    HOUSE_NAME = "house_name"


class Cardinality(StrEnum):
    SINGLE = "single"
    MULTIPLE = "multiple"


class FactKind(StrEnum):
    NAME = "name"
    BIRTH = "birth"
    BAPTISM = "baptism"
    DEATH = "death"
    BURIAL = "burial"
    LEGITIMATION = "legitimation"
    ADOPTION = "adoption"
    CONFIRMATION = "confirmation"
    EMIGRATION = "emigration"
    IMMIGRATION = "immigration"
    OCCUPATION = "occupation"
    SOCIAL_STATUS = "social_status"
    RESIDENCE = "residence"
    DOMICILE = "domicile"
    RELIGION = "religion"
    MILITARY_SERVICE = "military_service"
    RANK = "rank"
    TITLE = "title"
    EDUCATION = "education"
    PROPERTY = "property"
    ORIGIN = "origin"
    MEMORIAL = "memorial"
    OTHER = "other"


EVENT_FACTS = (
    FactKind.BIRTH,
    FactKind.BAPTISM,
    FactKind.DEATH,
    FactKind.BURIAL,
    FactKind.LEGITIMATION,
    FactKind.ADOPTION,
    FactKind.CONFIRMATION,
    FactKind.EMIGRATION,
    FactKind.IMMIGRATION,
)
SINGLE_FACTS = (FactKind.BIRTH, FactKind.BAPTISM, FactKind.DEATH, FactKind.BURIAL, FactKind.LEGITIMATION)


def cardinality(kind: FactKind, name_kind: NameKind | None = None) -> Cardinality:
    if kind is FactKind.NAME:
        return Cardinality.SINGLE if name_kind is NameKind.BIRTH else Cardinality.MULTIPLE
    return Cardinality.SINGLE if kind in SINGLE_FACTS else Cardinality.MULTIPLE


class ParentKind(StrEnum):
    BIOLOGICAL = "biological"
    ADOPTIVE = "adoptive"
    STEP = "step"
    FOSTER = "foster"
    PUTATIVE = "putative"
    UNKNOWN = "unknown"


class CoupleEventKind(StrEnum):
    MARRIAGE = "marriage"
    BANNS = "banns"
    ENGAGEMENT = "engagement"
    DIVORCE = "divorce"
    ANNULMENT = "annulment"


class PersonaRole(StrEnum):
    CHILD = "child"
    FATHER = "father"
    MOTHER = "mother"
    GODPARENT = "godparent"
    GRANDFATHER = "grandfather"
    GRANDMOTHER = "grandmother"
    GROOM = "groom"
    BRIDE = "bride"
    HUSBAND = "husband"
    WIFE = "wife"
    WITNESS = "witness"
    DECEASED = "deceased"
    SPOUSE = "spouse"
    SIBLING = "sibling"
    RELATIVE = "relative"
    SOLDIER = "soldier"
    MIDWIFE = "midwife"
    PRIEST = "priest"
    INFORMANT = "informant"
    PROXY_GODPARENT = "proxy_godparent"  # stood in for the godparent
    HEIR = "heir"
    SELLER = "seller"
    BUYER = "buyer"
    GUARDIAN = "guardian"
    HEAD_OF_HOUSEHOLD = "head_of_household"
    HOUSEHOLD_MEMBER = "household_member"
    FOSTER_MOTHER = "foster_mother"
    DEPICTED = "depicted"
    AUTHOR = "author"
    PRINCIPAL = "principal"
    MENTION = "mention"


class PersonaRelKind(StrEnum):
    PARENT_OF = "parent_of"
    CHILD_OF = "child_of"
    SPOUSE_OF = "spouse_of"
    WIDOW_OF = "widow_of"
    SIBLING_OF = "sibling_of"
    OTHER = "other"


class DetailKind(StrEnum):
    EVENT_DATE = "event_date"
    BIRTH_DATE = "birth_date"
    BAPTISM_DATE = "baptism_date"
    DEATH_DATE = "death_date"
    BURIAL_DATE = "burial_date"
    MARRIAGE_DATE = "marriage_date"
    EVENT_PLACE = "event_place"
    RESIDENCE = "residence"
    ORIGIN = "origin"
    BIRTH_PLACE = "birth_place"
    BAPTISM_PLACE = "baptism_place"  # this one and the two below: the event has no date to stand after
    DEATH_PLACE = "death_place"
    BURIAL_PLACE = "burial_place"
    AGE = "age"
    LEGITIMACY = "legitimacy"
    OCCUPATION = "occupation"
    SOCIAL_STATUS = "social_status"
    MARITAL_STATUS = "marital_status"
    RELIGION = "religion"
    CAUSE_OF_DEATH = "cause_of_death"
    HOUSE_NAME = "house_name"
    DOMICILE = "domicile"
    MILITARY_UNIT = "military_unit"
    SEX = "sex"
    OTHER = "other"


class Legitimacy(StrEnum):
    LEGITIMATE = "legitimate"
    ILLEGITIMATE = "illegitimate"
    LEGITIMATED = "legitimated"


class RecordState(StrEnum):
    CURRENT = "current"
    REMOVED_IN_SOURCE = "removed_in_source"  # a repeated import no longer found it


class RecordKind(StrEnum):
    BIRTH = "birth"
    MARRIAGE = "marriage"
    BANNS = "banns"
    DEATH = "death"
    INDEX = "index"
    CENSUS = "census"
    CASUALTY_LIST = "casualty_list"
    LAND_RECORD = "land_record"
    FAMILY_TREE_PERSON = "family_tree_person"
    FAMILY_TREE_FAMILY = "family_tree_family"
    FAMILY_STORY = "family_story"
    DOCUMENT = "document"
    PHOTO = "photo"
    GRAVESTONE = "gravestone"
    OBITUARY = "obituary"
    NEWSPAPER = "newspaper"
    MARRIAGE_CONTRACT = "marriage_contract"
    ORPHAN_RECORD = "orphan_record"
    DOMICILE_CERTIFICATE = "domicile_certificate"
    OTHER = "other"


class SourceKind(StrEnum):
    PARISH_REGISTER = "parish_register"
    PARISH_REGISTER_DUPLICATE = "parish_register_duplicate"
    INDEX = "index"
    CENSUS = "census"
    LAND_RECORD = "land_record"
    FAMILY_TREE = "family_tree"
    FAMILY_STORY = "family_story"
    DOCUMENT = "document"
    PHOTO = "photo"
    NEWSPAPER = "newspaper"
    CASUALTY_LIST = "casualty_list"
    GRAVESTONE = "gravestone"
    WEB = "web"
    ARCHIVAL_FOND = "archival_fond"
    BOOK = "book"
    ORPHAN_BOOK = "orphan_book"
    MILITARY_RECORD = "military_record"
    POLICE_REGISTRATION = "police_registration"
    DOMICILE_RECORD = "domicile_record"
    CONSCRIPTION = "conscription"  # a list of inhabitants made for the army
    OTHER = "other"


class RepositoryKind(StrEnum):
    ARCHIVE = "archive"
    REGISTRY_OFFICE = "registry_office"
    LIBRARY = "library"
    MUSEUM = "museum"
    PARISH = "parish"
    WEBSITE = "website"
    PRIVATE = "private"
    OTHER = "other"


class PlaceKind(StrEnum):
    COUNTRY = "country"
    LAND = "land"
    REGION = "region"
    DISTRICT = "district"
    MANOR = "manor"
    PARISH = "parish"
    MUNICIPALITY = "municipality"
    TOWN_PART = "town_part"
    VILLAGE = "village"
    SETTLEMENT = "settlement"
    STREET = "street"
    CEMETERY = "cemetery"
    CHURCH = "church"
    BUILDING = "building"
    CADASTRAL_AREA = "cadastral_area"
    JUDICIAL_DISTRICT = "judicial_district"
    DEANERY = "deanery"
    DIOCESE = "diocese"
    LOCALITY = "locality"
    UNKNOWN = "unknown"


class PlaceNameKind(StrEnum):
    OFFICIAL = "official"
    HISTORICAL = "historical"
    GERMAN = "german"
    LATIN = "latin"


class HouseNumberKind(StrEnum):
    CONSCRIPTION = "conscription"  # „číslo popisné“
    ORIENTATION = "orientation"
    OTHER = "other"


class Hierarchy(StrEnum):
    CIVIL = "civil"
    CHURCH = "church"
    MANOR = "manor"


class IdentificationState(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class SearchResult(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class Thoroughness(StrEnum):
    WITH_EVIDENCE = "with_evidence"
    ORIENTATION = "orientation"
    INDEX_ONLY = "index_only"


class ReasoningKind(StrEnum):
    CONCLUSION = "conclusion"
    IDENTIFICATION = "identification"
    DEAD_END = "dead_end"
    DECISION = "decision"
    OBSERVATION = "observation"


class ReasoningState(StrEnum):
    VALID = "valid"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"


class LeadKind(StrEnum):
    CLUE = "clue"
    HYPOTHESIS = "hypothesis"
    RESEARCH_QUESTION = "research_question"
    POSSIBLE_MATCH = "possible_match"


class LeadState(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    PARKED = "parked"


class PathMode(StrEnum):
    ONLINE = "online"
    BROWSER = "browser"
    WRITTEN = "written"
    FAMILY = "family"


class PathOwner(StrEnum):
    """Who the path waits for."""

    CLAUDE = "claude"
    USER = "user"
    FAMILY = "family"


class PathState(StrEnum):
    OPEN = "open"
    DONE = "done"
    PARKED = "parked"
    REJECTED = "rejected"


class Effort(StrEnum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


class RequestState(StrEnum):
    COLLECTED = "collected"
    PREPARED = "prepared"
    SENT = "sent"
    ANSWERED = "answered"
    CLOSED = "closed"


class MediaKind(StrEnum):
    SCAN = "scan"
    CROP = "crop"
    FRAME = "frame"
    PHOTO = "photo"
    PORTRAIT = "portrait"  # one person; the first of the card stands beside the name
    DOCUMENT = "document"
    PAGE = "page"
    QUERY_OUTPUT = "query_output"
    TREE_EXPORT = "tree_export"


class MediaSide(StrEnum):
    """The back belongs to the front before it in the same `media` list."""

    FRONT = "front"
    BACK = "back"


class QuestionState(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    PARKED = "parked"


class ContributionKind(StrEnum):
    ANSWER = "answer"
    MESSAGE = "message"
    FILE = "file"


class NoteKind(StrEnum):
    CONTEXT = "context"
    INTERESTING = "interesting"
    WORKING = "working"


class SiteTextKey(StrEnum):
    INTRO = "intro"
    FOOTER = "footer"


class MisreadingField(StrEnum):
    SURNAME = "surname"
    GIVEN = "given"
    PLACE = "place"
    DATE = "date"
    OTHER = "other"
