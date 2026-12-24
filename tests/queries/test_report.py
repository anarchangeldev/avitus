"""A research report about invented people."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.model.base import evolve
from rodokmen.model.conclusions import EventValue
from rodokmen.model.dates import YearRange
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    FactKind,
    LifeStatus,
    PathMode,
    PathState,
    ReasoningKind,
    ReasoningState,
    Restriction,
    SearchResult,
    Thoroughness,
)
from rodokmen.model.ids import FactId, PersonId, ReasoningId, SourceId
from rodokmen.model.kinds import Entity
from rodokmen.model.research import Coverage, Reasoning, ResearchPath
from rodokmen.model.values import SourceLocator
from tests.factories import (
    attr,
    evidence_chain,
    evidence_ref,
    fact,
    lead,
    name_fact,
    parent_child,
    person,
    search,
)
from tests.project import make_project

type Cli = Callable[[list[str]], Result]

SON, FATHER, LIVING = "os-0001", "os-0002", "os-0003"


def _event(n: int, who: str, kind: FactKind, when: str, **more: object) -> Entity:
    made = fact(kind, f"tv-{n:06d}", who, value=EventValue(date=parse_cs(when)), certainty=Certainty.DOCUMENTED)
    return evolve(made, **more)


def _named(n: int, who: str, given: str, surname: str = "Testovský") -> Entity:
    made = name_fact(f"tv-{n:06d}", who, preferred=True)
    return evolve(made, value=evolve(made.value, name=evolve(made.value.name, given=given, surname=surname)))


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    chain = list(evidence_chain(SON))
    chain[1] = evolve(chain[1], locator=SourceLocator(page="12"), url="https://example.org/12", title="Křest Jana")
    gone_through = Coverage(
        source=SourceId("zd-0001"),
        years=YearRange(start=1770, end=1779),
        thoroughness=Thoroughness.WITH_EVIDENCE,
        first_entry="Adam",
        last_entry="Zikmund",
    )
    in_vain = evolve(
        search("hl-0001", SearchResult.NOT_FOUND),
        goal="Křest {os-0002}",
        persons=(PersonId(FATHER), PersonId(SON)),
        coverage=(gone_through,),
        finding="V knize není <nikdo> (os-0002).",
        next_step="Zeptat se Evy Testovské.",
    )
    path = ResearchPath(text="Projít sousední farnost", mode=PathMode.ONLINE, state=PathState.OPEN)
    make_project(
        tmp_path / "p",
        person(SON),
        person(FATHER),
        evolve(person(LIVING), life=LifeStatus.UNKNOWN),
        *chain,
        *evidence_chain(FATHER),
        *evidence_chain(LIVING),
        _named(1, SON, "Jan"),
        _named(2, FATHER, "Karel"),
        _named(3, LIVING, "Eva", "Testovská"),
        _event(4, SON, FactKind.DEATH, "1. 2. 1850"),
        _event(5, SON, FactKind.BIRTH, "1. 5. 1800"),
        _event(6, SON, FactKind.BURIAL, "3. 2. 1850", restriction=Restriction.CONFIDENTIAL),
        _event(7, FATHER, FactKind.BIRTH, "1770"),
        _event(8, LIVING, FactKind.BIRTH, "1. 1. 2001"),
        parent_child("vz-000001", FATHER, SON, preferred=True),
        in_vain,
        evolve(lead("st-0001", "Odkud přišel", about=(FATHER,)), paths=(path,)),
        Reasoning(
            id=ReasoningId("uv-0001"),
            kind=ReasoningKind.CONCLUSION,
            state=ReasoningState.VALID,
            text="{os-0001} je syn Karla.",
            supports=(evidence_ref(SON),),
            about=(PersonId(SON),),
            attribution=attr(),
        ),
        Reasoning(
            id=ReasoningId("uv-0002"),
            kind=ReasoningKind.CONCLUSION,
            state=ReasoningState.WITHDRAWN,
            text="Omyl.",
            supports=(FactId("tv-000004"),),
            about=(PersonId(SON),),
            attribution=attr(),
        ),
    )
    monkeypatch.chdir(tmp_path / "p")
    return tmp_path / "p"


def test_what_a_report_says(cli: Cli, root: Path) -> None:
    out = json.loads(cli(["report", SON]).stdout)
    text = out["text"]

    assert text.startswith("# Zpráva o výzkumu: Jan Testovský (1800–1850)\n\n## Zadání\n\n- Křest Karel Testovský\n")
    born, died = text.index("Narození: 1. 5. 1800 (doloženo) [1]"), text.index("Úmrtí: 1. 2. 1850 (doloženo) [1]")
    assert born < died
    assert "- Rodič: Karel Testovský (" in text
    assert "- Závěr: Jan Testovský je syn Karla. [1]" in text and "Omyl" not in text
    assert "### Křest Karel Testovský: nenalezeno" in text
    assert "1770–1779, s doklady, od „Adam“ do „Zikmund“" in text
    assert "- Závěr: V knize není <nikdo>." in text  # without the ID
    assert "1. Křest Jana; Křtěnka Testov 1800–1820; s. 12; https://example.org/12" in text
    assert "3. 2. 1850" not in text  # confidential
    assert (out["searches"], out["left_out"]) == (1, 1)
    assert "Ev" not in text and "vynecháno" in text


def test_the_branch_has_the_ancestors_and_their_leads(cli: Cli, root: Path) -> None:
    alone, branch = (json.loads(cli(["report", SON, *more]).stdout)["text"] for more in ([], ["--branch"]))
    assert "### Karel Testovský" not in alone and "Projít sousední farnost" not in alone
    assert "### Karel Testovský" in branch and "- Odkud přišel: Projít sousední farnost" in branch


def test_one_search(cli: Cli, root: Path) -> None:
    text = json.loads(cli(["report", "hl-0001"]).stdout)["text"]
    assert text.startswith("# Zpráva o hledání: Křest Karel Testovský\n") and "nenalezeno" in text


def test_who_may_live_only_when_asked(cli: Cli, root: Path) -> None:
    assert json.loads(cli(["report", LIVING]).stdout)["error"] == "living"
    out = json.loads(cli(["report", LIVING, "--living"]).stdout)
    assert "Eva Testovská" in out["text"] and out["living_included"]
    assert "Zeptat se Evy" in json.loads(cli(["report", SON, "--living"]).stdout)["text"]


def test_a_file_is_html_or_markdown_and_never_replaced_by_itself(cli: Cli, root: Path) -> None:
    assert json.loads(cli(["report", SON, "--out", "zprava.html"]).stdout)["text"] is None
    page = (root / "zprava.html").read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "&lt;nikdo&gt;" in page and "<li>" in page
    assert cli(["report", SON, "--out", "zprava.html"]).exit_code == 2
    assert cli(["report", SON, "--out", "zprava.html", "--overwrite"]).exit_code == 0
    assert "hledání 1" in cli(["--text", "report", SON, "--out", "zprava.md"]).stdout
    assert (root / "zprava.md").read_text(encoding="utf-8").startswith("# Zpráva")


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ([SON, "--out", "zprava.pdf"], "usage"),
        ([SON, "--out", "neni/zprava.md"], "not_a_directory"),
        (["hl-0001", "--branch"], "usage"),
        (["zd-0001"], "wrong_kind"),
        (["os-0099"], "not_found"),
    ],
)
def test_refused(cli: Cli, root: Path, args: list[str], code: str) -> None:
    r = cli(["report", *args])
    assert (r.exit_code, json.loads(r.stdout)["error"]) == (2, code)
    assert cli(["report", SON, "--out", "data/zprava.md"]).exit_code == 2
