"""Byte-exact files of the codec: `data/golden/<kind>[.<variant>].json`. A change of the JSON encoding of any
kind shows up here; change a golden file only together with `DATA_FORMAT` or a deliberate model change."""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import get_origin

from pydantic import BaseModel

from rodokmen.model.base import evolve
from rodokmen.model.common import PlaceName, PlaceParent
from rodokmen.model.conclusions import AttributeValue, CoupleEvent, EventValue, NameValue
from rodokmen.model.dates import GenDate, PartialDate, Period
from rodokmen.model.enums import (
    AgeQualifier,
    Certainty,
    CoordsSource,
    CoupleEventKind,
    DateModifier,
    FactKind,
    Hierarchy,
    MediaSide,
    NameKind,
    PathMode,
    PathOwner,
    PathState,
    RecordKind,
    Restriction,
    Thoroughness,
)
from rodokmen.model.ids import (
    ContributionId,
    FactId,
    LeadId,
    MediaId,
    PersonaId,
    PersonId,
    PlaceId,
    ReasoningId,
    RecordId,
    RelationshipId,
    RepositoryId,
    SearchId,
    SourceId,
    SurnameId,
)
from rodokmen.model.kinds import Entity, EntityKind, decode_entity, encode_entity
from rodokmen.model.research import Coverage, ResearchPath, SearchTarget
from rodokmen.model.sets import IdSet, StrSet
from rodokmen.model.values import Age, Attribution, Coords, NameForm, PersonName, PlaceRef
from tests.factories import attr, couple, evidence_ref, fact, place, sample_entities

GOLDEN = Path(__file__).parent.parent / "data" / "golden"

_DATE = GenDate(original="3. 5. 1850", start=PartialDate(year=1850, month=5, day=3))
_RANGE = GenDate(
    original="1850–1852", modifier=DateModifier.BETWEEN, start=PartialDate(year=1850), end=PartialDate(year=1852)
)
_PLACE = PlaceRef(place=PlaceId("mi-0001"), original="Testow", house_number="12", uncertain=True)


def _fact_value(kind: FactKind) -> NameValue | EventValue | AttributeValue:
    match kind:
        case FactKind.NAME:
            return NameValue(
                name=PersonName(
                    kind=NameKind.MARRIED,
                    given="Anna",
                    surname="Testovská",
                    surname_id=SurnameId("pj-0001"),
                    forms=(NameForm(lang="de", given="Anna", surname="Testowsky"),),
                )
            )
        case FactKind.BIRTH:
            return EventValue(date=_DATE, place=_PLACE)
        case FactKind.DEATH:
            age = Age(original="asi 60 let", years=60, qualifier=AgeQualifier.ABOUT)
            return EventValue(date=_RANGE, place=_PLACE, age=age, cause="horečka")
        case FactKind.RESIDENCE:
            return AttributeValue(period=Period(start=_DATE, end=_RANGE), place=_PLACE)
        case (
            FactKind.BAPTISM
            | FactKind.BURIAL
            | FactKind.LEGITIMATION
            | FactKind.ADOPTION
            | FactKind.CONFIRMATION
            | FactKind.EMIGRATION
            | FactKind.IMMIGRATION
        ):
            return EventValue(date=_DATE)
        case _:
            return AttributeValue(text=f"text {kind.value}", date=_DATE)


