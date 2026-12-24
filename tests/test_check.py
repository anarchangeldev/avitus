import json
import shutil
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import Result

from rodokmen.commands.check import BUDGET, CheckOutput, IntegrityOutput, check_output, run_check_integrity
from rodokmen.errors import RodokmenError
from rodokmen.model.base import evolve
from rodokmen.model.enums import ContributionKind
from rodokmen.model.family import Contribution
from rodokmen.model.ids import Agent, ContributionId, PersonId
from rodokmen.model.kinds import Entity
from rodokmen.model.values import Attribution
from rodokmen.project import init_project, load_project
from rodokmen.rules.integrity import Violation, check_integrity
from rodokmen.rules.warnings import RULES, ResearchWarning
from rodokmen.storage.store import Store
from tests.factories import attr, evidence_chain, index_of, lead, name_fact, person, search, write_entity
from tests.gitutil import commit_all, git, init_repo, isolate_git

NOW = datetime(2026, 12, 23, tzinfo=UTC)


def facts() -> tuple[Entity, ...]:
    return (
        person("os-0001"),
        *evidence_chain("os-0001"),
        name_fact("tv-000001", "os-0001"),
        name_fact("tv-000002", "os-0001"),
    )


def write(root: Path, *es: Entity) -> None:
    store = Store.open(load_project(root))
    try:
        with store.transaction() as tx:
            for e in es:
                tx.put(e)
    finally:
        store.close()


@pytest.fixture
def project_with_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "p"
    init_project(root, "Test")
    write(root, *facts())
    monkeypatch.chdir(root)
    return root


