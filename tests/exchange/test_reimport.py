"""Importing a tree again into its source: the same IDs, only real changes, nothing deleted. Invented trees."""

import re
from datetime import timedelta
from pathlib import Path

import pytest

from rodokmen.exchange.importer import ImportResult
from rodokmen.gedcom.lines import parse
from rodokmen.gedcom.read_tree import read_tree
from rodokmen.gedcom.tree import GedIndividual
from rodokmen.model.base import evolve
from rodokmen.model.common import Surname
from rodokmen.model.conclusions import Identification
from rodokmen.model.enums import (
    DetailKind,
    PersonaRelKind,
    PersonaRole,
    RecordKind,
    RecordState,
    SourceKind,
)
from rodokmen.model.ids import Agent, EntityId, PersonaId, SourceId, SurnameId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.sources import Persona, Record, Source
from rodokmen.model.values import Attribution, PersonaName, PersonaRelation, SourceLocator
from rodokmen.project import Project
from rodokmen.rules.privacy import LivingLimits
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
from tests.factories import birth, identification, person, source, surname
from tests.project import make_project, open_store

PRINCIPAL, HUSBAND, WIFE = PersonaRole.PRINCIPAL, PersonaRole.HUSBAND, PersonaRole.WIFE
TREE = fixture_text()


@pytest.fixture
def project(tmp_path: Path) -> Project:
    """The tree of `family_551.ged` is there as zd-0001."""
    project = make_project(tmp_path / "p", person("os-0001"), person("os-0002"))
    import_text(project, TREE)
    return project


def again(project: Project, text: str, day: int = 1, **options: object) -> ImportResult:
    return import_text(project, text, source=FIRST, now=NOW + timedelta(days=day), **options)


def without_record(text: str, xref: str) -> str:
    """The file without one record and the links to it."""
    text = re.sub(rf"^0 {xref} .*\n(?:[1-9].*\n)*", "", text, flags=re.M)
    return re.sub(rf"^1 (?:HUSB|WIFE|CHIL|FAMS|FAMC) {xref}\n(?:[2-9].*\n)*", "", text, flags=re.M)


def without_line(text: str, xref: str, *lines: str) -> str:
    """The record without the first occurrence of each line and what is under it."""
    head, record, rest = re.split(rf"(^0 {xref} .*\n(?:[1-9].*\n)*)", text, maxsplit=1, flags=re.M)
    for line in lines:
        record, n = re.subn(rf"^1 {line}\n(?:[2-9].*\n)*", "", record, count=1, flags=re.M)
        assert n == 1
    return head + record + rest


def edit(project: Project, id: EntityId, **fields: object) -> None:
    with open_store(project) as store, store.transaction() as tx:
        apply_update(tx, Update.model_validate({"id": id, "set": fields}), Agent("user"), NOW + timedelta(hours=1))


def persona_of(project: Project, xref: str, role: PersonaRole = PRINCIPAL) -> Persona:
    with open_store(project) as store:
        return all_personas(store)[xref, role]


def record_of(project: Project, xref: str) -> Record:
    with open_store(project) as store:
        return all_records(store)[xref]


def untouched(r: ImportResult) -> bool:
    c = r.counts
    return (c.records_new, c.records_updated, c.records_removed, c.personas_new, c.surnames_new) == (0, 0, 0, 0, 0)


# ---------------------------------------------------------------- nothing changed


def test_second_import_changes_nothing(project: Project) -> None:
    before = snapshot(project)
    r = again(project, TREE)
    assert untouched(r) and r.counts.records_unchanged == 21 and snapshot(project) == before
    with open_store(project) as store:
        assert [run.at for run in store.get_as(Source, FIRST).imports] == [NOW, NOW + timedelta(days=1)]


def test_order_in_the_file_does_not_matter(project: Project) -> None:
    head, *records, trailer = re.split(r"^(?=0 )", TREE, flags=re.M)[1:]
    before = snapshot(project)
    assert untouched(again(project, head + "".join(reversed(records)) + trailer))
    assert snapshot(project) == before


def test_photos_are_not_attached_twice(project: Project) -> None:
    folder = project.root / "dokumenty" / "fotky"
    folder.mkdir(parents=True)
    (folder / "josef.jpg").write_bytes(b"josef")
    r = again(project, TREE, media_dir="dokumenty")
    assert r.counts.records_updated == 1 and len(record_of(project, "@I1@").media) == 1
    before = snapshot(project)
    assert untouched(again(project, TREE, day=2, media_dir="dokumenty")) and snapshot(project) == before


