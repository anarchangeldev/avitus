"""Proposing who the people of a foreign tree are (`compare_source`), over invented people."""

import json
from pathlib import Path

import pytest

from rodokmen import clock
from rodokmen.cli import main
from rodokmen.errors import RodokmenError
from rodokmen.exchange.compare import CompareResult, GivenDiffers, compare_source
from rodokmen.matching import score_candidates
from rodokmen.model.conclusions import Identification
from rodokmen.model.enums import Certainty, IdentificationState, NameKind, ParentKind, RecordState, Sex
from rodokmen.model.ids import Agent, IdentificationId, PersonId, SourceId
from rodokmen.model.kinds import Entity, EntityKind
from rodokmen.queries.persona_links import PersonaLinks
from rodokmen.storage.store import Store
from rodokmen.write.conclusions import set_identification_state
from tests.exchange.tree_and_ours import (
    REGISTER,
    TREE,
    born,
    family,
    husband,
    in_tree,
    linked,
    ours,
    sexed,
    tree_source,
    vy,
    wife,
)
from tests.factories import couple, parent_child
from tests.project import make_project, open_store

REJECTED = IdentificationState.REJECTED


def compared(tmp_path: Path, *entities: Entity, margin: int = 2) -> tuple[CompareResult, dict[str, Identification]]:
    """The result and the identifications written, by persona."""
    project = make_project(tmp_path, *REGISTER, *tree_source(), *entities)
    with open_store(project) as store:
        result = compare_source(store, TREE, margin=margin)
        assert store.integrity() == ()
        return result, {str(i.persona): i for i in written(store, result)}


def written(store: Store, result: CompareResult) -> list[Identification]:
    return [store.get_as(Identification, id) for id in result.proposed]


def test_compare_proposes_only_clear_match(tmp_path: Path) -> None:
    result, proposed = compared(
        tmp_path,
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *in_tree(2, "Josef", "Dvořák", born("1860")),
        *in_tree(3, "Emil", "Veselý", born("1870")),
        *ours(1, "Karel", "Novotný", "1851"),
        *ours(2, "Josef", "Dvořák", "1860"),
        *ours(3, "Josef", "Dvořák", "1861"),
        *ours(4, "Adam", "Veselý", "1870"),
    )
    assert list(proposed) == [vy(1)]
    one = proposed[vy(1)]
    assert (one.person, one.state, one.certainty) == ("os-0001", IdentificationState.PROPOSED, Certainty.PROBABLE)
    assert one.reason == "compare: křestní jméno, rok narození"
    assert one.attribution.by == Agent("claude")
    (unsure,) = result.ambiguous
    assert unsure.persona == vy(2)
    assert [(c.person, c.score) for c in unsure.candidates] == [("os-0002", 6), ("os-0003", 6)]
    assert result.unmatched == 1


@pytest.mark.parametrize(("theirs", "mine"), [("35", "1850"), ("1850", "35"), ("35", "35")])
def test_misread_year_neither_joins_nor_parts(tmp_path: Path, theirs: str, mine: str) -> None:
    """A year before 1000 is a misread short one: no points for it, and nobody is ruled out by it."""
    project = make_project(tmp_path, *REGISTER, *tree_source(), *in_tree(1, "Karel", "Novotný", born(theirs)),
                           *ours(1, "Karel", "Novotný", mine))  # fmt: skip
    with open_store(project) as store:
        (found,) = score_candidates(store, vy(1))
        assert (found.score, found.reasons) == (3, ("křestní jméno",))


@pytest.mark.parametrize(("margin", "proposed"), [(2, 1), (3, 0)])
def test_margin(tmp_path: Path, margin: int, proposed: int) -> None:
    """6 points against 4 (born 5 years apart)."""
    people = (*ours(1, "Karel", "Novotný", "1850"), *ours(2, "Karel", "Novotný", "1855"))
    result, _ = compared(tmp_path, *in_tree(1, "Karel", "Novotný", born("1850")), *people, margin=margin)
    assert (len(result.proposed), len(result.ambiguous)) == (proposed, 1 - proposed)


def test_ambiguous_shows_at_most_three(tmp_path: Path) -> None:
    people = [e for n in range(1, 6) for e in ours(n, "Karel", "Novotný", "1850")]
    result, _ = compared(tmp_path, *in_tree(1, "Karel", "Novotný", born("1850")), *people)
    assert [c.person for c in result.ambiguous[0].candidates] == ["os-0001", "os-0002", "os-0003"]


