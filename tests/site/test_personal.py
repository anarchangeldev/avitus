from pathlib import Path

from rodokmen.site.model import ANONYMOUS, Edition
from rodokmen.site.personal import AccountPerson, PersonalFile, account_persons, personal_files
from tests.site.family import PEOPLE, pid
from tests.site.project import site_context

RELEASE = "20261222T181800Z"
LIVING = {n: who for n, who in PEOPLE.items() if who.private}


def files(tmp_path: Path, edition: Edition) -> dict[str, PersonalFile]:
    with site_context(tmp_path, edition) as ctx:
        found = personal_files(ctx, RELEASE)
        assert ctx.problems == []
        return found


def test_overview_file_names_no_living_person(tmp_path: Path) -> None:
    dead = {who.name for who in PEOPLE.values() if not who.private}
    for file in files(tmp_path, Edition.PREHLED).values():
        text = file.model_dump_json()
        for n, who in LIVING.items():
            assert pid(n) not in text
            assert who.name in dead or who.name not in text
        assert '"ty"' not in text
        assert file.questions == ()
        assert {s.person.name for s in file.ancestors if s.person.living} <= {ANONYMOUS}


def test_default_file_speaks_about_the_root(tmp_path: Path) -> None:
    for edition in Edition:
        file = files(tmp_path, edition)["vychozi"]
        assert pid(1) not in file.relations and file.questions == ()
        assert file.relations[pid(3)] == "matka" and file.relations[pid(4)] == "dědeček"
        assert file.ancestors[0].number == 1 and len(file.ancestors) > 10
        assert (file.format, file.release) == (1, RELEASE)


def test_default_file_of_the_overview_does_not_lead_over_the_living(tmp_path: Path) -> None:
    """„Otec manželky“ would say that there is a wife."""
    assert files(tmp_path, Edition.VSE)["vychozi"].relations[pid(25)] == "otec manželky"
    file = files(tmp_path, Edition.PREHLED)
    assert pid(25) not in file["vychozi"].relations
    assert file[pid(1)].relations[pid(25)] == "otec tvé manželky"


def test_every_living_person_has_a_file_in_both_editions(tmp_path: Path) -> None:
    for edition in Edition:
        assert files(tmp_path, edition).keys() == {"vychozi", *map(pid, LIVING)}


def test_relations_speak_to_the_viewer(tmp_path: Path) -> None:
    file = files(tmp_path, Edition.VSE)[pid(24)]
    assert (file.relations[pid(1)], file.relations[pid(3)], file.relations[pid(24)]) == (
        "tvůj otec",
        "tvoje babička",
        "ty",
    )


def test_nearest_question_first(tmp_path: Path) -> None:
    """ot-0001 is about the great-grandfather of os-0001, ot-0003 about the grandfather."""
    made = files(tmp_path, Edition.VSE)
    assert made[pid(1)].questions == ("ot-0003", "ot-0001")
    assert made[pid(7)].questions == ("ot-0001", "ot-0003")  # the father of her husband


def test_accounts_are_for_all_the_living(tmp_path: Path) -> None:
    expected = None
    for edition in Edition:
        with site_context(tmp_path, edition) as ctx:
            found = account_persons(ctx)
        assert expected is None or found == expected  # the edition does not matter
        expected = found
        assert {p.id for p in found} == set(map(pid, LIVING))
        assert found[0] == AccountPerson(id=pid(1), name="Jan Novák", relation="hlavní osoba")
        assert next(p for p in found if p.id == pid(20)).relation == "sestra"