# ---------------------------------------------------------------- finding the records


def test_renumbered_xref_found_by_uid(project: Project) -> None:
    old = record_of(project, "@I5@"), persona_of(project, "@I5@"), persona_of(project, "@I8@")
    r = again(project, TREE.replace("@I5@", "@I105@").replace("@F3@", "@F103@"))
    assert (r.counts.records_new, r.counts.records_removed) == (0, 0)
    assert r.counts.records_updated == 3  # @I5@, @F3@ and the family where @I5@ is a partner
    assert "_UID" in "".join(r.warnings)
    record = record_of(project, "@I105@")
    assert record.id == old[0].id and record.locator.external_uid == old[0].locator.external_uid
    assert persona_of(project, "@I105@") == old[1] and persona_of(project, "@I8@") == old[2]


def test_swapped_numbers_do_not_swap_people(project: Project) -> None:
    first, fifth = record_of(project, "@I1@").id, record_of(project, "@I5@").id
    r = again(project, TREE.replace("@I1@", "@X@").replace("@I5@", "@I1@").replace("@X@", "@I5@"))
    assert (r.counts.records_new, r.counts.records_removed) == (0, 0)
    assert (record_of(project, "@I5@").id, record_of(project, "@I1@").id) == (first, fifth)


def test_number_given_to_somebody_else(project: Project) -> None:
    """@I13@ is deleted in the tree and a new person got the number."""
    old = record_of(project, "@I13@").id
    text = without_record(TREE, "@I13@").replace(
        "0 TRLR", "0 @I13@ INDI\n1 NAME Karel /Jiný/\n1 _UID NOVE\n1 DEAT Y\n0 TRLR"
    )
    r = again(project, text)
    assert (r.counts.records_new, r.counts.records_removed) == (1, 1)
    assert record_of(project, "@I13@").id != old
    with open_store(project) as store:
        removed = store.get_as(Record, old)
    assert removed.state is RecordState.REMOVED_IN_SOURCE
    assert removed.locator == SourceLocator(external_uid="00000000-0000-4000-8000-000000000013")
    back = again(project, TREE, day=2)
    assert (back.counts.records_new, back.counts.records_removed) == (0, 1)
    assert record_of(project, "@I13@").id == old and record_of(project, "@I13@").state is RecordState.CURRENT


def test_program_that_makes_new_uids_every_time(project: Project) -> None:
    old = record_of(project, "@I1@")
    r = again(project, TREE.replace("_UID 00000000", "_UID 11111111"))
    assert (r.counts.records_new, r.counts.records_removed, r.counts.records_updated) == (0, 0, 21)
    new = record_of(project, "@I1@")
    assert new.id == old.id and new.locator.external_uid == "11111111-0000-4000-8000-000000000001"


def test_missing_uid_keeps_the_known_one(project: Project) -> None:
    before = snapshot(project)
    assert untouched(again(project, re.sub(r"^1 _UID .*\n", "", TREE, flags=re.M)))
    assert snapshot(project) == before


# ---------------------------------------------------------------- removed and returned


def test_removed_person_is_marked_not_deleted(project: Project) -> None:
    before = record_of(project, "@I13@"), persona_of(project, "@I13@")
    text = without_record(TREE, "@I13@")
    r = again(project, text)
    assert (r.counts.records_removed, r.counts.records_new) == (1, 0)
    record, persona = record_of(project, "@I13@"), persona_of(project, "@I13@")
    assert (record.id, record.state, persona) == (before[0].id, RecordState.REMOVED_IN_SOURCE, before[1])
    assert untouched(again(project, text, day=2))  # it is not removed again
    r = again(project, TREE, day=3)
    assert (r.counts.records_updated, r.counts.records_new) == (1, 0)
    assert record_of(project, "@I13@").state is RecordState.CURRENT


def test_partner_who_left_the_family(project: Project) -> None:
    husband, wife = persona_of(project, "@F1@", HUSBAND), persona_of(project, "@F1@", WIFE)
    text = TREE.replace("1 HUSB @I1@\n", "").replace("1 FAMS @F1@\n", "", 1)
    r = again(project, text)
    left, stays = persona_of(project, "@F1@", HUSBAND), persona_of(project, "@F1@", WIFE)
    assert left.names == husband.names and (left.details, left.relations, left.note) == ((), (), None)
    assert stays.id == wife.id and stays.details == husband.details and stays.note == husband.note
    assert str(husband.id) in "".join(r.warnings)
    assert untouched(again(project, text, day=2))