def test_rejected_pair_never_proposed_again(tmp_path: Path) -> None:
    result, _ = compared(
        tmp_path,
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *ours(1, "Karel", "Novotný", "1850"),
        linked(1, vy(1), 1, REJECTED),
    )
    assert result == CompareResult(proposed=(), ambiguous=(), unmatched=1)


def test_rejected_person_does_not_stand_in_the_way(tmp_path: Path) -> None:
    _, proposed = compared(
        tmp_path,
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *ours(1, "Karel", "Novotný", "1850"),
        *ours(2, "Karel", "Novotný", "1850"),
        linked(1, vy(1), 1, REJECTED),
    )
    assert proposed[vy(1)].person == "os-0002"


@pytest.mark.parametrize("state", [IdentificationState.ACCEPTED, IdentificationState.PROPOSED])
def test_identified_and_removed_personas_are_left_out(tmp_path: Path, state: IdentificationState) -> None:
    result, _ = compared(
        tmp_path,
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *in_tree(2, "Karel", "Novotný", born("1850"), state=RecordState.REMOVED_IN_SOURCE),
        *ours(1, "Karel", "Novotný", "1850"),
        *ours(2, "Karel", "Novotný", "1855"),
        linked(1, vy(1), 2, state),
    )
    assert result == CompareResult(proposed=(), ambiguous=(), unmatched=0)


def test_second_run_writes_nothing(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *REGISTER,
        *tree_source(),
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *in_tree(2, "Josef", "Dvořák", born("1860")),
        *ours(1, "Karel", "Novotný", "1850"),
        *ours(2, "Josef", "Dvořák", "1860"),
        *ours(3, "Josef", "Dvořák", "1860"),
    )
    with open_store(project) as store:
        first = compare_source(store, TREE)
        before = {e.model_dump_json() for e in store.iter(EntityKind.IDENTIFICATION)}
        second = compare_source(store, TREE)
        assert len(first.proposed) == 1
        assert second == CompareResult(proposed=(), ambiguous=first.ambiguous, unmatched=0)
        assert {e.model_dump_json() for e in store.iter(EntityKind.IDENTIFICATION)} == before


def test_married_name_matches(tmp_path: Path) -> None:
    """Our Anna is known by her birth surname only; the tree puts both on the persona."""
    _, proposed = compared(
        tmp_path,
        *in_tree(1, "Anna", "Dvořáková", born("1850"), married="Novotná"),
        *ours(1, "Anna", "Dvořáková", "1850", sex=Sex.F),
    )
    assert proposed[vy(1)].person == "os-0001"


def test_only_the_married_name_is_common(tmp_path: Path) -> None:
    she = in_tree(1, "Anna", "Dvořáková", born("1850"), married="Veselá")
    assert she[1].names[1].kind is NameKind.MARRIED
    _, proposed = compared(tmp_path, *she, *ours(1, "Anna", "Veselá", "1850", sex=Sex.F))
    assert proposed[vy(1)].person == "os-0001"


def test_sex_of_the_tree_persona_counts(tmp_path: Path) -> None:
    she = in_tree(1, "Alex", "Novotný", sexed(Sex.F), born("1850"))
    result, _ = compared(tmp_path, *she, *ours(1, "Alex", "Novotný", "1850", sex=Sex.M))
    assert result.unmatched == 1


# --- relatives -------------------------------------------------------------------------------------------------


def test_relatives_raise_score(tmp_path: Path) -> None:
    """Two Josefs of one year; the father of the persona is accepted as the father of the second one."""
    project = make_project(
        tmp_path,
        *REGISTER,
        *tree_source(),
        *in_tree(1, "Josef", "Novotný", born("1880"), parents=(2,)),
        *in_tree(2, "Karel", "Novotný", born("1850")),
        *ours(1, "Josef", "Novotný", "1880"),
        *ours(2, "Josef", "Novotný", "1880"),
        *ours(3, "Karel", "Novotný", "1850"),
        parent_child("vz-000001", "os-0003", "os-0002", preferred=True),
        linked(1, vy(2), 3, IdentificationState.PROPOSED),
    )
    with open_store(project) as store:
        assert relatives(store, 1, "os-0002") == ()
        assert len(compare_source(store, TREE).ambiguous) == 1  # only a proposal so far
        accept(store, IdentificationId("zt-9001"))
        assert relatives(store, 1, "os-0002") == ("otec",)
        assert relatives(store, 1, "os-0001") == ()
        (found,) = written(store, compare_source(store, TREE))
        assert (found.person, found.reason) == ("os-0002", "compare: křestní jméno, rok narození, otec")