def test_integrity_without_contributions(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    """What the family wrote is not in git: a clone knows it only as the author of what came of it."""
    by = Attribution(by=Agent("family:pr-000001"), at=NOW)
    told = Contribution(
        id=ContributionId("pr-000001"), kind=ContributionKind.MESSAGE, at=NOW, author="Teta", text="Pamatuji si to.",
        processed=True, produced=(PersonId("os-0002"),), attribution=attr(),
    )  # fmt: skip
    write(project_with_data, told, evolve(person("os-0002"), attribution=by))
    shutil.rmtree(project_with_data / "data" / "contribution")
    r = cli(["check", "--integrity"])
    assert r.exit_code == 0, r.stdout
    assert json.loads(r.stdout)["ok"] is True


def break_preferred(root: Path) -> None:
    """Two preferred birth names written by hand, past the write gate."""
    write_entity(root, name_fact("tv-000001", "os-0001", preferred=True))
    write_entity(root, name_fact("tv-000002", "os-0001", preferred=True))


def test_check_ok_and_broken(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    r = cli(["check", "--integrity"])
    assert r.exit_code == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["ok"] is True and out["violations"] == [] and out["files"] == len(facts())
    break_preferred(project_with_data)
    r = cli(["check", "--integrity"])
    assert r.exit_code == 3, r.stdout
    assert json.loads(r.stdout)["violations"][0]["rule"] == "preferred_fact"


def test_check_text(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    r = cli(["--text", "check", "--integrity"])
    assert r.exit_code == 0 and r.stdout.strip() == f"Integrita v pořádku ({len(facts())} souborů)."
    break_preferred(project_with_data)
    r = cli(["--text", "check", "--integrity"])
    assert r.exit_code == 3 and "preferred_fact" in r.stdout and "tv-000002" in r.stdout


def test_integrity_output_is_fixed(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    write(project_with_data, search("hl-0001"))  # a warning does not show here
    assert cli(["check", "--integrity"]).stdout == f'{{"ok":true,"files":{len(facts()) + 1},"violations":[]}}\n'


def test_check_runs_both(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    write(project_with_data, search("hl-0001"), lead("st-0001"), lead("st-0002"))
    r = cli(["check"])
    out = json.loads(r.stdout)
    assert r.exit_code == 0 and out["integrity"] == {"items": [], "more": 0}
    expected = [("K17", 1), ("debt_open_search", 1), ("lead_no_path", 2), ("source_incomplete", 1)]
    assert list(out["warnings"].items()) == expected
    assert [w["ids"] for w in out["items"]["items"]][1:] == [["hl-0001"], ["st-0001", "st-0002"], ["zd-0001"]]
    assert out["items"]["more"] == 0


def test_check_shows_warnings_beside_violations(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    write(project_with_data, search("hl-0001"))
    break_preferred(project_with_data)
    r = cli(["check"])
    out = json.loads(r.stdout)
    assert r.exit_code == 3
    assert [v["rule"] for v in out["integrity"]["items"]] == ["preferred_fact"]
    assert out["warnings"]["debt_open_search"] == 1 and out["items"]["items"]
    r = cli(["--text", "check"])
    assert r.exit_code == 3 and "preferred_fact" in r.stdout and "debt_open_search" in r.stdout


def test_check_one_rule(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    write(project_with_data, search("hl-0001"), lead("st-0001"))
    out = json.loads(cli(["check", "--rule", "lead_no_path"]).stdout)
    assert out["warnings"] == {"lead_no_path": 1}
    assert [w["rule"] for w in out["items"]["items"]] == ["lead_no_path"]


def test_check_one_rule_still_tells_broken_integrity(
    cli: Callable[[list[str]], Result], project_with_data: Path
) -> None:
    break_preferred(project_with_data)
    r = cli(["check", "--rule", "lead_no_path"])
    assert r.exit_code == 3 and json.loads(r.stdout)["integrity"]["items"]


def test_check_unknown_rule(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    r = cli(["check", "--rule", "K99"])
    err = json.loads(r.stdout)
    assert r.exit_code == 2 and err["error"] == "usage" and "K99" in err["message"]
    assert all(name in err["hint"] for name, _ in RULES)


def test_check_integrity_with_a_rule_is_a_usage_error(
    cli: Callable[[list[str]], Result], project_with_data: Path
) -> None:
    r = cli(["check", "--integrity", "--rule", "K7"])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"] == "usage"


def test_check_keeps_the_budget(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    folder = project_with_data / "vyzkum" / ("dlouhy-nazev-" * 15)
    folder.mkdir(parents=True)
    for n in range(200):
        (folder / f"{'snimek' * 20}-{n:03}.jpg").write_bytes(b"x")
    r = cli(["check"])
    out = json.loads(r.stdout)
    assert len(r.stdout) <= BUDGET == 4000
    shown = len(out["items"]["items"])
    assert out["warnings"]["debt_media"] == 200 and shown == len(out["warnings"]) and out["items"]["more"] == 0
    text = cli(["--text", "check"]).stdout
    assert len(text) <= BUDGET and "200× jako" in text and "--detail" in text
    one = json.loads(cli(["check", "--rule", "debt_media"]).stdout)["items"]
    assert 0 < len(one["items"]) < 10 and len(one["items"]) + one["more"] == 200
    out = json.loads(cli(["check", "--detail"]).stdout)
    assert len(out["items"]["items"]) == sum(out["warnings"].values()) and out["items"]["more"] == 0


def test_check_keeps_the_budget_with_many_violations(
    cli: Callable[[list[str]], Result], project_with_data: Path
) -> None:
    folder = project_with_data / "data" / "place"
    folder.mkdir()
    for n in range(1, 201):
        (folder / f"mi-{n:04}.json").write_text("{}", encoding="utf-8")
    write_entity(project_with_data, search("hl-0001"))
    r = cli(["check"])
    out = json.loads(r.stdout)
    shown = len(out["integrity"]["items"])
    assert r.exit_code == 3 and len(r.stdout) <= BUDGET
    assert shown > 0 and shown + out["integrity"]["more"] == 200
    assert out["items"]["items"] and out["warnings"]["debt_open_search"] == 1
    r = cli(["--text", "check"])
    assert r.exit_code == 3 and len(r.stdout) <= BUDGET
    assert "200×" in r.stdout and f"… a další porušení: {200 - shown}" in r.stdout
    r = cli(["check", "--detail"])
    out = json.loads(r.stdout)
    assert r.exit_code == 3 and len(out["integrity"]["items"]) == 200 and out["integrity"]["more"] == 0


def test_check_with_one_huge_violation_keeps_the_budget_and_the_exit_code() -> None:
    huge = Violation(rule="x", ids=("os-0001",), message="m" * BUDGET)
    out = check_output((huge,), ())
    assert len(out.model_dump_json()) < BUDGET
    assert out.integrity.items == () and out.integrity.more == 1 and out.status_code() == 3
    assert "Integrita porušena (1×)" in out.as_text()


def test_the_budget_counts_the_newline() -> None:
    """`emit` ends the output with one, so the JSON itself has a character less."""

    def output(length: int) -> CheckOutput:
        return check_output((Violation(rule="x", ids=(), message="m" * length),), ())

    fits = BUDGET - 1 - (len(output(1).model_dump_json()) - 1)
    assert len(output(fits).model_dump_json()) == BUDGET - 1 and output(fits).integrity.more == 0
    assert output(fits + 1).integrity.more == 1


def test_check_shows_ten_short_warnings(cli: Callable[[list[str]], Result], project_with_data: Path) -> None:
    write(project_with_data, *(lead(f"st-{n:04}") for n in range(1, 201)))
    r = cli(["check", "--rule", "lead_no_path"])
    out = json.loads(r.stdout)
    assert len(r.stdout) <= BUDGET and len(out["items"]["items"]) == 10 and out["items"]["more"] == 190


def _warning(rule: str, *ids: str, message: str) -> ResearchWarning:
    return ResearchWarning(rule=rule, ids=ids, message=message, hint="oprav to")


def test_the_same_warnings_are_on_one_line() -> None:
    leads = [_warning("lead_no_path", f"st-{n:04}", message=f"st-{n:04} nemá cestu") for n in range(1, 8)]
    files = [_warning("debt_media", f"vyzkum/{d}/{n}.jpg", message=f"soubor vyzkum/{d}/{n}.jpg není") for d, n in
             (("a", 1), ("a", 2), ("b", 1))]  # fmt: skip
    [first, second] = check_output((), [*leads, *files]).items.items
    assert first.message == (
        "7× jako: st-0001 nemá cestu. Týká se: st-0001, st-0002, st-0003, st-0004, st-0005 a další (2)"
    )
    assert first.hint == "oprav to"
    assert second.message.endswith("Týká se: vyzkum/a/ (2×), vyzkum/b/")


def test_privacy_comes_first_and_each_reason_has_its_line() -> None:
    marks = [
        _warning("privacy_mark", f"po-{n:04}", f"os-{n:04}", message=f"po-{n:04} {what} os-{n:04}")
        for n, what in ((1, "je o"), (2, "zmiňuje"), (3, "je o"))
    ]
    out = check_output((), [_warning("K3", "vy-000001", message="vy-000001 není ztotožněná"), *marks])
    assert [(w.rule, w.ids) for w in out.items.items] == [
        ("privacy_mark", ("po-0001", "po-0003")),
        ("privacy_mark", ("po-0002", "os-0002")),
        ("K3", ("vy-000001",)),
    ]
    assert out.warnings == {"K3": 1, "privacy_mark": 3}
    assert len(check_output((), marks, detail=True).items.items) == 3


def test_what_does_not_fit_is_counted_by_warnings() -> None:
    many = [_warning("K3", f"vy-{n:06}", message=f"{'x' * (300 + n // 2)} vy-{n:06}") for n in range(60)]
    items = check_output((), many).items
    assert 0 < len(items.items) < 30 and 2 * len(items.items) + items.more == 60


def test_output_status_code() -> None:
    v = Violation(rule="x", ids=("os-0001",), message="m")
    assert IntegrityOutput(ok=True, files=0, violations=()).status_code() == 0
    assert IntegrityOutput(ok=False, files=1, violations=(v,)).status_code() == 3


@pytest.mark.parametrize(
    ("files", "ok_text", "broken_text"),
    [
        (0, "0 souborů", "v 0 souborech"),
        (1, "1 soubor", "v 1 souboru"),
        (2, "2 soubory", "v 2 souborech"),
        (4, "4 soubory", "v 4 souborech"),
        (5, "5 souborů", "v 5 souborech"),
        (22, "22 souborů", "v 22 souborech"),
    ],
)
def test_text_file_count_in_czech(files: int, ok_text: str, broken_text: str) -> None:
    v = Violation(rule="x", ids=("os-0001",), message="m")
    assert IntegrityOutput(ok=True, files=files, violations=()).as_text() == f"Integrita v pořádku ({ok_text})."
    assert (
        IntegrityOutput(ok=False, files=files, violations=(v,))
        .as_text()
        .startswith(f"Integrita porušena (1× {broken_text}):")
    )


def test_run_check_integrity_outside_project(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as e:
        run_check_integrity(tmp_path)
    assert e.value.code == "project_not_found"


@pytest.fixture
def git_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    isolate_git(monkeypatch)
    root = tmp_path / "repo"
    init_project(root, "Test")
    init_repo(root)
    write(root, *facts())
    commit_all(root, "base")
    yield root


def diverge(root: Path) -> None:
    """Branches `main` and `b` each prefer another birth name. The files are written past `Store`, so nothing
    but the check after the merge can see the conflict."""
    for branch, fact_id in (("b", "tv-000002"), ("main", "tv-000001")):
        git(root, "checkout", "-q", *(("-b", branch) if branch == "b" else (branch,)))
        write_entity(root, name_fact(fact_id, "os-0001", preferred=True))
        commit_all(root, f"{branch}: {fact_id} preferred")


def violations(root: Path) -> list[str]:
    conn = index_of(root)
    try:
        return [v.rule for v in check_integrity(conn)]
    finally:
        conn.close()


def test_merge_of_two_sound_branches_breaks_integrity(git_project: Path) -> None:
    root = git_project
    diverge(root)
    for branch in ("b", "main"):
        git(root, "checkout", "-q", branch)
        assert violations(root) == []
    git(root, "merge", "--no-edit", "b")  # different files: no git conflict
    assert violations(root) == ["preferred_fact"]


def test_merge_detected_by_hook_and_blocks_writes(git_project: Path) -> None:
    from rodokmen.commands.hooks import run_hooks_install

    root = git_project
    diverge(root)
    assert run_hooks_install(root).installed == ("post-merge", "post-rewrite")
    merge = git(root, "merge", "--no-edit", "b")
    assert "integritu" in merge.stderr  # the hook warned
    assert "preferred_fact" in merge.stderr  # git passes the hook's stdout (the --text report) to stderr

    fact_b = name_fact("tv-000002", "os-0001", preferred=True)
    store = Store.open(load_project(root))
    try:
        with pytest.raises(RodokmenError) as e, store.transaction() as tx:
            tx.put(person("os-0050"))  # an unrelated write does not pass
        assert e.value.code == "integrity"
        with store.transaction() as tx:
            tx.put(evolve(fact_b, preferred=False))  # the fix passes
        assert store.integrity() == ()
    finally:
        store.close()