def test_other_records_of_the_source_are_left_alone(project: Project) -> None:
    """A record of the source cited in words, and records of another tree with the same numbers."""
    import_text(project, TREE)
    cited = Record(
        id=record_of(project, "@I1@").id.__class__("ci-000900"),
        source=FIRST,
        kind=RecordKind.FAMILY_TREE_PERSON,
        locator=SourceLocator(external_ref="poznámka u rodiny"),
        attribution=Attribution(by=Agent("conversion")),
    )
    with open_store(project) as store, store.transaction() as tx:
        tx.put(cited)
    before = snapshot(project)
    assert untouched(again(project, TREE)) and snapshot(project) == before


# ---------------------------------------------------------------- changed values


def test_changed_values_update_the_same_personas(project: Project) -> None:
    before = persona_of(project, "@I1@")
    r = again(
        project, TREE.replace("2 DATE 12 MAR 1870", "2 DATE 13 MAR 1870").replace("Josef /Novák/", "Jozef /Novák/")
    )
    after = persona_of(project, "@I1@")
    assert after.id == before.id and after.details != before.details and after.names[0].original == "Jozef Novák"
    assert (after.relations, after.note) == (before.relations, before.note)
    assert r.counts.records_updated == 2  # the person and the family with the same name of the husband
    assert (r.counts.records_unchanged, r.counts.surnames_new) == (19, 0)


def test_identification_survives_reimport(project: Project) -> None:
    persona = persona_of(project, "@I1@")
    accepted = identification("zt-0001", persona.id, "os-0001")
    evidence = (EvidenceRef(record=persona.record, persona=persona.id),)
    with open_store(project) as store, store.transaction() as tx:
        tx.put(accepted)
        tx.put(birth("tv-000001", "os-0001", evidence=evidence))
    kept = {p: sha for p, sha in snapshot(project).items() if p.startswith(("identification/", "fact/"))}
    again(project, TREE.replace("12 MAR 1870", "13 MAR 1870"))
    again(project, without_record(TREE, "@I1@"), day=2)
    after = snapshot(project)
    assert len(kept) == 2 and {p: after[p] for p in kept} == kept


def test_new_person_becomes_a_parent(project: Project) -> None:
    text = TREE.replace(
        "0 @F1@ FAM", "0 @I20@ INDI\n1 NAME Adam /Novák/\n1 DEAT Y\n0 @F9@ FAM\n1 HUSB @I20@\n1 CHIL @I1@\n0 @F1@ FAM"
    )
    r = again(project, text)
    assert (r.counts.records_new, r.counts.personas_new, r.counts.records_updated) == (2, 2, 1)
    (relation,) = persona_of(project, "@I1@").relations
    assert (relation.to, relation.kind) == (persona_of(project, "@I20@").id, PersonaRelKind.CHILD_OF)


# ---------------------------------------------------------------- living


def test_person_living_now_is_reduced(project: Project) -> None:
    """Hana was dead in the first file; without the death she is living (born 1938)."""
    folder = project.root / "dokumenty"
    folder.mkdir()
    (folder / "hana.jpg").write_bytes(b"hana")
    dead = TREE.replace(
        "1 NAME Hana /Nováková/", "1 NAME Hana /Nováková/\n1 OCCU učitelka\n1 NOTE Tajné\n1 OBJE\n2 FILE hana.jpg"
    )
    again(project, dead, media_dir="dokumenty")
    assert record_of(project, "@I11@").media and persona_of(project, "@I11@").note
    r = again(project, without_line(dead, "@I11@", "DEAT"), day=2, media_dir="dokumenty")
    assert r.living_reduced == 3
    hana = persona_of(project, "@I11@")
    assert [d.kind for d in hana.details] == [DetailKind.SEX, DetailKind.BIRTH_DATE] and hana.note is None
    assert record_of(project, "@I11@").media == () and "so-" in "".join(r.warnings)


def never(ind: GedIndividual, *, limits: LivingLimits) -> bool:
    return False


