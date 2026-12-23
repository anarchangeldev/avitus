from pathlib import Path

import pytest

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventFact, EventValue, Identification, ParentChild
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import Certainty
from rodokmen.model.family import FamilyQuestion
from rodokmen.model.ids import MediaId, PlaceId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Lead, Reasoning, Search
from rodokmen.model.sources import Record
from rodokmen.model.values import PlaceRef, Transcript
from rodokmen.site.model import Edition, Research, SiteProblem
from rodokmen.site.research import questions, research
from rodokmen.site.texts import captioned, excused_html
from tests.site.family import pid
from tests.site.project import sampled, site_context
from tests.site.sample import sample_site


def made(tmp_path: Path, *changed: Entity) -> tuple[Research, list[SiteProblem]]:
    with site_context(tmp_path, Edition.VSE, *changed) as ctx:
        found = research(ctx)
        assert found is not None
        return found, ctx.problems


def test_research_comes_to_the_sample(tmp_path: Path) -> None:
    got, problems = made(tmp_path)
    expected = sample_site(Edition.VSE).research
    assert expected is not None and problems == []
    records = {r.id: r for r in got.records}
    assert records.keys() == {r.id for r in expected.records}
    for r in expected.records:
        assert evolve(records[r.id], where="", date=r.date) == evolve(r, where="")
    assert got.sources == expected.sources
    assert got.leads == expected.leads
    assert got.searches == expected.searches
    assert got.reasonings == expected.reasonings
    assert [(c.person, c.label, c.decided) for c in got.conflicts] == [
        (c.person, c.label, c.decided) for c in expected.conflicts
    ]
    assert got.mentions == expected.mentions


def test_overview_has_no_research(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.PREHLED) as ctx:
        assert research(ctx) is None and questions(ctx) == ()


def test_record_of_a_living_person_keeps_only_the_picture(tmp_path: Path) -> None:
    photo = sampled(
        Record,
        "ci-000103",
        title="Fotka z 5. 3. 1984",
        transcript=Transcript(original="Jan 1984", czech="Jan 1984"),
    )
    got, problems = made(tmp_path, photo)
    view = next(r for r in got.records if r.id == photo.id)
    assert (view.date, view.summary, view.original, view.czech, view.title) == ("", "", "", "", "Fotografie")
    assert view.media == photo.media and problems == []
    mentions = [m for m in got.mentions if m.record == photo.id]
    assert [(m.date, m.place) for m in mentions] == [("", "")]
    assert all(m.person is None or not m.person.living for m in got.mentions)


