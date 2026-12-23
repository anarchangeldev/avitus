"""What a repeated import refuses, and what it must not say about the living. Invented trees."""

import re
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.exchange import importer
from rodokmen.exchange.importer import ImportResult
from rodokmen.exchange.stored_tree import StoredTree
from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.gedcom.tree import GedTree
from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile, Surname
from rodokmen.model.enums import DetailKind, ParentKind, PersonaRole, RecordState, SourceKind
from rodokmen.model.ids import Agent, EntityId, PersonaId, SourceId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.lists import IdRedirect
from rodokmen.model.sources import Persona, Record, Source
from rodokmen.project import Project
from rodokmen.stem import surname_stem
from rodokmen.storage.store import Store
from rodokmen.write.apply import FindingResult
from rodokmen.write.edit import Update, apply_update
from tests.exchange.tree_import import (
    FIRST,
    NOW,
    all_personas,
    all_records,
    fixture_text,
    import_parsed,
    import_text,
    snapshot,
)
from tests.factories import identification, person, source, surname
from tests.project import make_project, open_store

PRINCIPAL, HUSBAND, WIFE = PersonaRole.PRINCIPAL, PersonaRole.HUSBAND, PersonaRole.WIFE
TREE = fixture_text()
NO_UIDS = re.sub(r"^1 _UID .*\n", "", TREE, flags=re.M)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return make_project(tmp_path / "p", person("os-0001"), person("os-0002"))


def again(project: Project, text: str, day: int = 1, **options: object) -> ImportResult:
    return import_text(project, text, source=FIRST, now=NOW + timedelta(days=day), **options)


def refused(project: Project, text: str, **options: object) -> RodokmenError:
    """The import raises and not a byte of the data changes, the sources included."""

    def everything() -> dict[Path, bytes]:
        return {f: f.read_bytes() for f in (project.root / "data").rglob("*") if f.is_file()}

    before = everything()
    with pytest.raises(RodokmenError) as e:
        import_text(project, text, **options)
    assert everything() == before
    return e.value


def ged(*records: str) -> str:
    body = "\n".join(line.strip() for record in records for line in record.split("|"))
    return f"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n{body}\n0 TRLR\n"


def indi(number: int, name: str, *lines: str, born: int | None = 1850, dead: bool = True) -> str:
    birth = f"|1 BIRT|2 DATE {born}" if born else ""
    return "|".join((f"0 @I{number}@ INDI|1 NAME {name}{birth}" + ("|1 DEAT Y" if dead else ""), *lines))


def edit(project: Project, id: EntityId, **fields: object) -> None:
    with open_store(project) as store, store.transaction() as tx:
        apply_update(tx, Update.model_validate({"id": id, "set": fields}), Agent("user"), NOW + timedelta(hours=1))


def state(project: Project) -> tuple[Mapping[str, Record], Mapping[tuple[str, PersonaRole], Persona]]:
    with open_store(project) as store:
        return all_records(store), all_personas(store)


def identify(project: Project, *pairs: tuple[PersonaId, str]) -> None:
    with open_store(project) as store, store.transaction() as tx:
        for n, (persona, who) in enumerate(pairs, 1):
            tx.put(identification(f"zt-{n:04d}", persona, who))


# ---------------------------------------------------------------- C1: another tree


FOREIGN = ged(*(indi(n, f"Cizí /Člověk{'abcdefgh'[n % 8]}/", f"1 _UID X{n}", born=1600 + n) for n in range(1, 16)))


def test_foreign_tree_is_refused(project: Project) -> None:
    import_text(project, TREE)
    err = refused(project, FOREIGN, source=FIRST)
    assert err.code == "tree_mismatch" and "jiné jméno" in err.message
    assert err.hint and "--force" in err.hint and "bez --source" in err.hint


def test_foreign_tree_with_force(project: Project) -> None:
    import_text(project, TREE)
    assert again(project, FOREIGN, force=True).counts.records_updated > 0


def test_same_tree_by_numbers_passes(project: Project) -> None:
    """Without UIDs, without diacritics and with one birth year corrected."""
    import_text(project, NO_UIDS)
    text = NO_UIDS.replace("Josef /Novák/", "JOSEF /Novak/").replace("12 MAR 1870", "1871")
    assert again(project, text).counts.records_new == 0


