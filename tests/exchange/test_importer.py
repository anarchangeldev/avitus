"""The first import of a family tree as a source, on invented trees."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import AwareDatetime

from rodokmen.errors import RodokmenError
from rodokmen.exchange.importer import ImportOptions, tree_finding
from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile, Surname
from rodokmen.model.enums import (
    DetailKind,
    MediaKind,
    ParentKind,
    PersonaRelKind,
    PersonaRole,
    RecordKind,
    RepositoryKind,
    Sex,
    SourceKind,
    SourceQuality,
)
from rodokmen.model.ids import Agent, PersonId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Repository, Source
from rodokmen.model.values import DateDetail, SexDetail, TextDetail
from rodokmen.project import Project
from rodokmen.storage.store import Store
from rodokmen.write.apply import FindingResult, apply_finding
from rodokmen.write.finding import Finding
from tests.exchange.tree_import import FIRST, NOW, all_personas, all_records, fixture_text, import_text, snapshot
from tests.factories import person, source, surname
from tests.project import make_project, open_store

PRINCIPAL, HUSBAND, WIFE = PersonaRole.PRINCIPAL, PersonaRole.HUSBAND, PersonaRole.WIFE


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return make_project(tmp_path / "p", person("os-0001"), surname("pj-0001", "Novák", ("novak",)))


def ged(*records: str) -> str:
    """A GEDCOM file of the records, lines separated by `|`."""
    body = "\n".join(line.strip() for record in records for line in record.split("|"))
    return f"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n{body}\n0 TRLR\n"


def test_import_creates_source_records_personas(project: Project) -> None:
    r = import_text(project, fixture_text())
    assert (r.source, r.living_reduced) == (FIRST, 2)  # and the one who died „za války“
    assert r.counts.records_new == 15 + 6 and r.counts.personas_new == 15 + 12
    assert (r.counts.records_updated, r.counts.records_unchanged, r.counts.records_removed) == (0, 0, 0)
    assert r.dropped["contact"] > 0 and r.dropped["media_missing"] == 2
    with open_store(project) as store:
        assert list(store.iter(EntityKind.IDENTIFICATION)) == [] and list(store.iter(EntityKind.FACT)) == []
        zd = store.get_as(Source, r.source)
        assert (zd.kind, zd.quality) == (SourceKind.FAMILY_TREE, SourceQuality.AUTHORED)
        assert (zd.title, zd.attribution.by) == ("Vymysleny strom", "claude")
        assert zd.recorded is not None and zd.recorded.start is not None and zd.recorded.start.year == 2026
        (run,) = zd.imports
        assert (run.at, run.file, run.counts) == (NOW, "dokumenty/strom.ged", r.counts)
        record = all_records(store)["@I1@"]
        assert (record.kind, record.attribution.by) == (RecordKind.FAMILY_TREE_PERSON, "import:zd-0001")
        assert record.locator.external_uid == "00000000-0000-4000-8000-000000000001"
        assert all_records(store)["@F1@"].kind is RecordKind.FAMILY_TREE_FAMILY


def test_family_record_has_both_partners_and_their_marriage(project: Project) -> None:
    import_text(project, fixture_text())
    with open_store(project) as store:
        personas = all_personas(store)
    husband, wife = personas["@F1@", HUSBAND], personas["@F1@", WIFE]
    assert husband.names == personas["@I1@", PRINCIPAL].names and wife.names == personas["@I2@", PRINCIPAL].names
    assert [(r.to, r.kind) for r in husband.relations] == [(wife.id, PersonaRelKind.SPOUSE_OF)]
    assert [d.kind for d in husband.details] == [DetailKind.MARRIAGE_DATE, DetailKind.EVENT_PLACE]
    assert husband.note and "Svědek neuveden." in husband.note
    assert (wife.details, wife.relations, wife.note) == ((), (), None)


def test_living_keeps_only_name_sex_birth_year(project: Project) -> None:
    import_text(project, fixture_text())
    with open_store(project) as store:
        living = all_personas(store)["@I8@", PRINCIPAL]
        record = store.get(living.record)
    assert [n.original for n in living.names] == ["Petr Novák"]
    sex, born = living.details
    assert isinstance(sex, SexDetail) and sex.value is Sex.M
    assert isinstance(born, DateDetail) and born.kind is DetailKind.BIRTH_DATE and born.value.start is not None
    assert (born.value.original, born.value.start.month) == ("1980", None)
    assert living.note is None and living.url is None
    assert "stěhovala" not in record.model_dump_json() + living.model_dump_json()


def test_child_of_carries_pedigree(project: Project) -> None:
    import_text(project, fixture_text())
    with open_store(project) as store:
        personas = all_personas(store)
    father, mother = personas["@I5@", PRINCIPAL].id, personas["@I3@", PRINCIPAL].id
    adopted = personas["@I9@", PRINCIPAL].relations
    assert {(r.to, r.kind, r.pedigree) for r in adopted} == {
        (father, PersonaRelKind.CHILD_OF, ParentKind.ADOPTIVE),
        (mother, PersonaRelKind.CHILD_OF, ParentKind.ADOPTIVE),
    }


def test_new_surnames_registered_by_import(project: Project) -> None:
    r = import_text(project, fixture_text())
    with open_store(project) as store:
        surnames = [s for s in store.iter(EntityKind.SURNAME) if isinstance(s, Surname)]
        names = all_personas(store)["@I1@", PRINCIPAL].names
    new = [s for s in surnames if s.attribution.by == "import:zd-0001"]
    assert len(new) == r.counts.surnames_new == len(surnames) - 1 > 0
    assert "novak" not in {stem for s in new for stem in s.stems}  # it was there before
    assert names[0].surname_id == "pj-0001"


def test_no_contact_reaches_the_data(project: Project) -> None:
    import_text(project, fixture_text())
    data = "".join(f.read_text(encoding="utf-8") for f in (project.root / "data").rglob("*.json"))
    assert "example.org" not in data.replace("https://example.org/strom", "") and "000 000" not in data


def test_source_of_the_family_is_kept_at_a_private_repository(project: Project) -> None:
    options = {"title": "Strom tety", "author": "Teta", "held_by": "os-0001"}
    first = import_text(project, fixture_text(), **options)
    second = import_text(project, ged("0 @I1@ INDI", "1 NAME Jan /Nový/"), **options)
    with open_store(project) as store:
        zd = store.get_as(Source, first.source)
        (repository,) = store.iter(EntityKind.REPOSITORY)
        assert isinstance(repository, Repository)
        assert (repository.kind, repository.person) == (RepositoryKind.PRIVATE, PersonId("os-0001"))
        assert (zd.title, zd.author, zd.repository) == ("Strom tety", "Teta", repository.id)
        assert store.get_as(Source, second.source).repository == repository.id


def test_foreign_text_is_never_our_key_or_mark(project: Project) -> None:
    text = ged(
        "0 @I1@ INDI|1 NAME @jan /@Dvořák/|1 DEAT Y|1 OCCU @vy_1|1 NOTE viz {@pj_1} a {os-0001}",
        "0 @I2@ INDI|1 NAME Eva {@x} /Malá/|1 DEAT Y|2 CAUS {@neznama}",
    )
    import_text(project, text)
    with open_store(project) as store:
        personas = all_personas(store)
    first, second = personas["@I1@", PRINCIPAL], personas["@I2@", PRINCIPAL]
    assert (first.names[0].given, first.names[0].surname) == ("jan", "Dvořák")
    assert [d.value for d in first.details if isinstance(d, TextDetail)] == ["vy_1"]
    assert first.note and first.note.startswith("viz (@pj_1) a (os-0001)")
    assert second.names[0].original == "Eva (@x} Malá"


# ---------------------------------------------------------------- media


@pytest.fixture
def photos(project: Project) -> Path:
    folder = project.root / "dokumenty" / "fotky"
    folder.mkdir(parents=True)
    (folder / "josef.jpg").write_bytes(b"josef")
    (folder / "vaclav.jpg").write_bytes(b"vaclav")
    return folder


def test_photos_of_the_dead_are_attached(project: Project, photos: Path) -> None:
    r = import_text(project, fixture_text(), media_dir="dokumenty")
    assert "media_missing" not in r.dropped
    with open_store(project) as store:
        records = all_records(store)
        media = {m.id: m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile)}
    (josef,) = records["@I1@"].media
    assert media[josef].path == "dokumenty/fotky/josef.jpg" and media[josef].kind is MediaKind.TREE_EXPORT
    assert (media[josef].found, media[josef].publish) == ("Josef v dílně", False)
    assert len(records["@I4@"].media) == 1 and len(media) == 2


@pytest.mark.parametrize(
    "file",
    ["C:\\Stromy\\fotky\\josef.jpg", "/jinde/josef.jpg", "../../josef.jpg", "https://example.org/a/josef.jpg?x=1"],
)
def test_photo_is_found_by_its_name(project: Project, photos: Path, file: str) -> None:
    person_with = "0 @I{0}@ INDI|1 NAME Jan /Novák/|1 DEAT Y|1 OBJE|2 FILE " + file
    r = import_text(
        project, ged(person_with.replace("{0}", "1"), person_with.replace("{0}", "2")), media_dir="dokumenty/fotky"
    )
    assert "media_missing" not in r.dropped
    with open_store(project) as store:
        records = all_records(store)
        assert len(list(store.iter(EntityKind.MEDIA))) == 1
    assert records["@I1@"].media == records["@I2@"].media != ()


def test_photo_already_in_the_database_is_reused(project: Project, photos: Path) -> None:
    import_text(project, fixture_text(), media_dir="dokumenty")
    before = snapshot(project)
    import_text(project, fixture_text(), media_dir="dokumenty")  # another source
    assert {p for p in snapshot(project) if p.startswith("media/")} == {p for p in before if p.startswith("media/")}


def test_living_person_has_no_photo(project: Project, photos: Path) -> None:
    text = ged("0 @I1@ INDI|1 NAME Jan /Novák/|1 BIRT|2 DATE 1980|1 OBJE|2 FILE josef.jpg")
    import_text(project, text, media_dir="dokumenty/fotky")
    with open_store(project) as store:
        assert all_records(store)["@I1@"].media == () and list(store.iter(EntityKind.MEDIA)) == []


# ---------------------------------------------------------------- errors


def test_tree_finding_writes_nothing(tmp_path: Path) -> None:
    project = make_project(tmp_path, source("zd-0001"))
    before = snapshot(project)
    opts = ImportOptions(file="dokumenty/strom.ged", format="gedcom-5.5.1", now=NOW)
    with open_store(project) as store:
        found = tree_finding(store, read_tree(parse(fixture_text().encode())), FIRST, opts)
    assert found.counts.records_new == 21 and found.finding.updates == ()
    assert snapshot(project) == before


@pytest.mark.parametrize(
    ("options", "code"),
    [
        ({"held_by": "os-0009"}, "not_found"),
        ({"source": "zd-0009"}, "not_found"),
        ({"source": "zd-0005"}, "wrong_source"),
        ({"source": "zd-0005", "title": "Jiný"}, "usage"),
    ],
)
def test_refused_before_anything_is_written(tmp_path: Path, options: dict[str, object], code: str) -> None:
    project = make_project(tmp_path, source("zd-0005"))
    with pytest.raises(RodokmenError) as e:
        import_text(project, fixture_text(), **options)
    assert e.value.code == code
    with open_store(project) as store:
        assert [s.id for s in store.iter(EntityKind.SOURCE) if isinstance(s, Source)] == ["zd-0005"]


def test_empty_tree_is_refused(project: Project) -> None:
    with pytest.raises(RodokmenError) as e:
        import_text(project, ged())
    assert e.value.code == "tree_empty"


def test_note_of_a_stored_finding_is_a_warning(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    """The data are written, so it is no error and nobody should import again."""

    def noted(store: Store, finding: Finding, by: Agent, now: AwareDatetime, **kwargs: Any) -> FindingResult:
        return evolve(apply_finding(store, finding, by, now, **kwargs), note="Nález je zapsaný.")

    monkeypatch.setattr("rodokmen.exchange.importer.apply_finding", noted)
    r = import_text(project, fixture_text())
    assert "Nález je zapsaný." in r.warnings and r.counts.records_new == 21


def test_failed_second_write_names_the_empty_source(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise RodokmenError("integrity", "Zápis by porušil integritu.", "oprav to")

    with monkeypatch.context() as m:
        m.setattr("rodokmen.exchange.importer.tree_finding", fail)
        with pytest.raises(RodokmenError) as e:
            import_text(project, fixture_text())
    assert e.value.code == "integrity" and "zd-0001" in e.value.message and "--source zd-0001" in (e.value.hint or "")
    r = import_text(project, fixture_text(), source="zd-0001", now=NOW + timedelta(days=1))
    assert r.source == SourceId("zd-0001") and r.counts.records_new == 21