def test_audience_never_leaves(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        assert "Teta" not in "".join(q.model_dump_json() for q in questions(ctx))


def test_private_lead_and_working_note_are_missing(tmp_path: Path) -> None:
    question = sampled(FamilyQuestion, "ot-0003", lead="st-0005")
    got, _ = made(tmp_path, question)
    text = got.model_dump_json()
    assert "Neveřejná stopa" not in text and "st-0005" not in text and "Ještě ověřit" not in text
    with site_context(_new(tmp_path), Edition.VSE, question) as ctx:
        assert next(q for q in questions(ctx) if q.id == question.id).lead is None


def _new(tmp_path: Path) -> Path:
    folder = tmp_path / "again"
    folder.mkdir()
    return folder


def test_no_project_path_in_the_output(tmp_path: Path) -> None:
    search = sampled(Search, "hl-0001", finding="Snímky jsou ve vyzkum/hledani-1/snimky/ i s README.")
    got, _ = made(tmp_path, search)
    assert "vyzkum/" not in got.model_dump_json() and "dokumenty/" not in got.model_dump_json()
    assert next(s for s in got.searches if s.id == search.id).finding.startswith("<p>Snímky jsou ve archiv výzkumu")


def test_question_knows_its_lead(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        assert {q.id: q.lead for q in questions(ctx)} == {"ot-0001": "st-0001", "ot-0003": None}
        found = research(ctx)
    assert found is not None
    assert {x.id: x.questions for x in found.leads if x.questions} == {"st-0001": ("ot-0001",)}


def test_answered_question_is_not_offered(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        assert "ot-0002" not in {q.id for q in questions(ctx)}


def test_details_of_living_in_a_search_stop_the_release(tmp_path: Path) -> None:
    search = sampled(Search, "hl-0002", finding="Eva Nováková se narodila 1983.")
    _, problems = made(tmp_path, search)
    assert [(p.rule, p.entity, p.field) for p in problems] == [("detail", "hl-0002", "finding")]


def test_title_and_date_of_a_record_are_read_together(tmp_path: Path) -> None:
    """Nobody linked the record with the person it names."""
    record = sampled(Record, "ci-000106", title="Rodný list – Eva Nováková", date=parse_cs("1983"))
    _, problems = made(tmp_path, record)
    assert ("detail", "ci-000106", "title") in {(p.rule, p.entity, p.field) for p in problems}


def test_only_open_paths_and_the_reasons_of_a_lead(tmp_path: Path) -> None:
    lead = sampled(Lead, "st-0001", justification="Sedí věk.")
    got, _ = made(tmp_path, lead)
    view = next(x for x in got.leads if x.id == lead.id)
    assert view.text == "<p>Dva Hájkové ve stejné vsi.</p><p>Sedí věk.</p>"


def test_decided_father_is_decided(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        link = next(x for x in ctx.own_parents(pid(12)))
    sure = sampled(ParentChild, link.id, certainty=Certainty.DOCUMENTED)
    got, _ = made(_new(tmp_path), sure)
    assert next(c for c in got.conflicts if c.label == "Otec").decided


def test_caption_with_details_stops_the_release(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        picture = sample_site(Edition.VSE).media[0]
        captioned(ctx, [picture, evolve(picture, caption="Eva Nováková, 1987")])
        assert [(p.rule, p.entity) for p in ctx.problems] == [("detail", picture.id)]


def test_date_in_the_caption_on_a_living_persons_card_stops(tmp_path: Path) -> None:
    """so-000001 is on the card of os-0001, so-000004 only on that of the dead."""
    with site_context(tmp_path, Edition.VSE) as ctx:
        media = {m.id: evolve(m, caption="Narozen 7. 6. 1983") for m in sample_site(Edition.VSE).media}
        captioned(ctx, [media[MediaId("so-000001")], media[MediaId("so-000004")]])
        assert [(p.rule, p.entity) for p in ctx.problems] == [("detail", "so-000001")]


def test_marks_in_a_caption_are_words(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        picture = sample_site(Edition.VSE).media[-1]
        text = "{os-0008|Mlynář} & {os-0001|Honzík} ({os-0001:roky}), {os-0004:roky}"
        [shown] = captioned(ctx, [evolve(picture, caption=text)])
        assert shown.caption == "Mlynář & Jan Novák, 1920–1995"
        assert ctx.problems == [] and "Mlynář &amp; Jan Novák, 1920–1995" in excused_html(ctx)


def test_our_words_on_an_old_record_are_searched(tmp_path: Path) -> None:
    """The transcript of 1888 cannot name anybody living; the summary and the translation written today can."""
    old = Transcript(original="Eva Nováková, 5. března", czech="Eva Nováková, 5. března")
    record = sampled(Record, "ci-000106", transcript=old, summary="Eva Nováková, nar. 1983, má kopii.")
    _, problems = made(tmp_path, record)
    assert [(p.rule, p.entity, p.field) for p in problems] == [
        ("detail", "ci-000106", "transcript.czech"), ("detail", "ci-000106", "summary"),
    ]  # fmt: skip


def test_later_words_in_an_old_record_are_searched(tmp_path: Path) -> None:
    added = Transcript(original="Eva, Kind. 1985 opis pro Evu Novákovou", czech="")
    _, problems = made(tmp_path, sampled(Record, "ci-000106", transcript=added))
    assert [(p.rule, p.field) for p in problems] == [("detail", "transcript.original")]


ABOUT_EVA = pid(20)
TOLD = "Narodila se 7. 6. 1983?"


@pytest.mark.parametrize(
    ("changed", "field"),
    [
        (sampled(FamilyQuestion, "ot-0003", text=TOLD, persons=(ABOUT_EVA,)), "text"),
        (sampled(Lead, "st-0002", title=TOLD, about=(ABOUT_EVA,)), "title"),
        (sampled(Lead, "st-0002", justification=TOLD, about=(ABOUT_EVA,)), "justification"),
        (sampled(Search, "hl-0002", next_step=TOLD, persons=(ABOUT_EVA,)), "next_step"),
        (sampled(Reasoning, "uv-0001", text=TOLD, about=(ABOUT_EVA,)), "text"),
    ],
)
def test_details_beside_the_name_of_a_living_person_stop(tmp_path: Path, changed: Entity, field: str) -> None:
    """The text does not name her, the page does right under it."""
    with site_context(tmp_path, Edition.VSE, changed) as ctx:
        questions(ctx)
        research(ctx)
        assert [(p.rule, p.field) for p in ctx.problems] == [("detail", field)]
        assert "os-0020" in ctx.problems[0].message


def test_record_somebody_ties_with_a_living_person_is_private(tmp_path: Path) -> None:
    """Only a proposal, but it may be true."""
    proposed = sampled(Identification, "zt-0109", person=ABOUT_EVA)
    got, _ = made(tmp_path, proposed)
    view = next(r for r in got.records if r.id == "ci-000106")
    assert view.date == ""


def test_sources_that_agree_are_no_conflict(tmp_path: Path) -> None:
    where = EventValue(place=PlaceRef(place=PlaceId("mi-0001")))
    got, _ = made(tmp_path, sampled(EventFact, "tv-000402", value=where))
    assert pid(8) not in {c.person.id for c in got.conflicts}
    assert all(len(c.values) > 1 for c in got.conflicts)


def test_record_without_a_title_is_named_by_its_main_person(tmp_path: Path) -> None:
    got, problems = made(tmp_path, sampled(Record, "ci-000008", title=None))
    assert next(r.title for r in got.records if r.id == "ci-000008") == "Narození – František Novák"
    assert problems == []


def test_living_person_does_not_name_a_record(tmp_path: Path) -> None:
    got, _ = made(tmp_path, sampled(Record, "ci-000103", title=None))
    assert next(r.title for r in got.records if r.id == "ci-000103") == "Fotografie"


def test_mention_says_the_surname_of_the_register(tmp_path: Path) -> None:
    got, _ = made(tmp_path)
    assert {m.surname_name for m in got.mentions if m.surname == "pj-0005"} == {"Hájek"}