def strangers(count: int, same: int, *, born: bool = True) -> tuple[str, str]:
    """A tree and another one with the same numbers, where `count` people are others and `same` are not."""
    total = count + same
    first = [indi(n, f"Jan /Novák{'abcdefgh'[n]}/", born=1800 + n) for n in range(1, total + 1)]
    others = [indi(n, f"Karel /Jiný{'abcdefgh'[n]}/", born=1700 + n if born else None) for n in range(1, count + 1)]
    return ged(*first), ged(*others, *first[count:])


@pytest.mark.parametrize(
    ("count", "same", "born", "passes"),
    [(3, 2, True, False), (2, 0, True, True), (3, 3, True, True), (5, 0, False, False)],
    ids=["most", "only two", "half", "births unknown"],
)
def test_when_a_tree_is_another_one(project: Project, count: int, same: int, born: bool, passes: bool) -> None:
    first, other = strangers(count, same, born=born)
    import_text(project, first)
    if passes:
        assert again(project, other).counts.records_new == 0
    else:
        err = refused(project, other, source=FIRST)
        assert err.code == "tree_mismatch" and f"{count} z {count + same}" in err.message


def names_only(tmp_path: Path, *names: str, uids: bool = False) -> Project:
    """People @I1@, @I2@… as the conversion stores them: nothing but a name, and no import run."""
    conversion = {"by": "conversion"}
    entities: list[Record | Persona | Surname] = []
    surnames = {name.split("/")[1]: f"pj-{n:04d}" for n, name in enumerate(names, 1)}
    for text, id in surnames.items():
        entities.append(surname(id, text, (surname_stem(text),)))
    for n, name in enumerate(names, 1):
        given, family, suffix = (part.strip() for part in name.split("/"))
        locator = {"external_ref": f"@I{n}@"} | ({"external_uid": f"OLD{n}"} if uids else {})
        record = {"id": f"ci-{n:06d}", "source": FIRST, "kind": "family_tree_person", "locator": locator}
        entities.append(Record.model_validate(record | {"attribution": conversion}))
        whole = f"{given} {family} {suffix}".strip()
        written = {
            "original": whole,
            "given": given,
            "surname": family,
            "surname_id": surnames[family],
        }
        persona = {"id": f"vy-{n:06d}", "record": f"ci-{n:06d}", "role": "principal", "names": [written]}
        entities.append(Persona.model_validate(persona | {"attribution": {"by": "import:zd-0001"}}))
    tree = evolve(source(FIRST), kind=SourceKind.FAMILY_TREE)
    return make_project(tmp_path / "names", tree, person("os-0001"), person("os-0002"), *entities)


def tree_of(*names: str, uid: str = "") -> str:
    return ged(*(indi(n, name, *([f"1 _UID {uid}{n}"] if uid else [])) for n, name in enumerate(names, 1)))


OLD_NAMES = tuple(f"Jan /Novák{c}/" for c in "abcdefghij")
OTHERS = tuple(f"{given} /Cizí{c}/" for given, c in zip(("Jan", "Karel") * 5, "klmnopqrst", strict=True))


@pytest.mark.parametrize(
    ("others", "of", "uids", "uid", "passes"),
    [
        (10, 10, False, "", False),
        (8, 10, False, "", False),
        (3, 4, False, "", True),
        (2, 2, False, "", True),
        (6, 10, True, "NEW", False),
        (5, 10, True, "NEW", True),
        (6, 10, False, "NEW", True),
        (6, 10, True, "", True),
    ],
)
def test_other_people_in_a_tree_of_names_only(
    tmp_path: Path, others: int, of: int, uids: bool, uid: str, passes: bool
) -> None:
    """Whole names decide; more than three quarters, or more than half when no UID of ours is there again."""
    project = names_only(tmp_path, *OLD_NAMES[:of], uids=uids)
    text = tree_of(*OTHERS[:others], *OLD_NAMES[others:of], uid=uid)
    if passes:
        assert again(project, text).counts.records_new == 0
    else:
        err = refused(project, text, source=FIRST)
        assert err.code == "tree_mismatch" and f"{others} z {of}" in err.message


def test_titles_change_no_whole_name(tmp_path: Path) -> None:
    project = names_only(tmp_path, *OLD_NAMES[:4])
    identify(project, (state(project)[1]["@I1@", PRINCIPAL].id, "os-0001"))
    titled = [name.replace("Jan", title) for name, title in zip(OLD_NAMES, ("Ing. Jan", "MUDr. Jan"), strict=False)]
    text = tree_of(*titled, "Jan /Novákc, Ph.D./", "Mgr. Jan /Novákd/")
    r = again(project, text)
    assert r.warnings == () and state(project)[1]["@I1@", PRINCIPAL].names[0].original == "Ing. Jan Nováka"


