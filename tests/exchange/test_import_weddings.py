"""What an import takes from a wedding beside its date: ages, witnesses and pictures, on an invented family."""

from datetime import date
from pathlib import Path

from rodokmen.exchange.persona_life import persona_may_live
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import DetailKind, PersonaRole
from rodokmen.model.kinds import EntityKind
from rodokmen.model.sources import Persona, Record
from rodokmen.model.values import AgeDetail
from rodokmen.project import Project
from rodokmen.rules.privacy import LivingLimits
from tests.exchange.tree_import import all_personas, all_records, import_text, snapshot
from tests.project import make_project, open_store

HUSBAND, WIFE = PersonaRole.HUSBAND, PersonaRole.WIFE
WEDDING = ("1 MARR", "2 DATE 1880", "2 HUSB", "3 AGE 24y", "2 WIFE", "3 AGE 20y")
WITNESSES = ("2 ASSO @I3@", "3 RELA witness", "2 ASSO @I4@", "3 RELA witness", "3 NOTE bratr z Testova")


def _ged(*records: str) -> str:
    return "\n".join(("0 HEAD", "1 GEDC", "2 VERS 5.5.1", *records, "0 TRLR")) + "\n"


def _person(n: int, name: str, *lines: str) -> str:
    return "\n".join((f"0 @I{n}@ INDI", f"1 NAME {name}", *lines))


def _tree(*family: str, child: tuple[str, ...] = ("1 DEAT Y",)) -> str:
    return _ged(
        _person(1, "Jan /Veselý/", "1 DEAT Y"),
        _person(2, "Marie /Dubová/", "1 DEAT Y"),
        _person(3, "Karel /Lom/", "1 DEAT Y"),
        _person(4, "Petr /Skála/", "1 BIRT", "2 DATE 1990"),
        _person(5, "Eva /Veselá/", *child),
        "\n".join(("0 @F1@ FAM", "1 HUSB @I1@", "1 WIFE @I2@", "1 CHIL @I5@", *family)),
    )


def _family(project: Project) -> tuple[Record, Persona, Persona, list[MediaFile]]:
    with open_store(project) as store:
        personas = all_personas(store)
        media = [m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile)]
        return all_records(store)["@F1@"], personas["@F1@", HUSBAND], personas["@F1@", WIFE], media


def _ages(persona: Persona) -> list[int | None]:
    return [d.value.years for d in persona.details if isinstance(d, AgeDetail)]


def test_each_partner_has_their_own_age(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    import_text(project, _tree(*WEDDING))
    _, husband, wife, _ = _family(project)
    assert (_ages(husband), _ages(wife)) == ([24], [20])
    assert [d.kind for d in wife.details] == [DetailKind.AGE] and husband.note is None
    limits = LivingLimits(born_from=1915, today=date(2026, 12, 20))
    assert persona_may_live(wife, limits)  # an age at a wedding is no sign of death


def test_ages_of_more_weddings_stay_with_them_in_the_note(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    import_text(project, _tree(*WEDDING, "1 MARR", "2 DATE 1881", "2 WIFE", "3 AGE 21y"))
    _, husband, wife, _ = _family(project)
    assert _ages(husband) == _ages(wife) == []
    assert husband.note is not None
    first, second = husband.note.splitlines()
    assert "1880" in first and "věk muže" in first and "1881" in second and "věk ženy" in second


def test_living_witness_stays_without_a_name(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    r = import_text(project, _tree(*WEDDING, *WITNESSES))
    _, husband, _, _ = _family(project)
    assert husband.note == "Sňatek – svědek: Karel Lom\nSňatek – svědek: žijící osoba"
    assert not any("ASSO" in key for key in r.dropped)


def test_living_couple_keeps_nothing_of_the_wedding(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    _picture(project)
    text = _tree(*WEDDING, *WITNESSES, "1 OBJE", "2 FILE svatba.jpg").replace(
        "1 NAME Marie /Dubová/\n1 DEAT Y", "1 NAME Marie /Dubová/\n1 BIRT\n2 DATE 1990"
    )
    import_text(project, text, media_dir="dokumenty")
    record, husband, wife, media = _family(project)
    assert (record.media, husband.details, husband.note, wife.details, media) == ((), (), None, (), [])


def test_picture_of_a_family(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    _picture(project)
    text = _tree(*WEDDING, "2 OBJE", "3 FILE svatba.jpg")
    source = import_text(project, text, media_dir="dokumenty").source
    record, _, _, (picture,) = _family(project)
    assert record.media == (picture.id,) and not picture.publish
    before = snapshot(project)
    import_text(project, text, media_dir="dokumenty", source=source)
    assert snapshot(project) == before


def test_picture_that_may_show_a_living_child_is_left_out(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    _picture(project)
    picture = ("1 OBJE", "2 FILE svatba.jpg")
    source = import_text(project, _tree(*picture), media_dir="dokumenty").source
    assert _family(project)[0].media != ()
    living = _tree(*picture, child=("1 BIRT", "2 DATE 1990"))
    r = import_text(project, living, media_dir="dokumenty", source=source)
    assert _family(project)[0].media == ()
    assert any("odpojil" in w for w in r.warnings)


def _picture(project: Project) -> None:
    folder = project.root / "dokumenty"
    folder.mkdir(exist_ok=True)
    (folder / "svatba.jpg").write_bytes(b"svatba")