def relatives(store: Store, n: int, person: str) -> tuple[str, ...]:
    """The accepted relatives of the persona who are relatives of the person."""
    return tuple(r.label for r in PersonaLinks(store).known_relatives(vy(n)) if person in r.relative_of)


def accept(store: Store, id: IdentificationId) -> None:
    set_identification_state(store, id, IdentificationState.ACCEPTED, None, Agent("claude"), clock.now())


def test_relatives_of_every_kind_and_the_cap(tmp_path: Path) -> None:
    """The father, the wife (from the family record), a son and a daughter are known: 8 points, capped at 6."""
    he = in_tree(1, "Josef", "Novotný", born("1880"), parents=(2,))
    she = in_tree(3, "Anna", "Dvořáková", married="Novotná")
    project = make_project(
        tmp_path,
        *REGISTER,
        *tree_source(),
        *he,
        *in_tree(2, "Karel", "Novotný"),
        *she,
        *in_tree(4, "Emil", "Novotný", parents=(1, 3)),
        *in_tree(5, "Marie", "Novotná", parents=(1, 3)),
        *family(1, he, she),
        *ours(1, "Josef", "Novotný", "1880"),
        *ours(2, "Karel", "Novotný"),
        *ours(3, "Anna", "Dvořáková", sex=Sex.F),
        *ours(4, "Emil", "Novotný"),
        *ours(5, "Marie", "Novotná", sex=Sex.F),
        parent_child("vz-000001", "os-0002", "os-0001", preferred=True),
        parent_child("vz-000002", "os-0001", "os-0004", preferred=True),
        parent_child("vz-000003", "os-0001", "os-0005", preferred=True),
        couple("vz-000004", "os-0001", "os-0003"),
        *(linked(n, vy(n), n) for n in (2, 3)),
    )
    with open_store(project) as store:
        assert relatives(store, 1, "os-0001") == ("otec", "manželka")
        with store.transaction() as tx:
            for n in (4, 5):
                tx.put(linked(n, vy(n), n))
        assert len(relatives(store, 1, "os-0001")) == 4
        best = score_candidates(store, vy(1))[0]
        assert (best.person, best.score, len(best.reasons)) == ("os-0001", 12, 2 + 3)


def test_a_disproved_parent_does_not_count(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *REGISTER,
        *tree_source(),
        *in_tree(1, "Josef", "Novotný", parents=(2,)),
        *in_tree(2, "Karel", "Novotný"),
        *ours(1, "Josef", "Novotný"),
        *ours(2, "Karel", "Novotný"),
        parent_child("vz-000001", "os-0002", "os-0001", certainty=Certainty.DISPROVED),
        linked(2, vy(2), 2),
    )
    with open_store(project) as store:
        assert relatives(store, 1, "os-0001") == ()


# --- families --------------------------------------------------------------------------------------------------


def test_family_personas_follow_their_individual(tmp_path: Path) -> None:
    he = in_tree(1, "Karel", "Novotný", born("1850"))
    she = in_tree(2, "Anna", "Dvořáková", married="Novotná")
    entities = (
        *he,
        *she,
        *family(1, he, she),
        *ours(1, "Karel", "Novotný", "1700"),
        *ours(2, "Anna", "Dvořáková", sex=Sex.F),
    )
    result, proposed = compared(tmp_path, *entities, linked(1, vy(1), 1))
    assert {k: v.person for k, v in proposed.items()} == {husband(1): "os-0001"}
    assert proposed[husband(1)].reason == f"compare: v rodině stromu je to táž osoba jako přijatá {vy(1)}"
    assert result.unmatched == 1  # Anna; the personas of families are not counted


def test_rejected_family_persona_is_not_proposed_again(tmp_path: Path) -> None:
    he = in_tree(1, "Karel", "Novotný")
    result, _ = compared(
        tmp_path,
        *he,
        *family(1, he, None),
        *ours(1, "Karel", "Novotný"),
        linked(1, vy(1), 1),
        linked(2, husband(1), 1, REJECTED),
    )
    assert result.proposed == ()