def test_same_given_name_moves_no_identification(tmp_path: Path) -> None:
    """Two undated people of one given name swapped their numbers; one of them is ours."""
    names = ("Jan /Novák/", "Jan /Dvořák/", "Eva /Malá/", "Marie /Bílá/")
    project = names_only(tmp_path, *names)
    ours = state(project)[1]["@I1@", PRINCIPAL]
    identify(project, (ours.id, "os-0001"))
    r = again(project, tree_of(names[1], names[0], *names[2:]))
    records, personas = state(project)
    assert personas["@I1@", PRINCIPAL] == ours
    assert any(str(records["@I1@"].id) in w for w in r.warnings)


def test_father_and_son_are_two_people(tmp_path: Path) -> None:
    project = names_only(tmp_path, "Jan /Novák/ st.", "Jan /Novák/ ml.")
    ours = state(project)[1]["@I1@", PRINCIPAL]
    identify(project, (ours.id, "os-0001"))
    again(project, tree_of("Jan /Novák/ ml.", "Jan /Novák/ st."))
    assert state(project)[1]["@I1@", PRINCIPAL] == ours


def test_new_surname_of_an_identified_person_found_by_uid(tmp_path: Path) -> None:
    project = names_only(tmp_path, "Eva /Malá/", "Jan /Novák/", uids=True)
    identify(project, (state(project)[1]["@I1@", PRINCIPAL].id, "os-0001"))
    r = again(project, tree_of("Eva /Velká/", "Jan /Novák/", uid="OLD"))
    assert state(project)[1]["@I1@", PRINCIPAL].names[0].original == "Eva Velká" and r.warnings == ()


def test_titles_and_new_surnames_are_no_other_people(project: Project) -> None:
    """The births are all corrected too, so only the given names say that these are the same people."""
    names = ("Jan", "Marie Anna", "Josef", "Karel")
    import_text(project, ged(*(indi(n, f"{name} /Novák/", born=1800) for n, name in enumerate(names, 1))))
    changed = ("Ing. Jan", "Anna", "JOSEF", "Mgr. Karel")
    again(project, ged(*(indi(n, f"{name} /Dvořák/", born=1810) for n, name in enumerate(changed, 1))))
    assert state(project)[1]["@I1@", PRINCIPAL].names[0].surname == "Dvořák"


def test_shared_title_makes_nobody_the_same(project: Project) -> None:
    import_text(project, ged(*(indi(n, f"Ing. Jan /Novák{c}/", born=1800) for n, c in enumerate("abc", 1))))
    text = ged(*(indi(n, f"Ing. Petr /Jiný{c}/", born=1700) for n, c in enumerate("abc", 1)))
    assert refused(project, text, source=FIRST).code == "tree_mismatch"


# ---------------------------------------------------------------- C2: an incomplete file


@pytest.mark.parametrize("known", [False, True])
def test_file_without_the_end_is_refused(project: Project, known: bool) -> None:
    if known:
        import_text(project, TREE)
    cut = TREE.replace("0 TRLR\n", "")
    err = refused(project, cut, **({"source": FIRST} if known else {}))
    assert err.code == "file_incomplete" and err.hint and "--force" in err.hint
    assert import_text(project, cut, force=True).counts.records_new == 21


def test_most_people_gone_is_refused(project: Project) -> None:
    import_text(project, TREE)
    few = TREE[: TREE.index("0 @I6@ INDI")] + "0 TRLR\n"
    err = refused(project, few, source=FIRST)
    assert err.code == "tree_shrunk" and "10 z 15" in err.message and err.hint and "--force" in err.hint
    assert again(project, few, force=True).counts.records_removed == 10 + 6
    assert again(project, few, day=2).counts.records_removed == 0  # those gone before do not count


def test_most_families_gone_is_refused(project: Project) -> None:
    import_text(project, TREE)
    text = TREE
    for n in (1, 2, 3):
        text = without_family(text, f"@F{n}@")
    assert again(project, text).counts.records_removed == 3  # half of them
    again(project, TREE, day=2)
    text = without_family(text, "@F4@")
    err = refused(project, text, source=FIRST)
    assert err.code == "tree_shrunk" and "4 z 6 rodin" in err.message and err.hint and "--force" in err.hint
    assert again(project, text, day=3, force=True).counts.records_removed == 4


