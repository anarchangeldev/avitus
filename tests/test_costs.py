import json
import re
from pathlib import Path

import pytest

from rodokmen.commands.costs import run_costs
from rodokmen.costs import Call, context, find_transcripts, parse_transcript, summarize, weighted
from rodokmen.errors import RodokmenError

DATA = Path(__file__).parent / "data"


def _call(**kw: int) -> Call:
    base = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
    base.update(kw)
    return Call(session="s", subagent=False, message_id="m", timestamp="t", model="x", tools=(), images=0, **base)


def test_dedup_streamed_message() -> None:
    res = parse_transcript(DATA / "transcript_small.jsonl")
    assert len(res.calls) == 2
    assert max(c.output for c in res.calls) == 40


def test_streamed_message_keeps_all_tools() -> None:
    first = parse_transcript(DATA / "transcript_small.jsonl").calls[0]
    assert first.tools == ("Bash",)


def test_skips_broken_line() -> None:
    assert parse_transcript(DATA / "transcript_small.jsonl").skipped_lines == 1


def test_weighting() -> None:
    assert weighted(_call(input=10, cache_read=1000, cache_write=5, output=2)) == 10 + 100 + 10 + 10


def test_context() -> None:
    assert context(_call(input=1, cache_read=2, cache_write=3, output=99)) == 6


def test_summary_tools_images() -> None:
    rep = summarize(parse_transcript(DATA / "transcript_small.jsonl").calls)
    assert rep.calls == 2
    assert rep.per_tool == {"Bash": 1, "Read": 1}
    assert rep.images == 1
    assert rep.per_session[0].session == "s1"


def test_image_counted_on_calling_message() -> None:
    calls = parse_transcript(DATA / "transcript_small.jsonl").calls
    assert [c.images for c in calls] == [0, 1]


def test_subagent_from_path(tmp_path: Path) -> None:
    sub = tmp_path / "sess" / "subagents"
    sub.mkdir(parents=True)
    target = sub / "agent-x.jsonl"
    target.write_text((DATA / "transcript_small.jsonl").read_text())
    assert all(c.subagent for c in parse_transcript(target).calls)


def test_truncated_utf8_line_is_skipped(tmp_path: Path) -> None:
    target = tmp_path / "t.jsonl"
    good = (DATA / "transcript_small.jsonl").read_bytes()
    target.write_bytes(good + b'{"type":"user","message":{"content":"P\xc5')
    res = parse_transcript(target)
    assert len(res.calls) == 2
    assert res.skipped_lines == 2


def _assistant(message_id: str | None, tool_ids: list[str], output: int = 1) -> str:
    message: dict[str, object] = {
        "model": "x",
        "content": [{"type": "tool_use", "id": t, "name": "Bash", "input": {}} for t in tool_ids],
        "usage": {"output_tokens": output},
    }
    if message_id is not None:
        message["id"] = message_id
    return json.dumps({"type": "assistant", "sessionId": "s", "message": message})


def test_repeated_tool_block_counted_once(tmp_path: Path) -> None:
    target = tmp_path / "t.jsonl"
    target.write_text(_assistant("m1", ["t1"], 1) + "\n" + _assistant("m1", ["t1"], 5) + "\n")
    assert parse_transcript(target).calls[0].tools == ("Bash",)


def test_calls_without_message_id_stay_apart(tmp_path: Path) -> None:
    target = tmp_path / "t.jsonl"
    target.write_text(_assistant(None, ["t1"]) + "\n" + _assistant(None, ["t2"]) + "\n")
    assert len(parse_transcript(target).calls) == 2


def test_text_output_shows_skipped_lines() -> None:
    res = parse_transcript(DATA / "transcript_small.jsonl")
    assert "přeskočeno 1" in summarize(res.calls, skipped_lines=res.skipped_lines).as_text()


def test_text_output_quiet_without_skipped_lines() -> None:
    assert "přeskočeno" not in summarize([]).as_text()


def test_costs_missing_path_is_expected_error(tmp_path: Path) -> None:
    with pytest.raises(RodokmenError) as e:
        run_costs([tmp_path / "nope.jsonl"], tmp_path, None)
    assert e.value.code == "transcript_not_found"


@pytest.mark.parametrize("folder", ["my project", "v1.2", "a_b"])
def test_transcript_dir_sanitizes_like_claude_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    project = tmp_path / folder
    project.mkdir()
    expected = re.sub(r"[^A-Za-z0-9]", "-", str(project.resolve()))
    (tmp_path / "home" / ".claude" / "projects" / expected).mkdir(parents=True)
    (tmp_path / "home" / ".claude" / "projects" / expected / "x.jsonl").write_text("")
    assert [p.name for p in find_transcripts(project)] == ["x.jsonl"]


def test_transcript_dir_keeps_legacy_dotted_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    project = tmp_path / "v1.2"
    project.mkdir()
    legacy = tmp_path / "home" / ".claude" / "projects" / re.sub(r"[/\\:]", "-", str(project.resolve()))
    legacy.mkdir(parents=True)
    (legacy / "x.jsonl").write_text("")
    assert [p.name for p in find_transcripts(project)] == ["x.jsonl"]


def test_transcripts_read_from_both_folder_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    project = tmp_path / "v1.2"
    project.mkdir()
    base = tmp_path / "home" / ".claude" / "projects"
    for name, file in (
        (re.sub(r"[/\\:]", "-", str(project.resolve())), "old.jsonl"),
        (re.sub(r"[^A-Za-z0-9]", "-", str(project.resolve())), "new.jsonl"),
    ):
        (base / name).mkdir(parents=True)
        (base / name / file).write_text("")
    assert sorted(p.name for p in find_transcripts(project)) == ["new.jsonl", "old.jsonl"]
