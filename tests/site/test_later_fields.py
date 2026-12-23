"""The website with the fields added later (typy.md ch. 10): where the neighbouring data stand."""

from pathlib import Path

from rodokmen.model.sources import Record, Source
from rodokmen.model.values import PlaceRef, Transcript
from rodokmen.site.model import Edition
from rodokmen.site.research import research
from tests.site.project import sampled, site_context


def test_record_links_the_record_it_annotates(tmp_path: Path) -> None:
    margin = sampled(Record, "ci-000101", annotates="ci-000102")
    with site_context(tmp_path, Edition.VSE, margin) as ctx:
        found = research(ctx)
        assert found is not None
        assert next(r for r in found.records if r.id == margin.id).annotates == "ci-000102"


def test_note_in_the_margin_of_a_private_record_is_private(tmp_path: Path) -> None:
    # ci-000103 is the photo of somebody living; a note on a note on it names nobody, but is about them
    first = sampled(Record, "ci-000101", annotates="ci-000103", transcript=Transcript(original="Sňatek 2015"))
    second = sampled(Record, "ci-000102", annotates="ci-000101", transcript=Transcript(original="Rozvod 2019"))
    with site_context(tmp_path, Edition.VSE, first, second) as ctx:
        assert ctx.is_private_record(first.id) and ctx.is_private_record(second.id)
        found = research(ctx)
        assert found is not None
        text = found.model_dump_json()
    assert "Sňatek 2015" not in text and "Rozvod 2019" not in text


def test_fond_and_inventory_number_stand_by_the_shelfmark(tmp_path: Path) -> None:
    book = sampled(Source, "zd-0001", fond="Sbírka matrik", inventory_number="42", shelfmark="N1")
    with site_context(tmp_path, Edition.VSE, book) as ctx:
        found = research(ctx)
        assert found is not None
        archive = next(s for s in found.sources if s.id == book.id).archive
    assert archive.endswith("fond Sbírka matrik, inv. č. 42, N1")


def test_place_text_says_where_in_the_place(tmp_path: Path) -> None:
    with site_context(tmp_path, Edition.VSE) as ctx:
        ref = PlaceRef(original="Testov", sub_location="hrob č. 3")
        assert ctx.place_text(ref) == "Testov, hrob č. 3"
