"""Finding drafts, local keys and building entities, on an invented family."""

from collections.abc import Callable
from datetime import UTC, datetime
from itertools import count

import pytest
from pydantic import JsonValue, ValidationError

from rodokmen.errors import RodokmenError
from rodokmen.model.conclusions import Couple, EventFact, Person
from rodokmen.model.enums import SearchResult, Thoroughness
from rodokmen.model.ids import (
    Agent,
    EntityId,
    FactId,
    LeadId,
    NoteId,
    PersonaId,
    PersonId,
    RecordId,
    RelationshipId,
    SourceId,
)
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Coverage
from rodokmen.write.edit import Update
from rodokmen.write.finding import Draft, Finding, SearchEnd, SearchStep
from rodokmen.write.resolve import build_entities, resolve_keys

NOW = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)
CLAUDE = Agent("claude")
PERSON: JsonValue = {"sex": "M", "life": "deceased"}


def fake_ids() -> Callable[[EntityKind], EntityId]:
    person, record, persona, fact, note = count(100), count(100), count(200), count(300), count(400)

    def new_id(kind: EntityKind) -> EntityId:
        match kind:
            case EntityKind.PERSON:
                return PersonId(f"os-{next(person):04d}")
            case EntityKind.RECORD:
                return RecordId(f"ci-{next(record):06d}")
            case EntityKind.PERSONA:
                return PersonaId(f"vy-{next(persona):06d}")
            case EntityKind.FACT:
                return FactId(f"tv-{next(fact):06d}")
            case EntityKind.SOURCE:
                return SourceId("zd-0700")
            case EntityKind.COUPLE:
                return RelationshipId("vz-000600")
            case EntityKind.LEAD:
                return LeadId("st-0500")
            case EntityKind.NOTE:
                return NoteId(f"po-{next(note):04d}")
            case _:
                raise AssertionError(f"unexpected ID for {kind}")

    return new_id


def no_ids(kind: EntityKind) -> EntityId:
    raise AssertionError(f"no ID may be used up, asked for {kind}")


def finding_with_keys() -> Finding:
    """A fact and a note without keys refer to a person, a record and a persona, some of them defined later."""
    return Finding(
        drafts=(
            Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON),
            Draft(
                kind=EntityKind.PERSONA,
                key="@otec_v_matrice",
                data={"record": "@krest", "role": "father", "names": [{"original": "Jan Testovský"}]},
            ),
            Draft(
                kind=EntityKind.FACT,
                data={
                    "kind": "birth",
                    "person": "@otec",
                    "certainty": "probable",
                    "evidence": [{"record": "@krest", "persona": "@otec_v_matrice"}],
                    "value": {},
                },
            ),
            Draft(
                kind=EntityKind.LEAD,
                key="@stopa",
                data={
                    "kind": "clue",
                    "state": "new",
                    "title": "Stopa",
                    "description": "Kdo byl {@otec|otec}, {@otec} ({@otec:roky})? Psáno @otec i os-0001 {os-0001}.",
                    "about": ["@otec", "os-0001"],
                },
            ),
            Draft(kind=EntityKind.RECORD, key="@krest", data={"source": "zd-0001", "kind": "birth"}),
        )
    )


def finding_referring(*keys: str) -> Finding:
    return Finding(drafts=(Draft(kind=EntityKind.NOTE, data={"kind": "context", "text": "x", "about": [*keys]}),))


def error_of(call: Callable[[], object]) -> RodokmenError:
    with pytest.raises(RodokmenError) as e:
        call()
    assert e.value.hint
    return e.value


def test_keys_resolved_everywhere():
    ids, f = resolve_keys(finding_with_keys(), fake_ids())
    assert ids == {
        "@otec": "os-0100",
        "@otec_v_matrice": "vy-000200",
        "#3": "tv-000300",
        "@stopa": "st-0500",
        "@krest": "ci-000100",
    }
    assert isinstance(ids["@otec"], PersonId)
    fact, lead = f.drafts[2].data, f.drafts[3].data
    assert isinstance(fact, dict) and isinstance(lead, dict)
    assert fact["evidence"] == [{"record": "ci-000100", "persona": "vy-000200"}]
    assert lead["description"] == (
        "Kdo byl {os-0100|otec}, {os-0100} ({os-0100:roky})? Psáno @otec i os-0001 {os-0001}."
    )
    assert lead["about"] == ["os-0100", "os-0001"]