def namesakes(*, numbered: bool) -> tuple[Entity, ...]:
    """Two couples Karel + Anna; only the second one has a child."""
    he, she = in_tree(1, "Karel", "Novotný"), in_tree(3, "Anna", "Dvořáková")
    he2, she2 = in_tree(2, "Karel", "Novotný"), in_tree(4, "Anna", "Dvořáková")
    return (
        *he,
        *she,
        *he2,
        *she2,
        *in_tree(5, "Josef", "Novotný", parents=(2, 4)),
        *family(1, he, she, numbered=numbered),
        *family(2, he2, she2, numbered=numbered),
        *(e for n in (1, 2) for e in ours(n, "Karel", "Novotný")),
        *(e for n in (3, 4) for e in ours(n, "Anna", "Dvořáková", sex=Sex.F)),
        *(linked(n, vy(n), n) for n in (1, 2, 3, 4)),
    )


def test_namesakes_in_families_are_told_apart_by_the_number(tmp_path: Path) -> None:
    _, proposed = compared(tmp_path, *namesakes(numbered=True))
    assert {k: v.person for k, v in proposed.items()} == {
        husband(1): "os-0001",
        wife(1): "os-0003",
        husband(2): "os-0002",
        wife(2): "os-0004",
    }


def test_namesakes_without_a_number_are_left_alone(tmp_path: Path) -> None:
    """A common child of one couple says nothing about the other one."""
    _, proposed = compared(tmp_path, *namesakes(numbered=False))
    assert proposed == {}


@pytest.mark.parametrize("numbered", [True, False])
def test_two_namesake_husbands_of_one_wife(tmp_path: Path, numbered: bool) -> None:
    he, he2, she = in_tree(1, "Karel", "Novotný"), in_tree(2, "Karel", "Novotný"), in_tree(3, "Anna", "Dvořáková")
    _, proposed = compared(
        tmp_path,
        *he,
        *he2,
        *she,
        *in_tree(5, "Josef", "Novotný", parents=(2, 3)),
        *family(1, he, she, numbered=numbered),
        *family(2, he2, she, numbered=numbered),
        *ours(1, "Karel", "Novotný"),
        *ours(2, "Karel", "Novotný"),
        *ours(3, "Anna", "Dvořáková", sex=Sex.F),
        *(linked(n, vy(n), n) for n in (1, 2, 3)),
    )
    husbands = {husband(1): "os-0001", husband(2): "os-0002"} if numbered else {}
    assert {k: v.person for k, v in proposed.items()} == {wife(1): "os-0003", wife(2): "os-0003", **husbands}


def test_a_number_nobody_has_is_not_replaced_by_the_name(tmp_path: Path) -> None:
    he, gone = in_tree(1, "Karel", "Novotný"), in_tree(2, "Karel", "Novotný", state=RecordState.REMOVED_IN_SOURCE)
    entities = (*he, *gone, *family(1, gone, None), *ours(1, "Karel", "Novotný"), linked(1, vy(1), 1))
    assert compared(tmp_path, *entities)[0].proposed == ()


@pytest.mark.parametrize("numbered", [True, False])
def test_a_partner_of_a_namesake_brings_no_points(tmp_path: Path, numbered: bool) -> None:
    pair = couple("vz-000001", "os-0001", "os-0003")
    project = make_project(tmp_path, *REGISTER, *tree_source(), *namesakes(numbered=numbered), pair)
    with open_store(project) as store:
        assert relatives(store, 1, "os-0001") == (("manželka",) if numbered else ())
        assert relatives(store, 2, "os-0001") == ()


# --- more personas for one person ------------------------------------------------------------------------------


def test_two_personas_for_one_person_name_each_other(tmp_path: Path) -> None:
    people = (
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *in_tree(2, "Karel", "Novotný", born("1851")),
        *ours(1, "Karel", "Novotný", "1850"),
    )
    project = make_project(tmp_path, *REGISTER, *tree_source(), *people)
    with open_store(project) as store:
        result = compare_source(store, TREE)
        reasons = {i.persona: i.reason for i in written(store, result)}
        assert reasons.keys() == {vy(1), vy(2)}
        assert vy(2) in (reasons[vy(1)] or "")
        assert vy(1) in (reasons[vy(2)] or "")
        (clash,) = result.clashes
        assert (clash.person, [p.persona for p in clash.personas]) == ("os-0001", [vy(1), vy(2)])
        assert compare_source(store, TREE).clashes == result.clashes  # still undecided


