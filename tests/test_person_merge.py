"""rodokmen person merge: one person instead of two entries of the same human being; everybody is invented."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import Couple, CoupleEvent, EventFact, EventValue, ParentChild, Person
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    IdentificationState,
    LifeStatus,
    PrivacyOverride,
    Sex,
)
from rodokmen.model.ids import FactId, PersonId, RelationshipId
from rodokmen.model.kinds import Entity
from rodokmen.model.lists import IdRedirect, OldUrl
from rodokmen.project import load_project
from tests.factories import (
    couple,
    evidence_chain,
    evidence_ref,
    fact,
    identification,
    name_fact,
    note,
    parent_child,
    person,
    search,
)
from tests.project import make_project, open_store

type Cli = Callable[[list[str]], Result]

KEEP, DROP, WIFE, CHILD, FATHER, OTHER = (f"os-000{n}" for n in range(1, 7))


def born(n: int, who: str, when: str, certainty: Certainty = Certainty.DOCUMENTED) -> Entity:
    value = EventValue(date=parse_cs(when))
    return fact(FactKind.BIRTH, f"tv-{n:06d}", who, value=value, certainty=certainty, preferred=True)


def wedding(when: str) -> CoupleEvent:
    return CoupleEvent(kind=CoupleEventKind.MARRIAGE, date=parse_cs(when), certainty=Certainty.PROBABLE, preferred=True)


def family() -> list[Entity]:
    return [
        evolve(person(KEEP), life=LifeStatus.UNKNOWN),
        evolve(person(DROP), privacy=PrivacyOverride.HIDE, display_name="Starý Jan"),
        person(WIFE, Sex.F),
        *(person(p) for p in (CHILD, FATHER, OTHER)),
        *(e for p in (KEEP, DROP, WIFE, CHILD, FATHER, OTHER) for e in evidence_chain(p)),
        born(1, KEEP, "3. 5. 1800"),
        born(2, DROP, "3. 5. 1800"),
        name_fact("tv-000003", KEEP, preferred=True),
        name_fact("tv-000004", DROP, preferred=True),
        couple("vz-000001", KEEP, WIFE, events=(wedding("1825"),)),
        couple("vz-000002", DROP, WIFE, events=(wedding("1825"), wedding("1826")), certainty=Certainty.DOCUMENTED),
        parent_child("vz-000003", KEEP, CHILD, preferred=True),
        parent_child("vz-000004", DROP, CHILD, evidence=(evidence_ref(DROP),)),
        parent_child("vz-000005", FATHER, KEEP, preferred=True),
        parent_child("vz-000006", OTHER, DROP, preferred=True),
        note("po-0001", f"Viz {{{DROP}}}."),
        evolve(search("hl-0001"), persons=(PersonId(KEEP), PersonId(DROP))),
    ]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    def make(*entities: Entity, without: str = "") -> Path:
        changed = {str(getattr(e, "id", "")) for e in entities}
        kept = [e for e in family() if str(getattr(e, "id", "")) not in changed | {without}]
        make_project(tmp_path / "p", *kept, *entities)
        monkeypatch.chdir(tmp_path / "p")
        return tmp_path / "p"

    return make


def test_everything_of_both_is_with_the_kept_one(cli: Cli, project: Callable[..., Path]) -> None:
    root = project()
    assert cli(["check", "--integrity"]).exit_code == 0

    r = cli(["person", "merge", KEEP, DROP])

    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["joined"] == {"vz-000002": "vz-000001", "vz-000004": "vz-000003"}
    assert out["same_facts"] == [["tv-000001", "tv-000002"], ["tv-000003", "tv-000004"]] and out["conflicts"] == []
    assert cli(["check", "--integrity"]).exit_code == 0
    with open_store(load_project(root)) as store, store.read():
        kept = store.get_as(Person, PersonId(KEEP))
        assert (kept.life, kept.privacy, kept.display_name) == (
            LifeStatus.DECEASED,
            PrivacyOverride.HIDE,
            "Starý Jan",
        )
        pair = store.get_as(Couple, RelationshipId("vz-000001"))
        assert [(e.date and e.date.original, e.preferred) for e in pair.events] == [("1825", True), ("1826", False)]
        assert pair.certainty is Certainty.DOCUMENTED and len(pair.evidence) == 2
        assert len(store.get_as(ParentChild, RelationshipId("vz-000003")).evidence) == 2
        other = store.get_as(ParentChild, RelationshipId("vz-000006"))
        assert (other.child, other.preferred) == (KEEP, False)  # another father stays as a candidate
        moved = store.get_as(EventFact, FactId("tv-000002"))
        assert (moved.person, moved.preferred) == (KEEP, False)
    assert f"{{{KEEP}}}" in (root / "data/note/po-0001.json").read_text(encoding="utf-8")
    assert json.loads((root / "data/search/hl-0001.json").read_text(encoding="utf-8"))["persons"] == [KEEP]
    assert json.loads(cli(["person", "show", DROP]).stdout)["redirected_from"] == DROP
    assert cli(["fact", "merge", "tv-000001", "tv-000002"]).exit_code == 0


def test_old_addresses_and_earlier_redirects_follow(cli: Cli, project: Callable[..., Path]) -> None:
    root = project()
    with open_store(load_project(root)) as store, store.transaction() as tx:
        tx.add_old_url(OldUrl(path="stary-jan", person=PersonId(DROP)))
        tx.add_redirect(IdRedirect(old=RelationshipId("vz-000090"), new=(RelationshipId("vz-000002"),)))

    r = cli(["person", "merge", KEEP, DROP])

    assert r.exit_code == 0, r.stdout
    with open_store(load_project(root)) as store:
        assert [u.person for u in store.old_urls()] == [KEEP]
        assert {str(i.old): [*map(str, i.new)] for i in store.redirects()} == {
            "vz-000090": ["vz-000001"],
            "vz-000002": ["vz-000001"],
            "vz-000004": ["vz-000003"],
            DROP: [KEEP],
        }


def test_identifications_of_one_persona_become_one(cli: Cli, project: Callable[..., Path]) -> None:
    persona = str(evidence_ref(WIFE).persona)
    proposed = IdentificationState.PROPOSED
    root = project(
        identification("zt-9001", persona, KEEP, proposed),
        evolve(identification("zt-9002", persona, DROP, proposed), certainty=Certainty.DOCUMENTED, reason="podpis"),
    )
    out = json.loads(cli(["person", "merge", KEEP, DROP]).stdout)
    assert out["joined"]["zt-9002"] == "zt-9001"
    left = json.loads((root / "data/identification/zt-9001.json").read_text(encoding="utf-8"))
    assert (left["person"], left["certainty"], left["reason"]) == (KEEP, "documented", "podpis")
    assert cli(["check", "--integrity"]).exit_code == 0


@pytest.mark.parametrize("accepted_of", [KEEP, DROP])
def test_an_accepted_identification_wins_over_a_proposal(
    cli: Cli, project: Callable[..., Path], accepted_of: str
) -> None:
    accepted = evidence_ref(accepted_of).persona
    other = DROP if accepted_of == KEEP else KEEP
    root = project(identification("zt-9001", str(accepted), other, IdentificationState.PROPOSED))

    r = cli(["person", "merge", KEEP, DROP])

    assert r.exit_code == 0, r.stdout
    found = [json.loads(p.read_text(encoding="utf-8")) for p in (root / "data/identification").glob("*.json")]
    assert [(i["person"], i["state"]) for i in found if i["persona"] == accepted] == [(KEEP, "accepted")]
    assert cli(["check", "--integrity"]).exit_code == 0


@pytest.mark.parametrize("accepted_of", [KEEP, DROP])
def test_a_rejection_says_they_are_two_until_it_is_reopened(
    cli: Cli, project: Callable[..., Path], accepted_of: str
) -> None:
    persona = str(evidence_ref(accepted_of).persona)
    other = DROP if accepted_of == KEEP else KEEP
    project(evolve(identification("zt-9001", persona, other, IdentificationState.REJECTED), reason="to je bratr"))

    refused = json.loads(cli(["person", "merge", KEEP, DROP]).stdout)

    assert refused["error"] == "identifications_differ"
    assert "to je bratr" in refused["message"]
    reopen = f"identify {persona} {other} --propose"
    assert reopen in refused["hint"]
    assert cli([*reopen.split(), "--reason", "týž dům i žena"]).exit_code == 0
    assert cli(["person", "merge", KEEP, DROP]).exit_code == 0
    assert cli(["check", "--integrity"]).exit_code == 0


def test_different_values_stay_and_are_told(cli: Cli, project: Callable[..., Path]) -> None:
    project(born(2, DROP, "1801", Certainty.PROBABLE))
    assert json.loads(cli(["person", "merge", KEEP, DROP]).stdout)["conflicts"] == ["birth"]


@pytest.mark.parametrize(
    ("changed", "args", "code"),
    [
        (born(2, DROP, "4. 5. 1800"), [KEEP, DROP], "not_same"),
        (note("po-0002", "nic"), [KEEP, WIFE], "not_same"),  # a man and a woman
        (parent_child("vz-000009", KEEP, DROP), [KEEP, DROP], "not_same"),
        (couple("vz-000009", KEEP, DROP), [KEEP, DROP], "not_same"),
        (note("po-0002", f"{{{KEEP}}} a {{{DROP}}}"), [KEEP, DROP], "names_both"),
        (note("po-0002", "nic"), [KEEP, KEEP], "usage"),
        (note("po-0002", "nic"), [KEEP, "os-0099"], "not_found"),
        (note("po-0002", "nic"), [KEEP, "tv-000001"], "bad_id"),
    ],
)
def test_refused_and_nothing_changes(
    cli: Cli, project: Callable[..., Path], changed: Entity, args: list[str], code: str
) -> None:
    root = project(changed)
    before = {p: p.read_bytes() for p in (root / "data").rglob("*.json")}
    r = cli(["person", "merge", *args])
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, code), r.stdout
    assert {p: p.read_bytes() for p in (root / "data").rglob("*.json")} == before


def test_two_people_of_one_record_are_two(cli: Cli, project: Callable[..., Path]) -> None:
    keeps, drops = evidence_chain(KEEP), evidence_chain(DROP)
    beside = next(e for e in drops if str(getattr(e, "id", "")).startswith("vy-"))
    project(evolve(beside, record=evidence_ref(KEEP).record), *keeps, without="tv-000002")
    out = json.loads(cli(["person", "merge", KEEP, DROP]).stdout)
    assert out["error"] == "not_same" and "vedle sebe" in out["message"]


def test_the_root_person_stays(cli: Cli, project: Callable[..., Path]) -> None:
    root = project()
    config = root / "rodokmen.toml"
    config.write_text(f'root_person = "{DROP}"\n' + config.read_text(encoding="utf-8"), encoding="utf-8")
    assert json.loads(cli(["person", "merge", KEEP, DROP]).stdout)["error"] == "in_config"