def test_object_keys_are_not_resolved():
    f = Finding(
        drafts=(
            Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON),
            Draft(kind=EntityKind.NOTE, data={"@otec": "@otec", "@nikdo": 1}),
        )
    )
    _, resolved = resolve_keys(f, fake_ids())
    assert resolved.drafts[1].data == {"@otec": "os-0100", "@nikdo": 1}


def test_keys_in_updates_and_search_end():
    f = Finding(
        drafts=(Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON),),
        updates=(
            Update(
                id=NoteId("po-0001"),
                set={"text": "Viz {@otec}", "nested": {"person": "@otec"}},
                append={"about": ("@otec", "os-0001")},
                unset=("public",),
            ),
        ),
        search=SearchStep(
            cover=(Coverage(source=SourceId("zd-0001"), thoroughness=Thoroughness.ORIENTATION, note="{os-0001}"),),
            end=SearchEnd(result=SearchResult.FOUND, finding="Našel se {@otec|otec}", next_step="Rodiče {@otec}"),
        ),
    )
    _, resolved = resolve_keys(f, fake_ids())
    assert resolved.updates == (
        Update(
            id=NoteId("po-0001"),
            set={"text": "Viz {os-0100}", "nested": {"person": "os-0100"}},
            append={"about": ("os-0100", "os-0001")},
            unset=("public",),
        ),
    )
    assert f.search is not None and resolved.search is not None
    assert resolved.search.cover == f.search.cover
    assert resolved.search.end == SearchEnd(
        result=SearchResult.FOUND, finding="Našel se {os-0100|otec}", next_step="Rodiče {os-0100}"
    )


def test_finding_without_keys_is_unchanged():
    f = Finding(search=SearchStep(end=SearchEnd(result=SearchResult.NOT_FOUND, finding="Nic")))
    assert resolve_keys(f, no_ids) == ({}, f)


def test_unknown_key_lists_all():
    e = error_of(lambda: resolve_keys(finding_referring("@Otec", "@matka", "@Otec"), no_ids))
    assert e.code == "unresolved_key"
    assert "@matka" in e.message and e.message.count("@Otec") == 1


def test_unknown_key_in_marks_updates_and_search():
    f = Finding(
        drafts=(Draft(kind=EntityKind.NOTE, data={"kind": "context", "text": "Viz {@Děd|děd} a {@bába:roky}"}),),
        updates=(Update(id=PersonId("os-0001"), set={"a": "@prvni"}, append={"b": ("@druhy",)}),),
        search=SearchStep(end=SearchEnd(result=SearchResult.FOUND, finding="{@treti}")),
    )
    e = error_of(lambda: resolve_keys(f, no_ids))
    assert e.code == "unresolved_key"
    for key in ("@Děd", "@bába", "@prvni", "@druhy", "@treti"):
        assert key in e.message


def test_draft_without_key_cannot_be_referred_to():
    f = Finding(
        drafts=(
            Draft(kind=EntityKind.PERSON, data=PERSON),
            Draft(kind=EntityKind.NOTE, data={"kind": "context", "text": "x", "about": ["@1"]}),
        )
    )
    assert error_of(lambda: resolve_keys(f, no_ids)).code == "unresolved_key"


def test_duplicate_key():
    person = Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON)
    other = Draft(kind=EntityKind.PERSON, key="@matka", data=PERSON)
    e = error_of(lambda: resolve_keys(Finding(drafts=(person, other, person, other)), no_ids))
    assert e.code == "duplicate_key" and "@otec" in e.message and "@matka" in e.message


def test_key_definition_is_lowercase_ascii():
    with pytest.raises(ValidationError):
        Draft(kind=EntityKind.PERSON, key="@Otec", data=PERSON)


def test_site_text_has_no_draft():
    f = Finding(drafts=(Draft(kind=EntityKind.SITE_TEXT, data={"key": "intro"}),))
    e = error_of(lambda: resolve_keys(f, no_ids))
    assert e.code == "invalid_draft" and e.message.startswith("#1: ")


def test_update_id_is_typed_and_never_a_key():
    u = Update.model_validate_json('{"id": "os-0001"}')
    assert isinstance(u.id, PersonId)
    assert Update.model_validate_json(u.model_dump_json()) == u
    with pytest.raises(ValidationError):
        Update.model_validate_json('{"id": "@otec"}')