def test_backup_with_fewer_people_is_refused(project: Project) -> None:
    """The reader of `.ftb` gives a tree too, with nothing like `TRLR` in it."""
    tree = read_tree(parse(TREE.encode()))
    import_parsed(project, tree, format="ftb")
    few = GedTree(
        header=tree.header,
        individuals={x: i for x, i in tree.individuals.items() if x in ("@I1@", "@I2@")},
        families={},
        dropped={},
    )
    with pytest.raises(RodokmenError) as e:
        import_parsed(project, few, format="ftb", source=SourceId("zd-0001"))
    assert e.value.code == "tree_shrunk"
    with pytest.raises(RodokmenError) as e:
        import_parsed(project, evolve(tree, complete=False), format="ftb")
    assert e.value.code == "file_incomplete"
    assert len(snapshot(project)) > 0


# ---------------------------------------------------------------- I2: identifications


PEOPLE = [
    (1, "Adam /První/", 1801),
    (2, "Bedřich /Druhý/", 1802),
    (3, "Cyril /Třetí/", 1803),
    (4, "David /Čtvrtý/", 1804),
]


def people(*order: int, uid: str = "") -> str:
    """PEOPLE numbered 1, 2, … in the given order."""
    known = {n: (name, born) for n, name, born in PEOPLE}
    records = [indi(at, known[n][0], *([uid] if uid else []), born=known[n][1]) for at, n in enumerate(order, 1)]
    return ged(*records)


@pytest.mark.parametrize("uid", ["", "1 _UID STEJNE"], ids=["none", "duplicated"])
def test_identified_person_is_not_replaced_by_number(project: Project, uid: str) -> None:
    import_text(project, people(1, 2, 3, 4, uid=uid))
    records, personas = state(project)
    first, second = personas["@I1@", PRINCIPAL], personas["@I2@", PRINCIPAL]
    identify(project, (first.id, "os-0001"))
    r = again(project, people(2, 1, 3, 4, uid=uid))
    after_records, after = state(project)
    assert after["@I1@", PRINCIPAL] == first and after_records["@I1@"] == records["@I1@"]
    assert any(str(records["@I1@"].id) in w for w in r.warnings)
    assert after["@I2@", PRINCIPAL].id == second.id and after["@I2@", PRINCIPAL].names != second.names


@pytest.mark.parametrize("new", ["Adam /Jinak/", "Zcela /Jiný/"])
def test_identified_person_with_the_same_birth_is_updated(project: Project, new: str) -> None:
    import_text(project, people(1, 2, 3, 4))
    identify(project, (state(project)[1]["@I1@", PRINCIPAL].id, "os-0001"))
    r = again(project, people(1, 2, 3, 4).replace("Adam /První/", new))
    assert state(project)[1]["@I1@", PRINCIPAL].names[0].original == new.replace("/", "") and r.warnings == ()


def test_children_do_not_move_to_the_kept_person(project: Project) -> None:
    """@I1@ is somebody else now, so the child of the new @I1@ is no child of the old one."""
    import_text(project, people(1, 2, 3, 4))
    identify(project, (state(project)[1]["@I1@", PRINCIPAL].id, "os-0001"))
    text = people(2, 1, 3, 4).replace("0 TRLR", "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I3@\n0 TRLR")
    again(project, text)
    assert state(project)[1]["@I3@", PRINCIPAL].relations == ()


def family_of(child: str, *lines: str) -> str:
    return "|".join(("0 @F1@ FAM", "1 HUSB @I1@", f"1 CHIL {child}", *lines))


