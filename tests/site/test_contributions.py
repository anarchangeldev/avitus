"""Family contributions from the service's JSONL into the database (plan 6, task 19), on invented data."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, cast

import pytest
from pydantic import JsonValue

from rodokmen.model.base import evolve
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import ContributionKind, LifeStatus, MediaKind, QuestionState, Restriction
from rodokmen.model.family import Contribution, FamilyQuestion
from rodokmen.model.ids import Agent, ContributionId, MediaId, PersonId, QuestionId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.lists import IdRedirect
from rodokmen.project import Project
from rodokmen.site import contributions as contributions_module
from rodokmen.site.contributions import ContributionsOutput, import_contributions
from rodokmen.storage import store as store_module
from tests.factories import attr, note, person, write_entity
from tests.project import make_project, open_store

PICTURE = b"\xff\xd8 not really a picture"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    question = FamilyQuestion(
        id=QuestionId("ot-0001"), text="Kdo to byl?", state=QuestionState.OPEN, attribution=attr()
    )
    return make_project(tmp_path / "p", person("os-0001"), person("os-0002"), question)


def folder(project: Project) -> Path:
    return project.root / "soukrome" / "prispevky"


def row(id: str = "aaaa", **changes: JsonValue) -> dict[str, JsonValue]:
    return {
        "id": id,
        "at": "2026-03-04T11:00:00+00:00",
        "kind": "message",
        "account": 7,
        "author": "Teta",
        "person": "os-0001",
        "question": None,
        "text": "Pamatuji si to.",
        "caption": "",
        "name": "",
        "not_relevant": False,
        "file": None,
        **changes,
    }


def stored_file(project: Project, name: str = "f1.jpg", data: bytes = PICTURE) -> dict[str, JsonValue]:
    """A file as the daily download leaves it; returns the `file` object of its row."""
    target = folder(project) / "soubory" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {"path": f"soubory/{name}", "sha256": hashlib.sha256(data).hexdigest(), "mime": "image/jpeg"}


def write_lines(project: Project, *rows: dict[str, JsonValue], tail: str = "") -> None:
    folder(project).mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    (folder(project) / "prispevky.jsonl").write_text(text + tail, encoding="utf-8")


def run(project: Project, *rows: dict[str, JsonValue], tail: str = "") -> ContributionsOutput:
    write_lines(project, *rows, tail=tail)
    out = import_contributions(project)
    with open_store(project) as store:
        assert store.integrity() == ()
    return out


def contributions(project: Project) -> list[Contribution]:
    with open_store(project) as store:
        return [cast(Contribution, c) for c in store.iter(EntityKind.CONTRIBUTION)]


def media(project: Project) -> list[MediaFile]:
    with open_store(project) as store:
        return [cast(MediaFile, m) for m in store.iter(EntityKind.MEDIA)]


def data_files(project: Project) -> dict[Path, bytes]:
    paths = [*(project.root / "data").rglob("*"), *(project.root / "dokumenty").rglob("*")]
    return {p: p.read_bytes() for p in paths if p.is_file()}


def test_row_becomes_a_contribution(project: Project) -> None:
    out = run(project, row(question="ot-0001", kind="answer", not_relevant=True))
    (c,) = contributions(project)
    assert out.created == (c.id,) and out.problems == ()
    assert (c.kind, c.author, c.text, c.question) == (ContributionKind.ANSWER, "Teta", "Pamatuji si to.", "ot-0001")
    assert (c.author_person, c.external_id, c.not_relevant, c.processed) == ("os-0001", "aaaa", True, False)
    assert c.at == datetime(2026, 3, 4, 11, 0, tzinfo=UTC)
    assert c.attribution.by == Agent(f"family:{c.id}") and c.note is None


def test_second_import_adds_nothing(project: Project) -> None:
    rows = (row(), row("bbbb", kind="file", file=stored_file(project)))
    assert len(run(project, *rows).created) == 2
    before = data_files(project)
    again = run(project, *rows)
    assert (again.created, again.updated, again.skipped, again.problems) == ((), (), 2, ())
    assert data_files(project) == before


def test_the_same_row_twice_in_one_file_is_one_contribution(project: Project) -> None:
    out = run(project, row(), row())
    assert (len(out.created), out.skipped) == (1, 1)


def test_old_contributions_from_conversion_are_recognised(project: Project) -> None:
    old = Contribution(
        id=ContributionId("pr-000001"),
        kind=ContributionKind.MESSAGE,
        at=datetime(2026, 1, 1, tzinfo=UTC),
        author="Teta",
        external_id="1700000000-abc",
        attribution=attr(),
    )
    with open_store(project) as store, store.transaction() as tx:
        tx.put(old)
    out = run(project, row("1700000000-abc", account=None, person=None))
    assert (out.created, out.skipped) == ((), 1)
    assert contributions(project) == [old]


def test_new_file_is_not_published(project: Project) -> None:
    out = run(project, row(kind="file", text="", caption="Svatba", name="IMG 1.JPG", file=stored_file(project)))
    (c,) = contributions(project)
    (m,) = media(project)
    assert out.problems == () and c.media == (m.id,)
    assert m.path == f"dokumenty/prispevky/{c.id}.jpg" and (project.root / m.path).read_bytes() == PICTURE
    assert not m.publish and not m.publish_to_server
    assert (m.kind, m.mime, m.size, m.caption) == (MediaKind.PHOTO, "image/jpeg", len(PICTURE), "Svatba")
    assert c.text == "Svatba" and m.attribution.by == Agent(f"family:{c.id}")


def test_the_same_file_again_uses_the_stored_one(project: Project) -> None:
    run(project, row(kind="file", file=stored_file(project)))
    run(project, row("bbbb", kind="file", file=stored_file(project, "f2.jpg")))
    first, second = contributions(project)
    (m,) = media(project)
    assert first.media == second.media == (m.id,)
    assert [p.name for p in (project.root / "dokumenty" / "prispevky").iterdir()] == [f"{first.id}.jpg"]


def test_extension_comes_from_the_mime(project: Project) -> None:
    file = stored_file(project, "f1.exe", b"%PDF-1.4")
    run(project, row(kind="file", file={**file, "mime": "application/pdf"}))
    (m,) = media(project)
    assert m.path.endswith(".pdf") and m.kind is MediaKind.DOCUMENT


@pytest.mark.parametrize(
    "path", ["soubory/../../x", "../x", "soubory/../prispevky.jsonl", "/etc/hosts", "soubory", "soubory/a\u0000b"]
)
def test_file_name_cannot_leave_the_folder(project: Project, path: str) -> None:
    (project.root / "x").write_bytes(PICTURE)
    stored_file(project)
    file: JsonValue = {"path": path, "sha256": hashlib.sha256(PICTURE).hexdigest(), "mime": "image/jpeg"}
    out = run(project, row(kind="file", name="../../x", file=file))
    assert len(out.problems) == 1 and out.created == ()
    assert contributions(project) == [] and media(project) == []


@pytest.mark.parametrize("what", ["file", "folder"])
def test_symlink_cannot_leave_the_folder(project: Project, what: str) -> None:
    outside = project.root / "outside"
    outside.mkdir()
    (outside / "f1.jpg").write_bytes(PICTURE)
    files = folder(project) / "soubory"
    folder(project).mkdir(parents=True)
    if what == "folder":
        files.symlink_to(outside)
    else:
        files.mkdir()
        (files / "f1.jpg").symlink_to(outside / "f1.jpg")
    file: JsonValue = {"path": "soubory/f1.jpg", "sha256": hashlib.sha256(PICTURE).hexdigest(), "mime": "image/jpeg"}
    out = run(project, row(kind="file", file=file))
    assert len(out.problems) == 1 and media(project) == []


@pytest.mark.parametrize(
    "change",
    [{"sha256": "0" * 64}, {"mime": "text/html"}, {"path": "soubory/neni.jpg"}],
)
def test_wrong_file_is_a_problem_and_nothing_is_written(project: Project, change: dict[str, str]) -> None:
    before = data_files(project)
    out = run(project, row(kind="file", file={**stored_file(project), **change}))
    assert len(out.problems) == 1 and out.problems[0].line == 1
    assert data_files(project) == before


def test_a_refused_write_leaves_no_copy(project: Project) -> None:
    write_entity(project.root, note("po-0001", "Kdo je {os-9999}?"))  # past the gate: the database is broken now
    write_lines(project, row(kind="file", file=stored_file(project)))
    before = data_files(project)
    out = import_contributions(project)
    assert len(out.problems) == 1 and data_files(project) == before


def test_file_contribution_without_a_file_is_a_problem(project: Project) -> None:
    assert len(run(project, row(kind="file")).problems) == 1


def test_unfinished_last_line_is_left_for_next_time(project: Project) -> None:
    out = run(project, row(), tail='{"id":"bbbb","at":"2026-')
    assert (len(out.created), out.problems) == (1, ())
    assert len(run(project, row(), row("bbbb")).created) == 1


@pytest.mark.parametrize(
    "bad",
    [
        "tohle není JSON",
        "[1, 2]",
        "[" * 100_000,
        json.dumps(row("cccc", at="2026-03-04T11:00:00")),  # no time zone
        json.dumps(row("cccc", kind="petice")),
        json.dumps({**row("cccc"), "extra": 1}),
        json.dumps(row("c c")),
        json.dumps(row("cccc", text="\ud800")),
        json.dumps(row("cccc", text="x" * 400_000)),
        json.dumps(row("cccc", at="0001-01-01T00:00:00+23:00")),
    ],
)
def test_broken_or_too_long_line_is_a_problem_and_the_rest_goes_on(project: Project, bad: str) -> None:
    write_lines(project, tail=f"{bad}\n{json.dumps(row('bbbb'))}\n")
    out = import_contributions(project)
    assert [p.line for p in out.problems] == [1] and len(out.created) == 1
    assert [c.external_id for c in contributions(project)] == ["bbbb"]


def test_texts_of_strangers_are_not_read_as_marks_or_keys(project: Project) -> None:
    out = run(project, row(author="@soubor", text="{os-9999} a {@pepa} @pepa", caption="{os-0001}"))
    (c,) = contributions(project)
    assert out.problems == () and c.author == "@soubor"
    assert c.text == "(os-9999) a {@pepa} @pepa"


def test_unknown_person_and_question_are_noted(project: Project) -> None:
    out = run(project, row(person="os-0099", question="ot-0099"), row("bbbb", person="<b>", question="x"))
    first, second = contributions(project)
    assert out.problems == ()
    assert (first.author_person, first.question) == (None, None)
    assert first.note and "os-0099" in first.note and "ot-0099" in first.note
    assert second.note and "<b>" not in second.note


def test_merged_person_is_followed(project: Project) -> None:
    with open_store(project) as store, store.transaction() as tx:
        tx.add_redirect(IdRedirect(old=PersonId("os-0009"), new=(PersonId("os-0001"),)))
    run(project, row(person="os-0009"))
    (c,) = contributions(project)
    assert c.author_person == "os-0001" and c.note is None
    assert run(project, row(person="os-0009")).updated == ()


@pytest.mark.parametrize("new", ["os-0002", None])
def test_corrected_person_is_fixed_in_an_older_contribution(project: Project, new: str | None) -> None:
    run(project, row())
    (old,) = contributions(project)
    worked = evolve(old, processed=True, note="vyřízeno", produced=("os-0001",))
    with open_store(project) as store, store.transaction() as tx:
        tx.put(worked)
    out = run(project, row(person=new, text="jiný text", author="Jiný"))
    (c,) = contributions(project)
    assert (out.updated, out.created, out.skipped) == ((old.id,), (), 0)
    assert c.author_person == new
    assert evolve(c, author_person="os-0001", attribution=worked.attribution) == worked


def test_old_contribution_without_account_keeps_its_person(project: Project) -> None:
    run(project, row(account=None))
    out = run(project, row(account=None, person=None))
    assert (out.updated, out.skipped) == ((), 1)
    assert contributions(project)[0].author_person == "os-0001"


@pytest.mark.parametrize("unknown", ["os-0099", "nesmysl"])
def test_unknown_person_does_not_erase_the_known_one(project: Project, unknown: str) -> None:
    run(project, row())
    out = run(project, row(person=unknown))
    assert (out.updated, out.skipped, out.problems) == ((), 1, ())
    assert contributions(project)[0].author_person == "os-0001"


def test_no_download_yet_is_nothing_to_do(project: Project) -> None:
    out = import_contributions(project)
    assert (out.created, out.updated, out.skipped, out.problems) == ((), (), 0, ())
    assert out.status_code() == 0


def test_problems_are_said_in_text_and_exit_code(project: Project) -> None:
    out = run(project, row(kind="file"))
    assert out.status_code() == 3 and "řádek 1" in out.as_text()


def test_media_limit_is_a_problem(project: Project) -> None:
    big = MediaFile(
        id=MediaId("so-000001"),
        kind=MediaKind.SCAN,
        path="vyzkum/velky.jpg",
        sha256="1" * 64,
        size=10**10,
        mime="image/jpeg",
        attribution=attr(),
    )
    with open_store(project) as store, store.transaction() as tx:
        tx.put(big)
    out = run(project, row(kind="file", file=stored_file(project)))
    assert len(out.problems) == 1 and contributions(project) == []
    assert not list((project.root / "dokumenty").rglob("*.jpg"))


@pytest.mark.parametrize("where", ["check_new_media", "_contribution"])
def test_interrupted_import_leaves_no_file_without_a_record(
    project: Project, where: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(*_: object) -> None:
        raise KeyboardInterrupt

    before = data_files(project)
    monkeypatch.setattr(contributions_module, where, interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(project, row(kind="file", file=stored_file(project)))
    assert data_files(project) == before
    assert not list((project.root / "dokumenty").rglob("*.jpg"))


def test_interrupted_write_of_the_file_leaves_no_half(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    opened = cast(Callable[..., IO[bytes]], Path.open)

    def write(_: bytes) -> int:
        raise KeyboardInterrupt

    def interrupted(self: Path, mode: str = "r", *args: object, **kwargs: object) -> IO[bytes]:
        handle = opened(self, mode, *args, **kwargs)
        if mode == "xb":
            monkeypatch.setattr(handle, "write", write, raising=False)
        return handle

    declared = row(kind="file", file=stored_file(project))
    write_lines(project, declared)
    monkeypatch.setattr(Path, "open", interrupted)
    with pytest.raises(KeyboardInterrupt):
        import_contributions(project)
    monkeypatch.undo()
    assert not list((project.root / "dokumenty").rglob("*.jpg"))


def test_interrupt_after_the_commit_keeps_the_file(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    """The record is stored then, and the next command finishes the write."""
    done = store_module.commit_files

    def interrupted(*args: object, **kwargs: object) -> None:
        done(*args, **kwargs)  # pyright: ignore[reportArgumentType]
        raise KeyboardInterrupt

    monkeypatch.setattr(store_module, "commit_files", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(project, row(kind="file", file=stored_file(project)))
    monkeypatch.undo()
    (file,) = media(project)
    assert (project.root / file.path).read_bytes() == PICTURE


# ---------------------------------------------------------------- about somebody living

LIVING, DEAD = "os-0001", "os-0002"


@pytest.fixture
def guarded(project: Project) -> Project:
    """Where confidential files have their folder outside git; os-0001 may be living and os-0002 is dead."""
    (project.root / ".gitignore").write_text("/dokumenty/duverne/\n", encoding="utf-8")
    write_entity(project.root, evolve(person(LIVING), life=LifeStatus.UNKNOWN))
    return project


def about(project: Project, **changes: JsonValue) -> dict[str, JsonValue]:
    sent: dict[str, JsonValue] = {"kind": "file", "text": "", "caption": "U moře", "file": stored_file(project)}
    return row() | sent | changes


@pytest.mark.parametrize(
    "said",
    (
        {"about": LIVING, "confidential": True},
        {"about": LIVING, "confidential": False},  # the server was wrong, or the person was not living for it
        {"about": DEAD, "confidential": True},
        {"about": "os-9999", "confidential": False},  # nobody knows about whom
        {"about": None, "confidential": True},
    ),
)
def test_file_about_the_living_is_confidential(guarded: Project, said: dict[str, JsonValue]) -> None:
    out = run(guarded, about(guarded, **said))
    assert out.problems == ()
    (c,), (m,) = contributions(guarded), media(guarded)
    assert (m.restriction, m.publish) == (Restriction.CONFIDENTIAL, False)
    assert m.path == f"dokumenty/duverne/{c.id}.jpg" and (guarded.root / m.path).read_bytes() == PICTURE
    assert c.about == (said["about"] if said["about"] in (LIVING, DEAD) else None)


def test_file_about_the_dead_is_an_ordinary_one(guarded: Project) -> None:
    run(guarded, about(guarded, about=DEAD, confidential=False))
    (m,) = media(guarded)
    assert m.restriction is None and m.path.startswith("dokumenty/prispevky/")


def test_confidential_file_does_not_get_into_git(guarded: Project) -> None:
    """Without the line in .gitignore nothing is written, and the row waits for the next time."""
    (guarded.root / ".gitignore").write_text("pracovni/\n", encoding="utf-8")
    line = about(guarded, about=LIVING, confidential=True)
    out = run(guarded, line)
    assert out.created == () and ".gitignore" in out.problems[0].message
    assert media(guarded) == [] and not (guarded.root / "dokumenty").exists()
    (guarded.root / ".gitignore").write_text("dokumenty/duverne/\n", encoding="utf-8")
    assert len(run(guarded, line).created) == 1


def test_known_file_keeps_its_restriction(guarded: Project) -> None:
    run(guarded, about(guarded, about=LIVING, confidential=True))
    run(guarded, about(guarded, id="bbbb", about=DEAD, confidential=False))
    (m,) = media(guarded)
    assert m.restriction is Restriction.CONFIDENTIAL


def test_message_about_somebody_says_about_whom(guarded: Project) -> None:
    run(guarded, row(about=LIVING, confidential=True))
    (c,) = contributions(guarded)
    assert c.about == LIVING