def test_build_entities_adds_id_and_attribution():
    ids, f = resolve_keys(finding_with_keys(), fake_ids())
    person, _, fact, lead, _ = build_entities(f, ids, CLAUDE, NOW)
    assert isinstance(person, Person) and isinstance(fact, EventFact)
    assert person.id == "os-0100" and fact.id == "tv-000300" and fact.person == "os-0100"
    assert {e.attribution.at for e in (person, fact, lead)} == {NOW}
    assert person.attribution.by == "claude"


def build(*drafts: Draft) -> Callable[[], object]:
    ids, f = resolve_keys(Finding(drafts=drafts), fake_ids())
    return lambda: build_entities(f, ids, CLAUDE, NOW)


def test_invalid_draft_names_key_and_field():
    e = error_of(build(Draft(kind=EntityKind.PERSON, key="@otec", data={"sex": "X", "life": "deceased"})))
    assert e.code == "invalid_draft" and e.message.startswith("@otec: sex: ")


def test_invalid_drafts_are_listed_all_at_once():
    e = error_of(
        build(
            Draft(kind=EntityKind.PERSON, key="@otec", data={"sex": "X"}),
            Draft(kind=EntityKind.FACT, data={"kind": "birth", "person": "@otec", "certainty": "probable"}),
        )
    )
    for part in ("@otec: sex: ", "@otec: life: ", "#2: evidence: ", "#2: value: "):
        assert part in e.message


def test_reference_of_wrong_kind_is_invalid():
    e = error_of(
        build(
            Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON),
            Draft(kind=EntityKind.RECORD, key="@krest", data={"source": "@otec", "kind": "birth"}),
        )
    )
    assert e.message.startswith("@krest: source: ") and "os-0100" in e.message


@pytest.mark.parametrize("field", ["id", "attribution"])
def test_draft_must_not_set_what_the_application_fills_in(field: str):
    e = error_of(build(Draft(kind=EntityKind.PERSON, key="@otec", data={"sex": "M", "life": "deceased", field: "x"})))
    assert e.code == "invalid_draft" and e.message.startswith(f"@otec: {field}: ")


def test_draft_data_must_be_an_object():
    e = error_of(build(Draft(kind=EntityKind.PERSON, data=["M"])))
    assert e.code == "invalid_draft" and e.message.startswith("#1: ")


SOURCE = Draft(
    kind=EntityKind.SOURCE,
    key="@kniha",
    data={"kind": "parish_register", "title": "Křtěnka Testov", "quality": "original"},
)


def step_of(*cover: JsonValue) -> SearchStep:
    return SearchStep.model_validate({"cover": [*cover]})


def test_coverage_of_a_source_from_the_same_finding():
    raw: JsonValue = {"source": "@kniha", "thoroughness": "orientation", "note": "Hledán {@otec|otec}"}
    done = Coverage(source=SourceId("zd-0001"), thoroughness=Thoroughness.ORIENTATION)
    f = Finding(
        drafts=(SOURCE, Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON)),
        search=SearchStep(cover=(done, *step_of(raw).cover)),
    )
    f = Finding.model_validate_json(f.model_dump_json())  # the raw coverage survives a round trip
    _, resolved = resolve_keys(f, fake_ids())
    assert resolved.search is not None
    assert resolved.search.coverages == (
        done,
        Coverage(source=SourceId("zd-0700"), thoroughness=Thoroughness.ORIENTATION, note="Hledán {os-0100|otec}"),
    )


def test_coverage_with_a_key_only_in_a_mark():
    raw: JsonValue = {"source": "zd-0001", "thoroughness": "orientation", "searched_for": "{@otec}"}
    f = Finding(drafts=(Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON),), search=step_of(raw))
    _, resolved = resolve_keys(f, fake_ids())
    assert resolved.search is not None
    assert resolved.search.coverages[0].searched_for == "{os-0100}"


def test_coverage_without_a_key_is_validated_when_read():
    assert isinstance(step_of({"source": "zd-0001", "thoroughness": "orientation"}).cover[0], Coverage)
    with pytest.raises(ValidationError) as e:
        step_of({"source": "zd-0001", "thoroughness": "velká"})
    assert [(p["loc"][:2], p["loc"][-1]) for p in e.value.errors()] == [(("cover", 0), "thoroughness")]
    with pytest.raises(ValidationError):
        step_of("zd-0001")