@pytest.mark.parametrize("edited", [False, True])
def test_kept_relation_of_the_living_has_no_pedigree(project: Project, edited: bool) -> None:
    """@I1@ is somebody else now and identified, so the link of the child to the old one stays, but only as a link.
    The name of the edited child is all that differs beside it, and it stays."""
    child = "|".join(("0 @I3@ INDI", "1 NAME Cyril /Třetí/", "1 BIRT", "2 DATE 1980"))
    link = "|1 FAMC @F1@|2 PEDI adopted"
    first = people(1, 2, 3, 4).replace(indi(3, "Cyril /Třetí/", born=1803).replace("|", "\n"), "@CHILD@")
    assert "@CHILD@" in first
    family = family_of("@I3@").replace("|", "\n")
    first = first.replace("0 TRLR", f"{family}\n0 TRLR")
    dead = f"{child}|1 DEAT Y{link}".replace("|", "\n")
    import_text(project, first.replace("@CHILD@", dead))
    personas = state(project)[1]
    cyril = personas["@I3@", PRINCIPAL]
    assert {r.pedigree for r in cyril.relations} == {ParentKind.ADOPTIVE}
    identify(project, (personas["@I1@", PRINCIPAL].id, "os-0001"))
    if edited:
        details = [d.model_dump(mode="json", exclude_defaults=True) for d in cyril.details if d.kind == "birth_date"]
        edit(project, cyril.id, names=[{"original": "Cyrilek"}], details=details)
    second = first.replace("@CHILD@", f"{child}{link}".replace("|", "\n"))
    second = second.replace("Adam /První/", "Zcela /Jiný/").replace("2 DATE 1801", "2 DATE 1701")
    again(project, second)
    after = state(project)[1]["@I3@", PRINCIPAL]
    assert {(r.to, r.pedigree) for r in after.relations} == {(personas["@I1@", PRINCIPAL].id, ParentKind.UNKNOWN)}
    assert after.names[0].original == ("Cyrilek" if edited else "Cyril Třetí")


def test_edited_husband_replaced_in_the_tree_keeps_the_own_number(project: Project) -> None:
    """He is identified with nobody, so only the edit keeps him there."""
    import_text(project, families((1, 2), (3, 4)))
    husband = state(project)[1]["@F1@", HUSBAND]
    edit(project, husband.id, note="Ručně")
    for day in (1, 2):
        again(project, families((3, 2), (3, 4)), day=day)
        after = state(project)[1]["@F1@", HUSBAND]
        assert after.names == husband.names and after.note == "Ručně"
        assert after.locator is not None and after.locator.external_ref == "@I1@"


def families(first: tuple[int, int], second: tuple[int, int]) -> str:
    text = people(1, 2, 3, 4)
    records = "".join(
        f"0 @F{n}@ FAM\n1 HUSB @I{h}@\n1 WIFE @I{w}@\n1 MARR\n2 DATE {1830 + h * w}\n"
        for n, (h, w) in enumerate((first, second), 1)
    )
    return text.replace("0 TRLR", records + "0 TRLR")


def test_families_without_uid_are_found_by_their_partners(project: Project) -> None:
    import_text(project, families((1, 2), (1, 4)))
    records, personas = state(project)
    identify(project, (personas["@F1@", WIFE].id, "os-0001"))
    r = again(project, families((1, 4), (1, 2)))
    after, after_personas = state(project)
    assert (after["@F1@"].id, after["@F2@"].id) == (records["@F2@"].id, records["@F1@"].id)
    assert after_personas["@F2@", WIFE] == personas["@F1@", WIFE] and r.counts.records_new == 0
    assert r.counts.personas_new == 0


def test_family_number_with_other_partners_is_another_family(project: Project) -> None:
    import_text(project, families((1, 2), (1, 4)))
    old = state(project)[0]["@F1@"].id
    r = again(project, families((3, 4), (1, 4)))
    assert (r.counts.records_new, r.counts.records_removed) == (1, 1)
    assert state(project)[0]["@F1@"].id != old


def test_record_added_by_hand_is_not_of_the_tree(project: Project) -> None:
    """It has neither a number nor a UID, so no import may say that the tree lost it."""
    import_text(project, TREE)
    with open_store(project) as store, store.transaction() as tx:
        own = Record.model_validate(
            {"id": "ci-009999", "source": FIRST, "kind": "family_tree_person", "attribution": {"by": "user"}}
        )
        tx.put(own)
    again(project, TREE)
    with open_store(project) as store:
        assert store.get_as(Record, own.id) == own


def test_person_without_uid_who_lost_the_number_comes_back(project: Project) -> None:
    """@I1@ has no UID; its number goes to @I2@, who has one."""
    first = ged(
        indi(1, "Adam /První/"), *(indi(n, f"Jan{n} /Novák/", f"1 _UID U{n}", born=1800 + n) for n in (2, 3, 4))
    )
    import_text(project, first)
    adam = state(project)[0]["@I1@"].id
    taken = ged(*(indi({2: 1}.get(n, n), f"Jan{n} /Novák/", f"1 _UID U{n}", born=1800 + n) for n in (2, 3, 4)))
    again(project, taken)
    with open_store(project) as store:
        lost = store.get_as(Record, adam)
    assert lost.state is RecordState.REMOVED_IN_SOURCE and lost.locator.external_ref is None
    assert lost.locator.text and "@I1@" in lost.locator.text
    r = again(project, first, day=2)
    back = state(project)[0]["@I1@"]
    assert (r.counts.records_new, back.id, back.state) == (0, adam, RecordState.CURRENT)
    assert back.locator.text is None