def golden_entities() -> dict[str, Entity]:
    """File stem → entity: every kind of `sample_entities`, every fact kind, coordinates, and every set field
    with at least two items given out of order (IDs need not exist, nothing checks integrity here)."""
    s = sample_entities()
    out: dict[str, Entity] = {kind.value: e for kind, e in s.items()}
    for n, kind in enumerate(FactKind, start=10):
        out[f"fact.{kind.value}"] = fact(kind, f"tv-{n:06d}", "os-0001", value=_fact_value(kind))
    out["fact.negated"] = fact(
        FactKind.DEATH, "tv-000099", "os-0001", negated=True, preferred=True, evidence=(SearchId("hl-0001"),)
    )
    out["place.coords"] = evolve(
        place("mi-0002", parents=(PlaceParent(place=PlaceId("mi-0001"), hierarchy=Hierarchy.CIVIL),)),
        names=(PlaceName(text="Testov"), PlaceName(text="Testau", lang="de", period=Period(end=_DATE))),
        coords=Coords(lat=49.1234567, lon=17.5, source=CoordsSource.MANUAL, label="náves"),
        attribution=Attribution(by=attr().by, at=datetime(2026, 1, 2, 10, 0, tzinfo=UTC), changed=date(2026, 1, 3)),
    )
    out["couple.events"] = couple(
        "vz-000003",
        "os-0002",
        "os-0001",
        events=(
            CoupleEvent(
                kind=CoupleEventKind.MARRIAGE,
                date=_DATE,
                place=_PLACE,
                certainty=Certainty.DOCUMENTED,
                preferred=True,
                evidence=(evidence_ref("os-0001"),),
            ),
        ),
    )
    out["fact.place_certainty"] = fact(
        FactKind.BIRTH,
        "tv-000098",
        "os-0001",
        value=EventValue(place=PlaceRef(place=PlaceId("mi-0001"), place_certainty=Certainty.PROBABLE)),
    )
    out["fact.restriction"] = evolve(fact(FactKind.DEATH, "tv-000097", "os-0001"), restriction=Restriction.PRIVACY)
    out["media.side"] = evolve(s[EntityKind.MEDIA], side=MediaSide.BACK)
    out["family_question.lead"] = evolve(s[EntityKind.FAMILY_QUESTION], lead=LeadId("st-0001"))
    out["lead.paths"] = evolve(
        s[EntityKind.LEAD],
        id=LeadId("st-0003"),
        paths=(
            ResearchPath(
                text="Zeptat se rodiny",
                mode=PathMode.FAMILY,
                state=PathState.OPEN,
                target=RepositoryId("ar-0001"),
                owner=PathOwner.FAMILY,
            ),
        ),
    )
    out["surname.sets"] = evolve(s[EntityKind.SURNAME], stems=("zkusebn", "testovsk"))
    out["misreading.sets"] = evolve(s[EntityKind.MISREADING], scope=(PersonaId("vy-000002"), RecordId("ci-000001")))
    out["source.sets"] = evolve(s[EntityKind.SOURCE], places=(PlaceId("mi-0002"), PlaceId("mi-0001")))
    out["family_question.sets"] = evolve(
        s[EntityKind.FAMILY_QUESTION], persons=(PersonId("os-0002"), PersonId("os-0001"))
    )
    out["contribution.sets"] = evolve(
        s[EntityKind.CONTRIBUTION], processed=True, produced=(PersonId("os-0001"), ContributionId("pr-000002"))
    )
    out["article.sets"] = evolve(s[EntityKind.ARTICLE], places=(PlaceId("mi-10000"), PlaceId("mi-9999")))
    out["note.sets"] = evolve(s[EntityKind.NOTE], about=(PersonId("os-10000"), PersonId("os-9999")))
    out["search.sets"] = evolve(
        s[EntityKind.SEARCH],
        persons=(PersonId("os-0002"), PersonId("os-0001")),
        sources=(SourceId("zd-0002"), SourceId("zd-0001")),
        records=(RecordId("ci-000002"), RecordId("ci-000001")),
        produced=(PersonaId("vy-000001"), FactId("tv-000001")),
        media=(MediaId("so-000002"), MediaId("so-000001")),
    )
    out["search.target"] = evolve(
        s[EntityKind.SEARCH],
        coverage=(
            Coverage(
                source=SourceId("zd-0001"),
                target=SearchTarget(
                    surnames=("Zkušební", "Testovský"),
                    given=("Jan", "Adam"),
                    record_kinds=(RecordKind.INDEX, RecordKind.BIRTH),
                ),
                thoroughness=Thoroughness.WITH_EVIDENCE,
            ),
        ),
    )
    out["reasoning.sets"] = evolve(s[EntityKind.REASONING], about=(SourceId("zd-0001"), PersonId("os-0001")))
    out["lead.sets"] = evolve(
        s[EntityKind.LEAD],
        id=LeadId("st-0002"),
        about=(RelationshipId("vz-000001"), PersonId("os-0001")),
        searches=(SearchId("hl-0002"), SearchId("hl-0001")),
    )
    out["archive_request.sets"] = evolve(
        s[EntityKind.ARCHIVE_REQUEST],
        targets=(RepositoryId("ar-0002"), RepositoryId("ar-0001")),
        related=(ReasoningId("uv-0001"), LeadId("st-0001")),
    )
    return out


def _set_fields(model: type[BaseModel]) -> list[str]:
    """Fields declared as `IdSet[...]` or `StrSet`."""
    origins: dict[str, object] = {n: get_origin(f.annotation) or f.annotation for n, f in model.model_fields.items()}
    return [name for name, origin in origins.items() if origin in (IdSet, StrSet)]


def test_golden_files_byte_stable() -> None:
    for f in sorted(GOLDEN.glob("*.json")):
        kind = EntityKind(f.name.split(".")[0])
        b = f.read_bytes()
        assert encode_entity(decode_entity(kind, b)) == b, f.name


def test_golden_files_are_exactly_the_golden_entities() -> None:
    entities = golden_entities()
    assert {f.stem for f in GOLDEN.glob("*.json")} == set(entities)
    for stem, e in entities.items():
        assert (GOLDEN / f"{stem}.json").read_bytes() == encode_entity(e), stem


def test_golden_entities_cover_every_kind_fact_kind_and_set_field() -> None:
    entities = golden_entities()
    assert {stem.split(".")[0] for stem in entities} == {k.value for k in EntityKind}
    assert {stem.removeprefix("fact.") for stem in entities if stem.startswith("fact.")} >= {k.value for k in FactKind}
    models = {type(e) for e in entities.values()}
    expected = {(m, name) for m in models for name in _set_fields(m)}
    filled = {(type(e), name) for e in entities.values() for name in _set_fields(type(e)) if len(getattr(e, name)) >= 2}
    assert expected and filled == expected