def test_coverages_of_an_unresolved_step_are_refused():
    with pytest.raises(ValueError, match="resolve_keys"):
        _ = step_of({"source": "@kniha", "thoroughness": "orientation"}).coverages


def test_unknown_key_in_coverage():
    f = Finding(search=step_of({"source": "@Kniha", "thoroughness": "orientation", "note": "{@nikdo}"}))
    e = error_of(lambda: resolve_keys(f, no_ids))
    assert e.code == "unresolved_key" and "@Kniha" in e.message and "@nikdo" in e.message


def test_invalid_coverage_names_position_and_field():
    f = Finding(
        drafts=(SOURCE,),
        search=step_of(
            {"source": "zd-0001", "thoroughness": "orientation"},
            {"source": "@kniha", "thoroughness": "velká", "strana": 1},
        ),
    )
    e = error_of(lambda: resolve_keys(f, fake_ids()))
    assert e.code == "invalid_draft"
    assert e.message.startswith("cover #2: thoroughness: ") and "cover #2: strana: " in e.message


def couple(partners: JsonValue) -> Draft:
    evidence: JsonValue = [{"record": "ci-000001"}]
    return Draft(
        kind=EntityKind.COUPLE,
        key="@par",
        data={
            "partners": partners,
            "child_order": ["os-0009", "os-0008"],
            "certainty": "probable",
            "evidence": evidence,
        },
    )


def test_partners_are_sorted_by_id():
    ids, f = resolve_keys(
        Finding(drafts=(couple(["@zena", "os-0001"]), Draft(kind=EntityKind.PERSON, key="@zena", data=PERSON))),
        fake_ids(),
    )
    built = build_entities(f, ids, CLAUDE, NOW)[0]
    assert isinstance(built, Couple)
    assert built.partners == ("os-0001", "os-0100")
    assert built.child_order == ("os-0009", "os-0008")


def test_partners_are_sorted_by_number_not_text():
    ids, f = resolve_keys(Finding(drafts=(couple(["os-10000", "os-9999"]),)), fake_ids())
    built = build_entities(f, ids, CLAUDE, NOW)[0]
    assert isinstance(built, Couple) and built.partners == ("os-9999", "os-10000")


@pytest.mark.parametrize("partners", [None, "os-0001", ["os-0002", "nikdo"], ["os-0002", 1], ["os-0001", "os-0001"]])
def test_bad_partners_stay_an_invalid_draft(partners: JsonValue):
    e = error_of(build(couple(partners)))
    assert e.code == "invalid_draft" and e.message.startswith("@par: ")


@pytest.mark.parametrize("text", ["Viz {@otec-x} dál", "Viz { @otec} dál", "Viz {@otec dál", "Viz {@otec|} dál", "{@}"])
def test_malformed_mark_is_an_unresolved_key(text: str):
    """Also in a plain text field, where no validation of marks would catch it."""
    person = Draft(kind=EntityKind.PERSON, key="@otec", data=PERSON)
    place = Draft(kind=EntityKind.PLACE, data={"kind": "village", "names": [{"text": "Testov"}], "note": text})
    e = error_of(lambda: resolve_keys(Finding(drafts=(person, place)), no_ids))
    assert e.code == "unresolved_key" and "@" in e.message


def test_malformed_mark_in_coverage_is_an_unresolved_key():
    f = Finding(search=step_of({"source": "zd-0001", "thoroughness": "orientation", "note": "{ @otec}"}))
    assert error_of(lambda: resolve_keys(f, no_ids)).code == "unresolved_key"


def test_partners_are_not_sorted_when_one_is_no_person():
    """The index in the problem is the one the writer sent."""
    e = error_of(build(couple(["os-0002", "ci-000001"])))
    assert e.message == "@par: partners.1: 'ci-000001' není PersonId (os-0000)"


def test_problems_of_a_draft_stay_short():
    e = error_of(build(Draft(kind=EntityKind.NOTE, data={"kind": "context", "text": "x", "about": ["os-1"]})))
    assert e.message == "#1: about.0: 'os-1' není platné ID"