# ---------------------------------------------------------------- I1: the living


def without_death(text: str, xref: str) -> str:
    return re.sub(rf"(^0 {xref} INDI\n(?:[1-9].*\n)*?)1 DEAT.*\n(?:[2-9].*\n)*", r"\1", text, flags=re.M)


def without_family(text: str, xref: str) -> str:
    text = re.sub(rf"^0 {xref} FAM\n(?:[1-9].*\n)*", "", text, flags=re.M)
    return re.sub(rf"^1 FAM[CS] {xref}\n(?:[2-9].*\n)*", "", text, flags=re.M)


@pytest.mark.parametrize("living", ["@I10@", "@I11@"], ids=["partner", "child"])
@pytest.mark.parametrize("how", ["vanished", "restricted"])
def test_lost_family_of_the_living_is_reduced(project: Project, living: str, how: str) -> None:
    """@I10@ is the wife and @I11@ the child of @F4@."""
    text = TREE.replace("1 NAME Božena /Malá/", "1 NAME Božena /Malá/\n1 BIRT\n2 DATE 1930")
    import_text(project, text)
    records, personas = state(project)
    assert personas["@F4@", HUSBAND].details
    edit(project, records["@F4@"].id, summary="Napsáno ručně")
    text = without_death(text, living)
    text = (
        without_family(text, "@F4@") if how == "vanished" else text.replace("0 @F4@ FAM", "0 @F4@ FAM\n1 RESN privacy")
    )
    r = again(project, text)
    records, personas = state(project)
    husband = personas["@F4@", HUSBAND]
    assert records["@F4@"].state is RecordState.REMOVED_IN_SOURCE and records["@F4@"].summary == "Napsáno ručně"
    assert (husband.details, husband.note) == ((), None)
    assert any(str(records["@F4@"].id) in w for w in r.warnings)


def test_lost_family_of_the_dead_keeps_its_marriage(project: Project) -> None:
    import_text(project, TREE)
    before = state(project)[1]["@F1@", HUSBAND]
    again(project, without_family(TREE, "@F1@"))
    assert state(project)[1]["@F1@", HUSBAND] == before


def test_edited_partner_who_left_and_lives(project: Project) -> None:
    import_text(project, TREE)
    husband = state(project)[1]["@F4@", HUSBAND]
    edit(project, husband.id, note="Doplněno ručně")
    text = without_death(TREE, "@I5@").replace("2 DATE 1 JAN 1898", "2 DATE 1 JAN 1950")
    head, rest = text.split("0 @F4@ FAM")
    text = head.replace("1 FAMS @F4@\n", "", 1) + "0 @F4@ FAM" + rest.replace("1 HUSB @I5@\n", "", 1)
    again(project, text)
    left = state(project)[1]["@F4@", HUSBAND]
    assert (left.details, left.note, left.names) == ((), None, husband.names)


@pytest.fixture
def photo(project: Project) -> str:
    """The tree with a photo of Hana (@I11@), dead in this file."""
    folder = project.root / "dokumenty"
    folder.mkdir()
    (folder / "hana.jpg").write_bytes(b"hana")
    (folder / "jina.jpg").write_bytes(b"jina")
    name = "1 NAME Hana /Nováková/"
    text = TREE.replace(name, f"{name}\n1 OBJE\n2 FILE hana.jpg\n2 TITL Hana s dcerou")
    import_text(project, text, media_dir="dokumenty")
    return text


def media_of(project: Project) -> dict[str, MediaFile]:
    with open_store(project) as store:
        return {m.path: m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile)}


def test_title_of_a_detached_photo_is_cleared(project: Project, photo: str) -> None:
    assert media_of(project)["dokumenty/hana.jpg"].found == "Hana s dcerou"
    again(project, without_death(photo, "@I11@"), media_dir="dokumenty")
    assert media_of(project)["dokumenty/hana.jpg"].found is None
    assert state(project)[0]["@I11@"].media == ()