@pytest.mark.parametrize("state", [IdentificationState.ACCEPTED, IdentificationState.PROPOSED])
def test_a_person_another_persona_already_has(tmp_path: Path, state: IdentificationState) -> None:
    result, proposed = compared(
        tmp_path,
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *in_tree(2, "Karel", "Novotný", born("1850")),
        *ours(1, "Karel", "Novotný", "1850"),
        linked(1, vy(1), 1, state),
    )
    assert vy(1) in (proposed[vy(2)].reason or "")
    (clash,) = result.clashes
    assert [(p.persona, p.state) for p in clash.personas] == [(vy(1), state), (vy(2), IdentificationState.PROPOSED)]


def test_accepted_duplicates_are_no_clash(tmp_path: Path) -> None:
    result, _ = compared(
        tmp_path,
        *in_tree(1, "Karel", "Novotný"),
        *in_tree(2, "Karel", "Novotný"),
        *ours(1, "Karel", "Novotný"),
        *(linked(n, vy(n), 1) for n in (1, 2)),
    )
    assert result.clashes == ()


def test_cli_never_clips_clashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    people = [e for n in range(1, 13) for e in ours(n, "Karel", "Novotný", str(1700 + 11 * n))]
    pairs = [e for n in range(1, 25) for e in in_tree(n, "Karel", "Novotný", born(str(1700 + 11 * ((n + 1) // 2))))]
    make_project(tmp_path, *REGISTER, *tree_source(), *people, *pairs)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        main(["compare", TREE])
    data = json.loads(capsys.readouterr().out)
    assert data["proposed"]["more"] > 0
    assert [c["person"]["id"] for c in data["clashes"]] == [f"os-{n:04d}" for n in range(1, 13)]
    with pytest.raises(SystemExit):
        main(["--text", "compare", TREE])
    text = capsys.readouterr().out
    assert "Víc person stromu na jednu osobu: 12" in text
    assert f"{vy(23)} Karel Novotný" in text


# --- given names -----------------------------------------------------------------------------------------------


def known_parents(given: str, our_given: str | None) -> tuple[Entity, ...]:
    """A persona whose parents are accepted as the parents of our person, born a year apart: 7 points."""
    return (
        *in_tree(1, given, "Novotný", born("1851"), parents=(2, 3)),
        *in_tree(2, "Adam", "Novotný"),
        *in_tree(3, "Eva", "Dvořáková"),
        *ours(1, our_given, "Novotný", "1850"),
        *ours(2, "Adam", "Novotný"),
        *ours(3, "Eva", "Dvořáková", sex=Sex.F),
        parent_child("vz-000001", "os-0002", "os-0001", preferred=True),
        parent_child("vz-000002", "os-0003", "os-0001", preferred=True),
        *(linked(n, vy(n), n) for n in (2, 3)),
    )


def test_a_sibling_missing_here_is_not_proposed_as_the_known_one(tmp_path: Path) -> None:
    result, proposed = compared(tmp_path, *known_parents("Josef", "Karel"))
    assert proposed == {}
    assert result.given_differs == (GivenDiffers(persona=vy(1), person=PersonId("os-0001")),)
    assert (result.unmatched, result.ambiguous) == (0, ())


@pytest.mark.parametrize(
    ("given", "our_given"),
    [
        ("Josef", "Josef"),
        ("Josef", None),
        ("Josef", "?"),
        ("Josef", "Joseph"),  # the first four letters
        ("Frant.", "František"),
        ("Janek", "Jan"),
        ("Václav Josef", "JOSEF"),
        ("Karel Jan", "Emil Janek"),
    ],
)
def test_similar_or_missing_given_name_is_enough(tmp_path: Path, given: str, our_given: str | None) -> None:
    result, proposed = compared(tmp_path, *known_parents(given, our_given))
    assert proposed[vy(1)].person == "os-0001"
    assert result.given_differs == ()


@pytest.mark.parametrize(("given", "our_given"), [("Marek", "Martin"), ("J.", "Josef"), ("Jan", "Josef Karel")])
def test_different_given_names(tmp_path: Path, given: str, our_given: str) -> None:
    """Three common letters are a point of the score, not the same name."""
    result, proposed = compared(tmp_path, *known_parents(given, our_given))
    assert proposed == {}
    assert len(result.given_differs) == 1


def test_cli_lists_different_given_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path, *REGISTER, *tree_source(), *known_parents("Josef", "Karel"))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        main(["compare", TREE])
    listed = json.loads(capsys.readouterr().out)["given_differs"]
    (line,) = listed["items"]
    assert listed["more"] == 0
    assert (line["persona"], line["name"]) == (vy(1), "Josef Novotný")
    assert (line["person"]["id"], line["person"]["name"]) == ("os-0001", "Karel Novotný")
    with pytest.raises(SystemExit):
        main(["--text", "compare", TREE])
    text = capsys.readouterr().out
    assert "Nenavrženo, protože se liší křestní jméno: 1" in text
    assert f"- {vy(1)} Josef Novotný × os-0001 Karel Novotný" in text


def test_another_given_name_does_not_stand_in_the_way(tmp_path: Path) -> None:
    """The brother has 7 points, the right one 6."""
    _, proposed = compared(tmp_path, *known_parents("Josef", "Karel"), *ours(4, "Josef", "Novotný", "1851"))
    assert proposed[vy(1)].person == "os-0004"


# --- the command ----------------------------------------------------------------------------------------------


def test_only_a_family_tree_can_be_compared(tmp_path: Path) -> None:
    with open_store(make_project(tmp_path, *ours(1, "Karel", "Novotný"))) as store:
        with pytest.raises(RodokmenError) as err:
            compare_source(store, SourceId("zd-0001"))
        assert err.value.code == "compare_not_tree"


def test_cli_compare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    make_project(
        tmp_path,
        *REGISTER,
        *tree_source(),
        *in_tree(1, "Karel", "Novotný", born("1850")),
        *in_tree(2, "Josef", "Dvořák", born("1860")),
        *ours(1, "Karel", "Novotný", "1850"),
        *ours(2, "Josef", "Dvořák", "1860"),
        *ours(3, "Josef", "Dvořák", "1860"),
    )
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as done:
        main(["compare", TREE])
    data = json.loads(capsys.readouterr().out)
    assert done.value.code == 0
    (item,) = data["proposed"]["items"]
    assert (item["persona"], item["person"]["id"], item["name"]) == (vy(1), "os-0001", "Karel Novotný")
    (unsure,) = data["ambiguous"]["items"]
    assert [c["score"] for c in unsure["candidates"]] == [6, 6]
    assert data["unmatched"] == 0
    with pytest.raises(SystemExit):
        main(["--text", "compare", TREE, "--margin", "1"])
    text = capsys.readouterr().out
    assert "Navrženo: 0" in text and f"{vy(2)} Josef Dvořák" in text


def test_pedigree_does_not_matter_for_the_score(tmp_path: Path) -> None:
    project = make_project(
        tmp_path,
        *REGISTER,
        *tree_source(),
        *in_tree(1, "Josef", "Novotný", parents=(2,), pedigree=ParentKind.ADOPTIVE),
        *in_tree(2, "Karel", "Novotný"),
        *ours(1, "Josef", "Novotný"),
        *ours(2, "Karel", "Novotný"),
        parent_child("vz-000001", "os-0002", "os-0001", kind=ParentKind.ADOPTIVE),
        linked(2, vy(2), 2),
    )
    with open_store(project) as store:
        assert relatives(store, 1, "os-0001") == ("otec",)


def test_family_wife_follows_too(tmp_path: Path) -> None:
    he, she = in_tree(1, "Karel", "Novotný"), in_tree(2, "Anna", "Dvořáková", married="Novotná")
    _, proposed = compared(
        tmp_path, *he, *she, *family(1, he, she), *ours(2, "Anna", "Dvořáková", sex=Sex.F), linked(2, vy(2), 2)
    )
    assert {k: v.person for k, v in proposed.items()} == {wife(1): "os-0002"}


def test_variant_of_a_given_name_is_proposed_when_relatives_agree(tmp_path: Path) -> None:
    result, proposed = compared(tmp_path, *known_parents("Johann", "Jan"))
    assert result.given_differs == ()
    assert "obdoba křestního jména" in str(proposed)