def test_misread_year_stored_earlier_is_reduced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same file again, first stored when a year such as 35 still meant that the person is long dead."""
    project = make_project(tmp_path / "q", person("os-0001"))
    text = without_line(TREE, "@I11@", "DEAT", "BIRT").replace(
        "1 NAME Hana /Nováková/", "1 NAME Hana /Nováková/\n1 BIRT\n2 DATE 1 JAN 0035\n1 OCCU učitelka\n1 NOTE Tajné"
    )
    with monkeypatch.context() as m:
        m.setattr("rodokmen.exchange.persona_values.is_living", never)
        import_text(project, text)
    assert persona_of(project, "@I11@").note
    again(project, text)
    hana = persona_of(project, "@I11@")
    assert [d.kind for d in hana.details] == [DetailKind.SEX] and hana.note is None


def test_marriage_of_somebody_living_now_is_taken_back(project: Project) -> None:
    assert persona_of(project, "@F4@", HUSBAND).details
    again(project, without_line(TREE, "@I10@", "DEAT"))
    assert persona_of(project, "@F4@", HUSBAND).details == ()


# ---------------------------------------------------------------- edited by hand


def test_hand_edited_persona_is_kept_and_reported(project: Project) -> None:
    id = persona_of(project, "@I1@").id
    edit(project, id, note="Opraveno podle matriky")
    before = snapshot(project)
    for day in (1, 2):
        r = again(project, TREE.replace("12 MAR 1870", "13 MAR 1870"), day=day)
        assert untouched(r) and snapshot(project) == before
        assert any(str(id) in w and "Ručně" in w for w in r.warnings)


def test_hand_edit_the_tree_agrees_with_is_not_reported(project: Project) -> None:
    edit(project, persona_of(project, "@I1@").id, information="secondary")
    assert again(project, TREE).warnings == ()


def test_persona_changed_by_an_import_is_not_hand_edited(project: Project) -> None:
    changed = TREE.replace("12 MAR 1870", "13 MAR 1870")
    assert again(project, changed).counts.records_updated == 1
    assert again(project, TREE, day=2).counts.records_updated == 1


def test_hand_edit_of_somebody_living_now_gives_way_to_privacy(project: Project) -> None:
    id = persona_of(project, "@I11@").id
    edit(project, id, note="Doplněno ručně")
    r = again(project, without_line(TREE, "@I11@", "DEAT"))
    hana = persona_of(project, "@I11@")
    assert hana.note is None and [d.kind for d in hana.details] == [DetailKind.SEX, DetailKind.BIRTH_DATE]
    assert any(str(id) in w and "žijící" in w for w in r.warnings)


def test_name_of_the_living_corrected_by_hand_is_kept(project: Project) -> None:
    petr = persona_of(project, "@I8@")
    names = [
        {"original": "Petr Novák ml.", "given": "Petr", "surname": "Novák", "surname_id": petr.names[0].surname_id}
    ]
    edit(project, petr.id, names=names)
    r = again(project, TREE)
    assert untouched(r) and persona_of(project, "@I8@").names[0].original == "Petr Novák ml."


def test_record_edited_by_hand_keeps_the_edit(project: Project) -> None:
    id = record_of(project, "@I13@").id
    edit(project, id, summary="Zemřela malá", verified=True)
    again(project, without_record(TREE, "@I13@"))
    record = record_of(project, "@I13@")
    assert (record.summary, record.verified) == ("Zemřela malá", True)
    assert record.state is RecordState.REMOVED_IN_SOURCE


# ---------------------------------------------------------------- another partner in an identified persona


@pytest.mark.parametrize("new_partner_identified", [False, True])
def test_replaced_partner_does_not_move_an_identification(project: Project, new_partner_identified: bool) -> None:
    husband = persona_of(project, "@F1@", HUSBAND)
    with open_store(project) as store, store.transaction() as tx:
        tx.put(identification("zt-0001", husband.id, "os-0001"))
        if new_partner_identified:
            tx.put(identification("zt-0002", all_personas(store)["@I4@", PRINCIPAL].id, "os-0002"))
    r = again(project, TREE.replace("1 HUSB @I1@", "1 HUSB @I4@").replace("1 FAMS @F1@\n", "", 1))
    assert persona_of(project, "@F1@", HUSBAND) == husband
    assert any(str(husband.id) in w for w in r.warnings)


def test_renamed_partner_is_the_same_person(project: Project) -> None:
    husband = persona_of(project, "@F1@", HUSBAND)
    with open_store(project) as store, store.transaction() as tx:
        tx.put(identification("zt-0001", husband.id, "os-0001"))
    r = again(project, TREE.replace("Josef /Novák/", "Jozef /Novák/"))
    assert persona_of(project, "@F1@", HUSBAND).names[0].original == "Jozef Novák" and r.warnings == ()


# ---------------------------------------------------------------- a project from the conversion


def converted(tmp_path: Path) -> Project:
    """Records and personas as the first version stored them: names only, `?` in the register, no import run."""
    by, conv = Attribution(by=Agent("import:zd-0001")), Attribution(by=Agent("conversion"))
    refs = {"ci-000001": "@I1@", "ci-000002": "@I2@", "ci-000003": "@F1@"}

    def record(id: str) -> Record:
        kind = RecordKind.FAMILY_TREE_FAMILY if refs[id].startswith("@F") else RecordKind.FAMILY_TREE_PERSON
        locator = {"external_ref": refs[id]} | ({"external_uid": "UID-1"} if id == "ci-000001" else {})
        return Record.model_validate(
            {"id": id, "source": "zd-0001", "kind": kind, "locator": locator, "attribution": conv}
        )

    def persona(id: str, record: str, role: PersonaRole, name: PersonaName, *to: str) -> Persona:
        relations = tuple(PersonaRelation(to=PersonaId(t), kind=PersonaRelKind.SPOUSE_OF) for t in to)
        return Persona.model_validate(
            {"id": id, "record": record, "role": role, "names": (name,), "relations": relations, "attribution": by}
        )

    jan = PersonaName(original="Jan Novák", given="Jan", surname="Novák", surname_id=SurnameId("pj-0001"))
    eva = PersonaName(original="Eva ?", given="Eva", surname="?", surname_id=SurnameId("pj-0002"))
    return make_project(
        tmp_path,
        evolve(source("zd-0001"), kind=SourceKind.FAMILY_TREE),
        surname("pj-0001", "Novák", ("novak",)),
        surname("pj-0002", "?", ("",)),
        *(record(id) for id in refs),
        persona("vy-000001", "ci-000001", PRINCIPAL, jan),
        persona("vy-000002", "ci-000002", PRINCIPAL, eva),
        persona("vy-000003", "ci-000003", HUSBAND, jan, "vy-000004"),
        persona("vy-000004", "ci-000003", WIFE, eva),
        person("os-0001"),
        identification("zt-0001", "vy-000001", "os-0001"),
    )


CONVERTED_TREE = """0 HEAD
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Jan /Novák/
1 _UID UID-1
1 SEX M
1 DEAT
2 DATE 1890
1 FAMS @F1@
0 @I2@ INDI
1 NAME Eva /?/
1 _UID UID-2
1 DEAT Y
1 FAMS @F1@
0 @F1@ FAM
1 _UID UID-3
1 HUSB @I1@
1 WIFE @I2@
1 MARR
2 DATE 1850
0 TRLR
"""


def test_converted_project_gets_details_not_new_names(tmp_path: Path) -> None:
    project = converted(tmp_path)
    with open_store(project) as store:
        names = {p.id: p.names for p in all_personas(store).values()}
    r = again(project, CONVERTED_TREE)
    c = r.counts
    assert (c.records_new, c.records_updated, c.personas_new, c.surnames_new, r.warnings) == (0, 3, 0, 0, ())
    with open_store(project) as store:
        personas = all_personas(store)
        assert {p.id: p.names for p in personas.values()} == names
        assert [d.kind for d in personas["@I1@", PRINCIPAL].details] == [DetailKind.SEX, DetailKind.DEATH_DATE]
        assert [d.kind for d in personas["@F1@", HUSBAND].details] == [DetailKind.MARRIAGE_DATE]
        assert all_records(store)["@I2@"].locator.external_uid == "UID-2"
        assert [i.person for i in store.iter(EntityKind.IDENTIFICATION) if isinstance(i, Identification)] == ["os-0001"]
    before = snapshot(project)
    assert untouched(again(project, CONVERTED_TREE, day=2)) and snapshot(project) == before


def test_surname_only_a_kept_persona_would_need_is_not_registered(project: Project) -> None:
    edit(project, persona_of(project, "@I13@").id, note="ručně")
    r = again(project, TREE.replace("Lenka /Svobodová/", "Lenka /Neznámá/"))
    assert r.counts.surnames_new == 0
    with open_store(project) as store:
        assert "Neznámá" not in {s.name for s in store.iter(EntityKind.SURNAME) if isinstance(s, Surname)}


def test_tree_from_another_reader_into_the_same_source(project: Project) -> None:
    """A Family Tree Builder backup has the same numbers but no UIDs."""
    tree = read_tree(parse(TREE.encode()))
    bare = evolve(
        tree,
        individuals={x: evolve(i, uid=None) for x, i in tree.individuals.items()},
        families={x: evolve(f, uid=None) for x, f in tree.families.items()},
    )
    before = snapshot(project)
    r = import_parsed(project, bare, source=SourceId("zd-0001"), format="ftb", now=NOW + timedelta(days=1))
    assert untouched(r) and snapshot(project) == before


# ---------------------------------------------------------------- the number of a person in a family


def partner_numbers(project: Project) -> dict[tuple[str, PersonaRole], str | None]:
    with open_store(project) as store:
        personas = all_personas(store)
    return {
        key: p.locator.external_ref if p.locator else None for key, p in personas.items() if p.role is not PRINCIPAL
    }


def tree_numbers(text: str) -> dict[tuple[str, PersonaRole], str]:
    tree = read_tree(parse(text.encode()))
    members = ((f.xref, role, x) for f in tree.families.values() for role, x in ((HUSBAND, f.husband), (WIFE, f.wife)))
    return {(family, role): xref for family, role, xref in members if xref is not None}


def swap(text: str, a: str, b: str) -> str:
    return text.replace(a, "@#@").replace(b, a).replace("@#@", b)


def test_partners_know_their_numbers(project: Project) -> None:
    assert partner_numbers(project) == tree_numbers(TREE)
    with open_store(project) as store:
        assert all(p.locator is None for (_, role), p in all_personas(store).items() if role is PRINCIPAL)


def test_numbers_of_partners_are_filled_in_and_the_edit_stays(project: Project) -> None:
    """The import writes the number into a persona edited by hand; it is still the user's in the imports after."""
    husband = persona_of(project, "@F1@", HUSBAND)
    edit(project, husband.id, locator=None, note="Ručně")
    for day in (1, 2):
        again(project, TREE, day=day)
        after = persona_of(project, "@F1@", HUSBAND)
        assert after.locator == husband.locator and after.note == "Ručně"
    before = snapshot(project)
    again(project, TREE, day=3)
    assert snapshot(project) == before