def test_photo_from_elsewhere_stays_and_is_counted(project: Project, photo: str) -> None:
    record = state(project)[0]["@I11@"]
    import_text(project, photo.replace("hana.jpg", "jina.jpg"), media_dir="dokumenty")  # another tree
    other = media_of(project)["dokumenty/jina.jpg"]
    edit(project, record.id, media=[str(record.media[0]), str(other.id)])
    r = again(project, without_death(photo, "@I11@"), media_dir="dokumenty")
    assert state(project)[0]["@I11@"].id  # numbers are the same in both sources
    with open_store(project) as store:
        assert store.get_as(Record, record.id).media == (other.id,)
    assert any("Fotky" in w and w.endswith(f": {other.id}") for w in r.warnings)


def test_hand_written_texts_of_the_living_stay_with_a_warning(project: Project) -> None:
    import_text(project, TREE)
    record = state(project)[0]["@I8@"]
    edit(project, record.id, note="Napsáno ručně")
    r = again(project, TREE)
    assert state(project)[0]["@I8@"].note == "Napsáno ručně"
    assert any(str(record.id) in w for w in r.warnings)


def test_edited_pedigree_of_the_living_gives_way(project: Project) -> None:
    text = TREE.replace("2 PEDI adopted", "2 PEDI foster")
    import_text(project, text)
    jiri = state(project)[1]["@I9@", PRINCIPAL]
    edit(project, jiri.id, details=[], note=None)
    again(project, without_death(text, "@I9@").replace("2 DATE 1928", "2 DATE 1948"))
    after = state(project)[1]["@I9@", PRINCIPAL]
    assert {r.pedigree for r in after.relations} == {ParentKind.UNKNOWN}


def test_reduced_persona_keeps_names_corrected_by_hand(project: Project) -> None:
    """Also in the imports after the one that reduced it."""
    import_text(project, TREE)
    hana = state(project)[1]["@I11@", PRINCIPAL]
    name = hana.names[0]
    names = [{"original": "Johana Nováková", "surname": "Nováková", "surname_id": str(name.surname_id)}]
    edit(project, hana.id, names=names, note="Ručně")
    text = without_death(TREE, "@I11@")
    for day in (1, 2, 3):
        again(project, text, day=day)
        after = state(project)[1]["@I11@", PRINCIPAL]
        assert after.names[0].original == "Johana Nováková" and after.note is None
        assert [d.kind for d in after.details] == [DetailKind.SEX, DetailKind.BIRTH_DATE]


# ---------------------------------------------------------------- I3: a change in the meantime


@pytest.mark.parametrize("what", ["persona", "source"])
def test_change_in_the_meantime_is_not_overwritten(
    project: Project, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    import_text(project, TREE)
    id = state(project)[1]["@I1@", PRINCIPAL].id if what == "persona" else FIRST
    apply = importer.apply_finding

    def late(store: Store, *args: object, **kwargs: object) -> FindingResult:
        edit(project, id, note="Mezitím")
        return apply(store, *args, **kwargs)  # pyright: ignore[reportArgumentType]

    with monkeypatch.context() as m, pytest.raises(RodokmenError) as e:
        m.setattr(importer, "apply_finding", late)
        again(project, TREE.replace("12 MAR 1870", "13 MAR 1870"))
    assert e.value.code == "changed_meanwhile" and "spusť import znovu" in f"{e.value.message} {e.value.hint}"
    with open_store(project) as store:
        assert len(store.get_as(Source, FIRST).imports) == 1
        assert getattr(store.get(id), "note", None) == "Mezitím"


def test_identification_in_the_meantime_stops_the_import(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    import_text(project, TREE)
    persona = state(project)[1]["@I1@", PRINCIPAL].id
    before = snapshot(project)
    apply = importer.apply_finding

    def late(store: Store, *args: object, **kwargs: object) -> FindingResult:
        identify(project, (persona, "os-0001"))
        return apply(store, *args, **kwargs)  # pyright: ignore[reportArgumentType]

    with monkeypatch.context() as m, pytest.raises(RodokmenError) as e:
        m.setattr(importer, "apply_finding", late)
        again(project, TREE.replace("12 MAR 1870", "13 MAR 1870"))
    assert e.value.code == "changed_meanwhile"
    after = snapshot(project)
    assert {f for f in after if after[f] != before.get(f)} == {f for f in after if "zt-0001" in f}


# ---------------------------------------------------------------- minor


def test_photo_title_is_no_key_of_ours(project: Project) -> None:
    (project.root / "dokumenty").mkdir()
    (project.root / "dokumenty" / "a.jpg").write_bytes(b"a")
    text = ged(indi(1, "Jan /Novák/", "1 OBJE|2 FILE a.jpg|2 TITL @so_1"))
    import_text(project, text, media_dir="dokumenty")
    assert media_of(project)["dokumenty/a.jpg"].found == "so_1"


def test_unexpected_error_names_the_source_and_keeps_the_note(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    apply = importer.apply_finding

    def noted(store: Store, *args: object, **kwargs: object) -> FindingResult:
        return evolve(apply(store, *args, **kwargs), note="Index se nezapsal.")  # pyright: ignore[reportArgumentType]

    def broken(*_: object) -> None:
        raise ZeroDivisionError("nula")

    monkeypatch.setattr(importer, "apply_finding", noted)
    monkeypatch.setattr(importer, "tree_finding", broken)
    with pytest.raises(RodokmenError) as e:
        import_text(project, TREE)
    assert "ZeroDivisionError" in e.value.message and "Index se nezapsal." in e.value.message
    assert "--source zd-0001" in (e.value.hint or "")


# ---------------------------------------------------------------- restricted people


def restrict(text: str, xref: str) -> str:
    return text.replace(f"0 {xref} INDI\n", f"0 {xref} INDI\n1 RESN privacy\n")


@pytest.mark.parametrize("known", [False, True])
def test_no_year_of_a_restricted_person(project: Project, known: bool) -> None:
    """Dead and born long ago, so only the restriction says that nobody may be told more."""
    if known:
        import_text(project, TREE)
    import_text(project, restrict(TREE, "@I1@"), **({"source": FIRST, "now": NOW + timedelta(days=1)} if known else {}))
    persona = state(project)[1]["@I1@", PRINCIPAL]
    assert [d.kind for d in persona.details] == [DetailKind.SEX] and persona.note is None


def test_edited_restricted_person_loses_the_year(project: Project) -> None:
    """A year alone, which somebody living by our rule may keep."""
    import_text(project, TREE)
    hana = state(project)[1]["@I11@", PRINCIPAL]
    text = without_death(TREE, "@I11@")
    edit(project, hana.id, names=[{"original": "Johana Nováková"}], note="Ručně")
    again(project, text)
    assert DetailKind.BIRTH_DATE in {d.kind for d in state(project)[1]["@I11@", PRINCIPAL].details}
    for day in (2, 3):
        again(project, restrict(text, "@I11@"), day=day)
        after = state(project)[1]["@I11@", PRINCIPAL]
        assert [d.kind for d in after.details] == [DetailKind.SEX] and after.names[0].original == "Johana Nováková"


# ---------------------------------------------------------------- personas an import remembers as edited


@pytest.mark.parametrize("merged", [False, True])
def test_edited_persona_can_be_deleted_and_merged(project: Project, merged: bool) -> None:
    import_text(project, TREE)
    husband = state(project)[1]["@F1@", HUSBAND]
    edit(project, husband.id, locator=None, note="Ručně")
    again(project, TREE)
    with open_store(project) as store:
        assert store.get_as(Source, FIRST).imports[-1].edited == (husband.id,)
        other = all_personas(store)["@F2@", HUSBAND].id
        with store.transaction() as tx:
            tx.delete(husband.id)
            if merged:
                tx.add_redirect(IdRedirect(old=husband.id, new=(other,)))
        assert store.integrity() == ()
    again(project, TREE, day=2)
    new = state(project)[1]["@F1@", HUSBAND]
    assert new.id != husband.id and new.note != "Ručně"


# ---------------------------------------------------------------- speed


def test_no_query_scans_a_table_for_every_row_of_another(project: Project) -> None:
    import_text(project, TREE)
    asked: list[str] = []
    with open_store(project) as store:
        store.conn.set_trace_callback(asked.append)
        StoredTree(store, FIRST)
        store.conn.set_trace_callback(None)
        queries = [q for q in asked if q.lstrip().startswith("select") and "source" in q]
        assert len(queries) == 3
        for query in queries:
            plan = [str(row[3]) for row in store.conn.execute(f"explain query plan {query}")]
            assert not any(step.startswith("SCAN") or "AUTOMATIC" in step for step in plan[1:]), plan