def test_other_fields_of_the_locator_stay(project: Project) -> None:
    husband = persona_of(project, "@F1@", HUSBAND)
    edit(project, husband.id, locator={"text": "list 3"})
    again(project, TREE)
    after = persona_of(project, "@F1@", HUSBAND).locator
    assert after is not None and after.text == "list 3" and after.external_ref == tree_numbers(TREE)["@F1@", HUSBAND]


def test_renumbered_tree_rewrites_the_numbers(project: Project) -> None:
    text = swap(TREE, "@I1@", "@I2@")
    again(project, text)
    assert partner_numbers(project) == tree_numbers(text)


def test_partner_who_is_no_longer_there_keeps_the_own_number(project: Project) -> None:
    """Also when the file has given the person another number."""
    family, role = "@F1@", HUSBAND
    old = tree_numbers(TREE)[family, role]
    text = without_line(TREE, family, f"HUSB {old}")
    again(project, text)
    assert partner_numbers(project)[family, role] == old
    again(project, swap(text, old, "@I12@"), day=2)
    assert partner_numbers(project)[family, role] == "@I12@"


def test_undated_death_comes_and_goes_with_the_file(tmp_path: Path) -> None:
    def tree(*death: str) -> str:
        who = ("0 @I1@ INDI", "1 NAME Karel /Novotný/", "1 BIRT", "2 DATE 1980", *death)
        return "\n".join(("0 HEAD", "1 GEDC", "2 VERS 5.5.1", "1 CHAR UTF-8", *who, "0 TRLR", ""))

    project = make_project(tmp_path / "p")
    import_text(project, tree("1 DEAT Y"))
    assert persona_of(project, "@I1@").died
    again(project, tree())
    assert not persona_of(project, "@I1@").died
